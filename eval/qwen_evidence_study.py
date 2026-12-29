"""Prepare without inference; run is a separate, explicitly enabled operation."""
from __future__ import annotations

import argparse
import json
import random
import time
import urllib.error
import urllib.request
import socket
from pathlib import Path

from Backend.candidate_patch import digest, function_contract, function_digest
from Backend.evidence_study import PROFILES, PROTOCOL, implementation_hash

ROOT = Path(__file__).resolve().parents[1]
TERMINAL = {"completed", "duplicate", "exhausted", "time_budget_exhausted", "error",
            "infrastructure_error", "preflight_failed", "interrupted", "requires_harness", "baseline_failed", "stopped"}


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, value):
    from Backend.atomic_json import write_json
    write_json(path, value)


class APIUnavailable(ConnectionError):
    """Transport failed; a keyed mutation may already exist on the server."""


class APIConflict(RuntimeError):
    """Concurrent UI/API action; reread durable state before continuing."""


class API:
    def __init__(self, root):
        self.root = root.rstrip("/")

    def request(self, route, payload=None):
        request = urllib.request.Request(self.root + route, data=json.dumps(payload).encode() if payload is not None else None,
                                         headers={"Content-Type": "application/json"})
        # Retry a mutation only with its original idempotency key. Neither a
        # transport timeout nor an unknown reply authorizes a new model request.
        retryable = payload is None or bool(payload.get('request_key'))
        for number in range(3 if retryable else 1):
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    return json.load(response)
            except urllib.error.HTTPError as exc:
                message = f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')[:1500]}"
                if exc.code == 409:
                    raise APIConflict(message) from exc
                if exc.code < 500:
                    raise RuntimeError(message) from exc
                failure = exc
            except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError,
                    json.JSONDecodeError) as exc:
                failure = exc
            if retryable and number < 2:
                time.sleep(2 ** (number + 1))
                continue
            raise APIUnavailable(f'{route}: API unavailable; original request key retained') from failure


def wait_idle(api, session_id, timeout=900):
    deadline = time.monotonic() + timeout
    last_stage = None
    while time.monotonic() < deadline:
        doc = api.request(f"/api/sessions/{session_id}")
        if not doc.get("active_job"):
            return doc
        stage = doc.get("stage") or doc["status"]
        if stage != last_stage:
            print(f"  {session_id[:8]}: {stage}", flush=True)
            last_stage = stage
        time.sleep(1)
    raise TimeoutError(f"Session {session_id}: still running; no resend was performed")


def clean_source(path):
    raw = Path(path).read_text(encoding="utf-8")
    _, fn, _ = function_contract(raw)
    # Cursor offsets are UTF-8 bytes, not character indices (Russian comments).
    import clang.cindex as clang
    encoded = raw.encode()
    for token in reversed(list(fn.get_tokens())):
        if token.kind == clang.TokenKind.COMMENT:
            a, b = token.extent.start.offset, token.extent.end.offset
            encoded = encoded[:a] + bytes(10 if byte == 10 else 32 for byte in encoded[a:b]) + encoded[b:]
    return encoded[fn.extent.start.offset:fn.extent.end.offset].decode() + "\n"


def schedule(cases, repeats=3, seed=20261009, profiles=None):
    profiles = list(PROFILES) if profiles is None else list(profiles)
    if not profiles or len(set(profiles)) != len(profiles) or any(p not in PROFILES for p in profiles):
        raise ValueError("Choose distinct supported evidence profiles")
    if repeats < 1:
        raise ValueError("Repeats must be positive")
    rng = random.Random(seed)
    runs = []
    for repetition in range(repeats):
        order = [c for c in cases if c["split"] == "evaluation"]
        rng.shuffle(order)
        for case in order:
            order_profiles = profiles.copy()
            rng.shuffle(order_profiles)
            for profile in order_profiles:
                runs.append({"id": f'{case["id"]}--{profile}--r{repetition + 1}',
                    "case": case["id"], "family": case["family"], "profile": profile,
                    "repetition": repetition + 1, "seed": 1001 + repetition, "status": "not_run"})
    return runs


def prepare(api, output, *, corpus=None, repeats=3, profiles=None, case_ids=None, max_attempts=20,
            success_objective="confirmed_acceleration", verification_profile="standard"):
    """Only source analysis/baseline native execution. Never /attempts or /control."""
    output = Path(output)
    if (output / "run-state.json").exists():
        raise ValueError("This directory contains study runs; prepare a new output directory")
    manifest = read(corpus or ROOT / "eval/evidence_study/corpus.json")
    profiles = list(PROFILES) if profiles is None else list(profiles)
    schedule([], repeats, profiles=profiles)
    if not 1 <= max_attempts <= 100:
        raise ValueError("Attempt budget must be between 1 and 100")
    if case_ids is not None:
        chosen = set(case_ids)
        unknown = chosen - {c["id"] for c in manifest["cases"]}
        if unknown or not chosen:
            raise ValueError(f"Unknown or empty case selection: {sorted(unknown)}")
        manifest = {**manifest, "cases": [c for c in manifest["cases"] if c["id"] in chosen]}
    write(output / "corpus.json", manifest)
    cases = []
    runtime = None
    for item in manifest["cases"]:
        print(f'Prepare {item["id"]} ({item["split"]})', flush=True)
        directory = output / "cases" / item["id"]
        source = clean_source(ROOT / item["source"])
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "source.cpp").write_text(source, encoding="utf-8")
        key = "evidence-prep-" + digest(str(output.resolve()) + item["id"] + digest(source))[:40]
        doc = api.request("/api/sessions", {"code": source, "max_attempts": max_attempts, "request_key": key,
                          "success_objective": success_objective, "verification_profile":verification_profile})
        doc = wait_idle(api, doc["id"])
        if doc["attempts"]:
            raise RuntimeError("Preparation baseline session unexpectedly contains model attempts")
        write(directory / "baseline-session.json", doc)
        eligible = doc["status"] == "ready" and (doc.get("baseline") or {}).get("validation_passed") is True
        eligibility_reason = None
        if eligible and success_objective == "vectorized_transformation":
            baseline_ops=((doc.get("baseline") or {}).get("compiler_feedback") or {}).get("packed_data_operation_count")
            if baseline_ops != 0:
                eligible = False
                eligibility_reason = "baseline already has packed data operations or assembly evidence is unavailable"
        entry = {**item, "source_sha256": digest(source), "baseline_session": doc["id"],
                 "eligible": eligible, "preflight_status": doc["status"], "error": doc.get("error"),
                 "eligibility_reason": eligibility_reason}
        if eligible:
            for profile in profiles:
                prepared = api.request(f'/api/sessions/{doc["id"]}/prompt-preview?profile={profile}&seed=1001')
                runtime = prepared["runtime"]
                write(directory / "prompts" / f"{profile}.json", prepared)
        cases.append(entry)
        write(output / "preflight.json", {"cases": cases, "model_requests": 0})
    eligible_cases = [c for c in cases if c["eligible"]]
    runs = schedule(eligible_cases, repeats, profiles=profiles)
    plan = {"protocol": PROTOCOL, "state": "prepared_not_run", "model_requests": 0,
            "implementation_sha256": implementation_hash(),
            "runtime": runtime, "profiles": profiles, "max_attempts": max_attempts, "repeats": repeats,
            "success_objective": success_objective,
            "verification_profile":verification_profile,
            "cases": cases, "runs": runs, "maximum_model_requests": len(runs) * max_attempts,
            "ordering_seed": 20261009, "source_normalization": "single original function, no surrounding example annotations",
            "excluded_cases": [c["id"] for c in cases if not c["eligible"]]}
    write(output / "plan.json", plan)
    summarize(output)
    print(f'Prepared {len(eligible_cases)}/{len(cases)} cases, {len(runs)} planned runs. Qwen requests: 0.', flush=True)
    return plan


def validate_plan(output, plan):
    if plan["protocol"] != PROTOCOL or any(p not in PROFILES for p in plan["profiles"]):
        raise ValueError("Plan protocol/profile list does not match this implementation")
    if plan["implementation_sha256"] != implementation_hash():
        raise ValueError("Study code changed since preparation; prepare a new experiment")
    for case in plan["cases"]:
        source = (Path(output) / "cases" / case["id"] / "source.cpp").read_text(encoding="utf-8")
        if digest(source) != case["source_sha256"]:
            raise ValueError(f'Frozen source changed: {case["id"]}')


def run(api, output, *, allow_model_requests=False, limit_runs=None):
    if not allow_model_requests:
        raise ValueError("Model inference is disabled. Future run requires --allow-model-requests.")
    output = Path(output)
    plan = read(output / "plan.json")
    validate_plan(output, plan)
    state_path = output / "run-state.json"
    state = read(state_path) if state_path.exists() else {"protocol": PROTOCOL, "runs": []}
    known = {r["id"]: r for r in state["runs"]}
    started = 0
    for planned in plan["runs"]:
        row = known.get(planned["id"])
        if row and row.get("status") == "finished":
            continue
        if limit_runs is not None and started >= limit_runs:
            break
        started += 1
        if row is None:
            row = {**planned, "status": "starting"}
            state["runs"].append(row)
            known[row["id"]] = row
        directory = output / "runs" / row["id"]
        source = (output / "cases" / row["case"] / "source.cpp").read_text(encoding="utf-8")
        # Stable request key makes retrying the CLI reuse the same session.
        key = "evidence-run-" + digest(str(output.resolve()) + row["id"])[:40]
        doc = api.request("/api/sessions", {"code": source, "max_attempts": plan["max_attempts"],
            "evidence_profile": row["profile"], "study_seed": row["seed"], "request_key": key,
            "success_objective": plan.get("success_objective", "confirmed_acceleration"),
            "verification_profile":plan.get("verification_profile","standard")})
        row["session_id"] = doc["id"]
        write(state_path, state)
        doc = wait_idle(api, doc["id"])
        if not doc["attempts"] and doc["status"] == "ready":
            actual = api.request(f'/api/sessions/{doc["id"]}/prompt-preview?profile={row["profile"]}')
            if actual["runtime"] != plan["runtime"] or actual["implementation_sha256"] != plan["implementation_sha256"]:
                raise ValueError("Runtime settings changed since preparation; prepare a new experiment")
        if doc["status"] not in TERMINAL and doc.get("mode") != "auto":
            # Fresh protocol sessions may enter auto; interrupted/duplicate runs
            # never receive a hidden extra request or handwritten fix.
            if doc["attempts"]:
                raise ValueError("Stopped study session needs inspection; it will not resume automatically")
            api.request(f'/api/sessions/{doc["id"]}/control', {"action": "auto", "request_key": "study-auto-" + digest(row["id"])[:32]})
        while True:
            doc = api.request(f'/api/sessions/{doc["id"]}')
            write(directory / "session.json", doc)
            from Backend.generation_context import restart_pending
            duplicate_restart = doc["status"] == "duplicate" and doc["mode"] == "auto" and restart_pending(doc)
            if not doc.get("active_job") and ((doc["status"] in TERMINAL and not duplicate_restart) or doc["mode"] != "auto"):
                break
            progress = (len(doc["attempts"]), doc.get("stage"), doc["status"])
            if progress != row.get("last_progress"):
                print(f'  {row["id"]}: attempts={progress[0]}, stage={progress[1]}, status={progress[2]}', flush=True)
                row["last_progress"] = progress
            time.sleep(2)
        row.update(status="finished", terminal_status=doc["status"])
        write(state_path, state)
        summarize(output)
        print(f'{row["id"]}: {doc["status"]}, calls={len(doc["attempts"])}', flush=True)


def session_outcome(doc):
    attempts = doc["attempts"]
    manual = any(r.get("origin") != "qwen" for a in attempts for r in a.get("revisions", []))
    correct = []
    transformed = []
    vectorized = []
    source_returns = []
    performance = []
    try:
        source_identity = function_digest(doc["source"])
    except (KeyError, ValueError):
        source_identity = None
    for a in attempts:
        if (a.get("duplicate_match") or {}).get("reason") == "same_as_source":
            source_returns.append(a["number"])
        revisions = a.get("revisions", [])
        if not revisions or a.get("checked_revision") != revisions[-1]["number"]:
            continue
        feedback = a.get("confirmation") or a.get("feedback") or {}
        if feedback.get("validation_passed") is True:
            correct.append(a["number"])
            if feedback.get("vectorization_decision", {}).get("eligible") is True:
                vectorized.append(a["number"])
            try:
                identity = revisions[-1].get("function_sha256") or function_digest(revisions[-1]["code"])
            except (KeyError, ValueError):
                identity = None
            if identity is not None and source_identity is not None and identity != source_identity:
                from Backend.candidate_qualification import transformation_scope
                if transformation_scope(doc["source"], revisions[-1]["code"]) == "changed_loop_code":
                    transformed.append(a["number"])
            performance.append({"attempt": a["number"], "decision": feedback.get("decision"),
                "candidate_simd_present": (feedback.get("compiler_feedback") or {}).get("packed_simd_present"),
                "measurements": [{k: result.get(k) for k in (
                    "config", "valid", "speedup", "speedup_ci_low", "speedup_ci_high", "speedup_cv", "sample_count")}
                    for result in feedback.get("results", [])]})
    best = doc.get("best")
    confirmed = bool(best and (best.get("confirmation") or {}).get("validation_passed") is True
                     and (best.get("confirmation") or {}).get("decision", {}).get("eligible") is True)
    usages = [a.get("usage") or {} for a in attempts]
    usage_complete = all("prompt_tokens" in u and "completion_tokens" in u for u in usages)
    return {"calls": len(attempts), "correct": bool(correct), "confirmed_acceleration": confirmed,
            "correct_transformation": bool(transformed),
            "vectorized_transformation": bool(vectorized),
            "first_vectorized_transformation_attempt": min(vectorized) if vectorized else None,
            "first_correct_transformation_attempt": min(transformed) if transformed else None,
            "source_return_attempts": source_returns, "source_returned": bool(source_returns),
            "correctness_outcome": "verified_transformation" if transformed else
                "verified_candidate" if correct else "source_return_only" if source_returns else "no_verified_candidate",
            "baseline_simd_present": ((doc.get("baseline") or {}).get("compiler_feedback") or {}).get("packed_simd_present"),
            "performance_vs_compiler_baseline": performance,
            "performance_evaluated": any(m.get("valid") is True and m.get("speedup") is not None
                for observation in performance for m in observation["measurements"]),
            "first_correct_attempt": min(correct) if correct else None,
            "confirmed_attempt": best["attempt"] if confirmed else None,
            "prompt_tokens": sum(u["prompt_tokens"] for u in usages) if usage_complete else None,
            "completion_tokens": sum(u["completion_tokens"] for u in usages) if usage_complete else None,
            "work_seconds": doc.get("work_seconds"), "manual_edits": manual,
            "manual_intervention": manual or bool(doc.get("study_deviations")),
            "protocol_deviations": doc.get("study_deviations", []),
            "terminal_status": doc["status"],
            "candidate_failures": {s: sum(a["status"] == s for a in attempts) for s in (
                "invalid_response", "policy_rejected", "duplicate", "infrastructure_error")},
            "verification_failures": {stage: sum((a.get("confirmation") or a.get("feedback") or {}).get("failure_stage") == stage
                for a in attempts) for stage in ("sanitizer", "sanitizer_correctness", "correctness", "compile", "infrastructure")}}


def summarize(output):
    output = Path(output)
    plan = read(output / "plan.json")
    state = read(output / "run-state.json") if (output / "run-state.json").exists() else {"runs": []}
    rows = []
    for row in state["runs"]:
        path = output / "runs" / row["id"] / "session.json"
        if row["status"] == "finished" and path.exists():
            rows.append({**row, **session_outcome(read(path))})
    by_profile = {}
    for profile in plan.get("profiles", list(PROFILES)):
        data = [r for r in rows if r["profile"] == profile and not r["manual_intervention"]]
        by_profile[profile] = {"completed": len(data), "planned": sum(r["profile"] == profile for r in plan["runs"]),
            "correct_fraction": sum(r["correct"] for r in data) / len(data) if data else None,
            "correct_transformation_fraction": sum(r["correct_transformation"] for r in data) / len(data) if data else None,
            "vectorized_transformation_fraction": sum(r["vectorized_transformation"] for r in data) / len(data) if data else None,
            "source_return_fraction": sum(r["source_returned"] for r in data) / len(data) if data else None,
            "performance_evaluated_runs": sum(r["performance_evaluated"] for r in data),
            "confirmed_fraction_among_correct_transformations": (
                sum(r["confirmed_acceleration"] for r in data if r["correct_transformation"]) /
                sum(r["correct_transformation"] for r in data)) if any(r["correct_transformation"] for r in data) else None,
            "confirmed_acceleration_fraction": sum(r["confirmed_acceleration"] for r in data) / len(data) if data else None,
            "model_calls": sum(r["calls"] for r in data),
            "success_by_attempt": {str(budget): {
                "correct_fraction": sum(r["first_correct_attempt"] is not None and r["first_correct_attempt"] <= budget for r in data) / len(data) if data else None,
                "correct_transformation_fraction": sum(r["first_correct_transformation_attempt"] is not None and r["first_correct_transformation_attempt"] <= budget for r in data) / len(data) if data else None,
                "vectorized_transformation_fraction": sum(r["first_vectorized_transformation_attempt"] is not None and r["first_vectorized_transformation_attempt"] <= budget for r in data) / len(data) if data else None,
                "confirmed_fraction": sum(r["confirmed_attempt"] is not None and r["confirmed_attempt"] <= budget for r in data) / len(data) if data else None}
                for budget in sorted({1, plan.get("max_attempts", 20)} | {b for b in (3, 5, 10, 20) if b <= plan.get("max_attempts", 20)})},
            "families": {family: {"runs": len(group),
                "correct_fraction": sum(r["correct"] for r in group) / len(group),
                "confirmed_fraction": sum(r["confirmed_acceleration"] for r in group) / len(group)}
                for family in sorted({r["family"] for r in data})
                for group in [[r for r in data if r["family"] == family]]}}
    contrasts = []
    pairs = [("code_summary", "metrics_summary"), ("metrics_summary", "recommendations_summary"),
             ("code_counterexample", "metrics_counterexample"), ("metrics_counterexample", "recommendations_counterexample")]
    pairs += [(p + "_summary", p + "_counterexample") for p in ("code", "metrics", "recommendations")]
    pairs += [("code_counterexample", "adaptive_metrics_counterexample"),
              ("metrics_counterexample", "adaptive_metrics_counterexample")]
    for left, right in pairs:
        indexed = {(r["case"], r["seed"], r["profile"]): r for r in rows if not r["manual_intervention"]}
        paired = [(indexed[(r["case"], r["seed"], left)], r) for r in rows if r["profile"] == right
                  and (r["case"], r["seed"], left) in indexed and not r["manual_intervention"]]
        contrasts.append({"from": left, "to": right, "paired_runs": len(paired),
            "delta_correct_fraction": sum(int(b["correct"]) - int(a["correct"]) for a,b in paired) / len(paired) if paired else None,
            "delta_correct_transformation_fraction": sum(int(b["correct_transformation"]) - int(a["correct_transformation"]) for a,b in paired) / len(paired) if paired else None,
            "delta_source_return_fraction": sum(int(b["source_returned"]) - int(a["source_returned"]) for a,b in paired) / len(paired) if paired else None,
            "delta_confirmed_fraction": sum(int(b["confirmed_acceleration"]) - int(a["confirmed_acceleration"]) for a,b in paired) / len(paired) if paired else None})
    report = {"protocol": plan.get("protocol", PROTOCOL), "planned_runs": len(plan["runs"]), "finished_runs": len(rows),
              "model_calls": sum(r["calls"] for r in rows), "profiles": by_profile, "paired_contrasts": contrasts,
              "runs": rows, "complete": len(rows) == len(plan["runs"]),
              "outcome_definitions": {
                  "correct": "Current checked candidate passed the recorded correctness checks; source copies skipped by duplicate detection are reported separately.",
                  "correct_transformation": "Correct checked candidate with changed loop tokens; unchanged SOURCE loops with added guards are excluded. This structural screen needs substantive-change review and does not imply useful optimization, SIMD execution or universal equivalence.",
                  "source_returned": "An answer copied SOURCE; no new transformation was verified, and this is not a correctness failure.",
                  "confirmed_acceleration": "Fresh independent confirmation against SOURCE compiled with the same GCC/Clang optimization flags, subject to CI, CV, sample and SIMD gates.",
                  "baseline_simd_present": "Packed instructions in compiled SOURCE; presence does not establish which runtime path executed."},
              "interpretation": "No inference results exist yet." if not rows else "Pilot descriptive statistics; inspect families, censoring, and paired contrasts before drawing conclusions."}
    write(output / "summary.json", report)
    lines = ["# Сравнение входных данных Qwen", "", f'Завершено {len(rows)}/{len(plan["runs"])} прогонов; запросов к модели: {report["model_calls"]}.', "",
             "| Режим | Завершено | Проверенные изменения корректны | Возвраты SOURCE | Сессии с измерением скорости | Ускорение над компилятором подтверждено |", "|---|---:|---:|---:|---:|---:|"]
    for profile, values in by_profile.items():
        fmt = lambda value: "—" if value is None else f"{value:.1%}"
        lines.append(f'| {PROFILES[profile][0]} | {values["completed"]}/{values["planned"]} | {fmt(values["correct_transformation_fraction"])} | {fmt(values["source_return_fraction"])} | {values["performance_evaluated_runs"]} | {fmt(values["confirmed_acceleration_fraction"])} |')
    lines += ["", "Корректность и ускорение оцениваются отдельно. Возврат исходной функции не считается новым преобразованием или ошибкой корректности. Корректное изменение может быть избыточным и не ускорять код.",
              "Ускорение сравнивается с исходником, собранным теми же оптимизирующими компиляторами. Наличие SIMD в исходнике сохраняется отдельно в JSON.",
              "Если корректный кандидат не получен и скорость не измерялась, отсутствие подтверждённого ускорения не доказывает замедление.",
              "Пустые результаты обозначают отсутствие прогона. Корпус небольшой; варианты одного семейства нельзя считать независимыми алгоритмами.", ""]
    (output / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare", "run", "summarize"])
    parser.add_argument("--api-url", default="http://localhost:8000")
    parser.add_argument("--output", type=Path, default=ROOT / "work/evidence-study-20261009")
    parser.add_argument("--allow-model-requests", action="store_true")
    parser.add_argument("--limit-runs", type=int)
    parser.add_argument("--profiles", nargs="+", choices=list(PROFILES))
    parser.add_argument("--cases", nargs="+")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--max-attempts", type=int, default=20)
    parser.add_argument("--success-objective", choices=["confirmed_acceleration", "correct_transformation", "vectorized_transformation"], default="confirmed_acceleration")
    parser.add_argument("--corpus", type=Path)
    parser.add_argument("--verification-profile",choices=["standard","tsvc1d_v1"],default="standard")
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(API(args.api_url), args.output, corpus=args.corpus, repeats=args.repeats,
                profiles=args.profiles, case_ids=args.cases, max_attempts=args.max_attempts,
                success_objective=args.success_objective,verification_profile=args.verification_profile)
    elif args.command == "run":
        run(API(args.api_url), args.output, allow_model_requests=args.allow_model_requests, limit_runs=args.limit_runs)
    else:
        summarize(args.output)


if __name__ == "__main__":
    main()
