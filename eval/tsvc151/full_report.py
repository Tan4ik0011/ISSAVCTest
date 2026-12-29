"""Audit one full TSVC2 LLM run from its immutable and atomic local artifacts."""

from __future__ import annotations

import argparse
import csv
import io
import json
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.benchmark_stats import strict_benchmark_decision
from Backend.candidate_patch import apply_response, digest
from Backend.evidence_study import implementation_hash
from Backend.execution_receipt import native_origin, sha
from Backend.generated_tsvc import TIMING_PROTOCOL
from Backend.generation_client import GenerationClient
from Backend.numerical_contract import contract
from Backend.tsvc_context import catalog

from . import pilot_report
from .full_run import BRANCH, CATALOG, LIMIT, PROTOCOL, SPEC_FIELDS, json_sha
from .pilot import file_sha
from .pilot_report import _binding, _Snapshot, _timings, _write_text

VERSION = "tsvc2_full_llm_report_v1"
KNOWN_MEMORY_CASE = "s293"
NEW_SIMD = {"first_time_packed_compute", "useful_memory_simd"}


def validate_ledger(protocol: dict, specs: list[dict], ledger: list[dict]) -> set[tuple]:
    caps = {row["case"]: row["search_request_limit"] for row in specs}
    if (
        protocol["per_function_limit"] != LIMIT
        or len(caps) != len(specs)
        or any(type(value) is not int or not 0 <= value <= LIMIT for value in caps.values())
        or protocol["maximum_requests"] != sum(caps.values())
        or len(ledger) > protocol["maximum_requests"]
    ):
        raise ValueError("Full TSVC2 request allocation changed")
    reservations = set()
    for entry in ledger:
        case, number = entry["case"], entry["target_attempt"]
        identity = f"{PROTOCOL}:{BRANCH}:{case}:generate-{number}"
        expected = "full-tsvc2-" + digest(identity)[:48]
        if (
            type(number) is not int or not 1 <= number <= caps.get(case, 0)
            or entry["key"] != expected or (case, number) in reservations
        ):
            raise ValueError("Full TSVC2 ledger identity or allocation changed")
        reservations.add((case, number))
    return reservations


def replay_candidate(source: str, attempt: dict, protocol: dict) -> dict | None:
    transport = protocol["cpp_transport"]
    if attempt.get("model") != protocol["model_alias"] or (
        attempt.get("output_format") != transport
    ):
        raise ValueError("Attempt model or transport differs from the full-run protocol")
    revisions = attempt.get("revisions") or []
    if not revisions:
        return None
    revision = revisions[0]
    if (
        len(revisions) != 1 or revision.get("number") != 1
        or revision.get("origin") != "qwen"
        or attempt.get("cpp_transport") != transport
    ):
        raise ValueError("Candidate lacks the frozen LLM provenance")
    reply = {key: attempt.get(key) for key in (
        "raw_response", "finish_reason", "usage", "reasoning_content", "cpp_transport",
    )}
    parsed = GenerationClient.parse_cpp(reply, original=source)
    envelope = {"replacement_function": parsed.function, "required_headers": parsed.headers,
                "explanation": parsed.explanation}
    code = apply_response(source, parsed.function, parsed.headers, validate=False)
    if (
        attempt.get("normalized_response") != envelope
        or revision["code"] != code or revision["sha256"] != digest(code)
    ):
        raise ValueError("Saved candidate differs from exact model response replay")
    return revision


def native_receipt(report: dict, source: str, candidate: str, implementation: str) -> dict:
    receipt = report.get("execution_receipt") or {}
    fields = receipt.get("native_result_keys")
    job_id = receipt.get("job_id")
    phase = receipt.get("measurement_phase")
    if (
        receipt.get("version") != "native_execution_v43" or not job_id
        or not isinstance(fields, list) or any(not isinstance(key, str) for key in fields)
        or fields != sorted(set(fields))
        or not {"native_origin", "success"} <= set(fields)
        or "execution_receipt" in fields or any(key not in report for key in fields)
        or phase is not None and (type(phase) is not int or phase not in {0, 1})
    ):
        raise ValueError("Invalid native receipt layout")
    request = {
        "job_id": job_id, "kind": "generated", "original_code": source,
        "optimized_code": candidate, "verification_profile": "tsvc151_v1",
    }
    if phase is not None:
        request["measurement_phase"] = phase
    origin = native_origin(request, job_id, implementation=implementation)
    unsigned = {key: value for key, value in receipt.items() if key != "sha256"}
    if (
        any(receipt.get(key) != value for key, value in origin.items())
        or report.get("native_origin") != origin
        or receipt.get("request_sha256") != sha(request)
        or receipt.get("sha256") != sha(unsigned)
        or receipt.get("native_result_sha256") != sha({key: report[key] for key in fields})
        or receipt.get("measurement_protocol_sha256")
           != sha(report.get("measurement_protocol"))
    ):
        raise ValueError("Native receipt digest or source/candidate binding changed")
    return receipt


def memory_review(
    snapshot: _Snapshot, spec: dict, attempt: dict, implementation: str,
) -> dict:
    candidate = attempt["candidate_sha256"]
    path = snapshot.directory / "gates" / spec["case"] / f"memory-review-{candidate}.json"
    if not candidate or not path.exists():
        return {"status": "not_run"}
    review = snapshot.read(path)
    _binding(review, spec["source_sha256"], candidate)
    if (
        review.get("policy") != "independent_tsvc_memory_review_v1"
        or review.get("implementation_sha256") != implementation
        or review.get("numerical_contract_sha256") != contract("strict")["sha256"]
        or review.get("uses_private_inputs") is not False
    ):
        raise ValueError("Independent memory SIMD review identity changed")
    decisions = [review.get(key) for key in (
        "semantic_correctness", "substantive_memory_simd", "decision",
    )]
    status = "rejected" if "rejected" in decisions else "pending_review"
    if all(value == "accepted" for value in decisions):
        qualified = (
            attempt["checked_current_revision"] is True
            and attempt["native_receipt_bound"] is True
            and attempt["validation_passed"] is True
            and attempt["public_specials"]["status"] == "passed"
            and attempt["closed_qualification"]["status"] == "passed"
        )
        status = "accepted" if qualified else "missing_qualification"
    return {
        "status": status,
        "review_sha256": snapshot.hashes[path.relative_to(snapshot.directory).as_posix()],
    }


def classify_simd(case: str, attempt: dict, memory: dict, baseline: dict) -> str | None:
    if attempt.get("accepted_correctness_and_simd"):
        counts = tuple(baseline[compiler] for compiler in ("GCC", "Clang"))
        if counts == (0, 0):
            return "first_time_packed_compute"
        if any(count is not None and count > 0 for count in counts):
            return "preexisting_packed_compute"
        return "unknown_baseline_packed_compute"
    if memory["status"] == "accepted":
        return "known_memory_simd" if case == KNOWN_MEMORY_CASE else "useful_memory_simd"
    return None


def speed_confirmation(initial: dict, repeat: dict | None, *, qualified: bool) -> dict:
    settings = {"min_speedup": 1.0, "max_cv": 0.10, "min_samples": 15}
    initial_ok, initial_reason = strict_benchmark_decision(initial, **settings)
    outcome = {"status": "not_qualified", "initial_reason": initial_reason}
    if qualified:
        outcome["status"] = "awaiting_repeat" if initial_ok else "initial_threshold_not_met"
    if repeat is None:
        return outcome

    original_job = initial["execution_receipt"]
    repeat_job = repeat["execution_receipt"]
    if (
        original_job["job_id"] == repeat_job["job_id"]
        or original_job.get("measurement_phase") not in {None, 1}
        or type(repeat_job.get("measurement_phase")) is not int
        or repeat_job["measurement_phase"] != 0
    ):
        raise ValueError("Acceleration requires distinct phase-1 and phase-0 jobs")
    repeat_ok, repeat_reason = strict_benchmark_decision(repeat, **settings)
    for phase, report in enumerate((repeat, initial)):
        protocol = report.get("measurement_protocol") or {}
        if not protocol and report.get("success") is False:
            continue
        if (
            type(protocol.get("measurement_phase")) is not int
            or protocol["measurement_phase"] != phase
            or protocol.get("timing_protocol") != TIMING_PROTOCOL
            or protocol.get("benchmark_storage") != "original_global_arrays"
            or protocol.get("restore_outside_timer") is not True
            or protocol.get("pairs_alternate_order") is not True
            or report.get("benchmark_size") != 32000
        ):
            raise ValueError("Native phase or TSVC2 timing geometry changed")
    if qualified:
        outcome["status"] = "confirmed" if initial_ok and repeat_ok else "threshold_not_met"
    outcome.update({
        "repeat_reason": repeat_reason,
        "initial_job_id": original_job["job_id"], "repeat_job_id": repeat_job["job_id"],
        "repeat_timings": [
            {**timing, "qualification": "repeat_measurement"} for timing in _timings(repeat)
        ],
    })
    return outcome


def _reopen(snapshot: _Snapshot, hashes: dict, name: str) -> dict:
    value = snapshot.read(snapshot.directory / name)
    if snapshot.hashes[name] != hashes.get(name):
        raise ValueError("Controller snapshot advanced during reporting; retry")
    return value


def _baseline_counts(snapshot: _Snapshot, row: dict, baseline: dict) -> dict:
    if row["status"] != "complete":
        return {"GCC": None, "Clang": None}
    saved = snapshot.read(snapshot.directory / "baseline/cases" / f"{row['case_id']}.json")
    if (
        any(saved.get(key) != row[key] for key in (
            "case_id", "source", "source_sha256", "verifier_inputs_sha256", "status",
        ))
        or saved.get("identity_sha256") != baseline["identity_sha256"]
        or saved.get("flags") != baseline["identity"]["flags"]
    ):
        raise ValueError("Per-case compiler baseline identity changed")
    counts = {}
    for compiler in ("GCC", "Clang"):
        assembly = saved["target_assembly"][compiler]
        count = assembly.get("packed_compute_operation_count")
        if assembly["compile_ok"] is not True or type(count) is not int or count < 0:
            raise ValueError("Per-case compiler baseline assembly is incomplete")
        counts[compiler] = count
    return counts


def _enrich_attempt(
    snapshot: _Snapshot, spec: dict, source: str, saved: dict, attempt: dict,
    protocol: dict, baseline: dict,
) -> None:
    revision = replay_candidate(source, saved, protocol)
    attempt["model_provenance"] = "replayed" if revision else "no_revision"
    initial = saved.get("feedback") or {}
    if saved.get("confirmation"):
        raise ValueError("Inline confirmations differ from the independent repeat policy")
    implementation = protocol["implementation_sha256"]
    if initial:
        if not revision or not attempt["checked_current_revision"]:
            raise ValueError("Native feedback is not bound to the checked model revision")
        receipt = native_receipt(initial, source, revision["code"], implementation)
        keys = receipt["native_result_keys"]
        compiler = initial.get("compiler_feedback") or {}
        packed = compiler.get("packed_compute_operation_count")
        if attempt["simd_eligible"] is True and (
            "compiler_feedback" not in keys or type(packed) is not int or packed <= 0
        ):
            raise ValueError("Packed-compute decision lacks native SIMD evidence")
        if attempt["validation_passed"] is True and "validation_passed" not in keys:
            raise ValueError("Correctness decision lacks a native receipt")
    memory = memory_review(snapshot, spec, attempt, implementation)
    simd = classify_simd(spec["case"], attempt, memory, baseline)
    attempt["memory_review"] = memory
    attempt["simd_acceptance"] = simd
    attempt["new_simd"] = simd in NEW_SIMD and spec["case"] != KNOWN_MEMORY_CASE

    repeat = None
    if revision and initial:
        path = (snapshot.directory / "confirmations" / spec["case"]
                / f"{revision['sha256']}.json")
        if path.exists():
            repeat = snapshot.read(path)
            receipt = native_receipt(repeat, source, revision["code"], implementation)
            if set(repeat) != {"execution_receipt", *receipt["native_result_keys"]}:
                raise ValueError("Independent repeat must be the unmodified native result")
    attempt["speed_confirmation"] = speed_confirmation(
        initial, repeat, qualified=simd is not None,
    )


def _summarize(report: dict) -> None:
    rows = report["cases"]
    counts = report["summary"]

    def count_cases(predicate):
        return sum(any(predicate(a) for a in row["attempts"]) for row in rows)

    kinds = {
        "accepted_first_time_packed_compute": {"first_time_packed_compute"},
        "accepted_preexisting_packed_compute": {"preexisting_packed_compute"},
        "accepted_unknown_baseline_packed_compute": {"unknown_baseline_packed_compute"},
        "accepted_useful_memory_simd": {"known_memory_simd", "useful_memory_simd"},
        "accepted_known_s293": {"known_memory_simd"},
    }
    for label, statuses in kinds.items():
        counts[label] = count_cases(
            lambda attempt, statuses=statuses: attempt["simd_acceptance"] in statuses,
        )
    counts["accepted_simd_functions"] = count_cases(
        lambda attempt: attempt["simd_acceptance"] is not None,
    )
    counts["new_accepted_functions"] = count_cases(lambda attempt: attempt["new_simd"])
    counts["confirmed_accelerations"] = count_cases(
        lambda attempt: attempt["speed_confirmation"]["status"] == "confirmed",
    )
    counts["confirmed_new_accelerations"] = count_cases(
        lambda a: a["new_simd"] and a["speed_confirmation"]["status"] == "confirmed",
    )
    counts["llm_replayed_candidates"] = sum(
        a["model_provenance"] == "replayed" for row in rows for a in row["attempts"]
    )
    counts["pending_structural_review"] = [row["case_id"] for row in rows if any(
        a["simd_eligible"] is True and a["validation_passed"] is True
        and a["public_specials"]["status"] == "passed"
        and a["closed_qualification"]["status"] == "passed"
        and a["structural_review"]["status"] in {"not_run", "pending_review"}
        for a in row["attempts"]
    )]


def build_summary(input_dir: Path) -> dict:
    directory = Path(input_dir).resolve()
    report = pilot_report.build_summary(directory)
    snapshot = _Snapshot(directory)
    hashes = report["provenance"]["input_file_sha256"]
    protocol = _reopen(snapshot, hashes, "protocol.json")
    state = _reopen(snapshot, hashes, "state.json")
    baseline = _reopen(snapshot, hashes, "baseline/report.json")
    if (
        protocol["protocol"] != PROTOCOL or protocol["branch"] != BRANCH
        or protocol["catalog_sha256"] != file_sha(CATALOG)
        or protocol["implementation_sha256"] != implementation_hash()
        or protocol["baseline_report_sha256"] != json_sha(baseline)
    ):
        raise ValueError("Full TSVC2 report implementation, catalog or baseline changed")
    specs, runs = protocol["cases"], state["runs"]
    canonical = {case["id"] for case in catalog()["cases"]}
    if len(specs) != 151 or {row["case"] for row in specs} != canonical:
        raise ValueError("Full TSVC2 report requires all 151 pinned cases")
    ledger = validate_ledger(protocol, specs, state["model_request_ledger"])
    compiled = {row["case_id"]: row for row in baseline["cases"]}
    session_ids = [run["session_id"] for run in runs if run.get("session_id")]
    if len(session_ids) != len(set(session_ids)):
        raise ValueError("Duplicate full-run session identity")
    settled = state["status"] == "finished"
    for spec, run, row in zip(specs, runs, report["cases"], strict=True):
        case = spec["case"]
        if any(spec[key] != run.get(key) for key in SPEC_FIELDS):
            raise ValueError("Full TSVC2 frozen case specification changed")
        counts = _baseline_counts(snapshot, compiled[case], baseline)
        row["baseline_packed_compute"] = counts
        name = f"sessions/{case}.json"
        settled &= run.get("finished") is True and not run.get("pending_action")
        if name not in hashes:
            settled &= not run.get("session_id") and spec["search_request_limit"] == 0
            continue
        document = _reopen(snapshot, hashes, name)
        if document["id"] != run["session_id"]:
            raise ValueError("Full TSVC2 session identity changed")
        if (
            document.get("verification_profile") != "tsvc151_v1"
            or document.get("max_attempts") != LIMIT
            or document.get("numerical_contract") is not None
        ):
            raise ValueError("Saved session differs from strict full-run settings")
        settled &= not document.get("active_job")
        for saved, attempt in zip(document["attempts"], row["attempts"], strict=True):
            if (case, saved["number"]) not in ledger:
                raise ValueError("Unreserved model attempt or snapshot advanced; retry")
            _enrich_attempt(
                snapshot, spec, document["source"], saved, attempt, protocol, counts,
            )
    report["version"] = VERSION
    report["incomplete_snapshot"] = not settled
    report["settled"] = bool(settled)
    report["phase"] = state.get("phase")
    report["denominators"]["full_run_functions"] = report["denominators"].pop(
        "pilot_functions",
    )
    report["provenance"]["input_file_sha256"].update(snapshot.hashes)
    report["provenance"]["full_reporter_sha256"] = file_sha(Path(__file__))
    report["limitations"] = [
        "Native correctness, useful SIMD and reproducible acceleration are separate.",
        "First-time packed compute requires zero baseline packed compute in GCC and Clang.",
        "Useful memory SIMD requires independent public-source review and both gates.",
        "The known memory-SIMD result for s293 is excluded from new-candidate counts.",
        "Closed inputs, raw model responses and native logs are omitted.",
    ]
    _summarize(report)
    return report


def _markdown(report: dict) -> str:
    counts = report["summary"]
    lines = [
        "# TSVC2 — полный LLM-прогон", "",
        f"Статус **{report['status']}**. Завершённый снимок — {report['settled']}.",
        f"Функций с попытками {report['denominators']['attempted_functions']} из 151.",
        f"Попыток {counts['actual_attempts']} из {counts['maximum_requests']}. "
        f"Ответов {counts['responses_received']}. "
        f"Воспроизведено кандидатов из ответов LLM {counts['llm_replayed_candidates']}.",
        f"Статусы попыток {counts['attempt_statuses']}.", "",
        f"Функций, прошедших основную проверку {counts['native_correct_functions']}. "
        f"Открытую {counts['public_specials_passed_functions']}. "
        f"Закрытую {counts['closed_qualification_passed_functions']}.",
        f"Принято с новыми упакованными вычислениями "
        f"{counts['accepted_first_time_packed_compute']}. "
        f"С SIMD в исходной сборке {counts['accepted_preexisting_packed_compute']}. "
        f"С полезным SIMD памяти {counts['accepted_useful_memory_simd']}.",
        f"Новых результатов сверх известного s293 **{counts['new_accepted_functions']}**.",
        f"Ускорение подтвердилось в двух порядках замера "
        f"для **{counts['confirmed_accelerations']}** функций.",
        "Ожидают структурного ревью "
        + (", ".join(counts["pending_structural_review"]) or "0") + ".", "",
        "| Функция | Попытка | SIMD | Повторный замер | SHA кандидата |",
        "|---|---:|---|---|---|",
    ]
    for row in report["cases"]:
        for attempt in row["attempts"]:
            if attempt["simd_acceptance"]:
                lines.append(
                    f"| {row['case_id']} | {attempt['number']} | "
                    f"{attempt['simd_acceptance']} | "
                    f"{attempt['speed_confirmation']['status']} | "
                    f"`{attempt['candidate_sha256']}` |"
                )
    lines.extend(("", f"SHA протокола `{report['provenance']['protocol_sha256']}`.", ""))
    return "\n".join(lines)


def write_report(input_dir: Path, output_dir: Path) -> dict:
    source, target = Path(input_dir).resolve(), Path(output_dir).resolve()
    protected = ("sessions", "gates", "baseline", "confirmations")
    if target == source or any(
        target == source / name or source / name in target.parents for name in protected
    ):
        raise ValueError("Choose an output directory outside controller artifacts")
    report = build_summary(source)
    write_json(target / "summary.json", report)
    _write_text(target / "RESULTS.md", _markdown(report))
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow((
        "case", "attempts", "terminal_reason", "baseline_gcc_packed_compute",
        "baseline_clang_packed_compute", "accepted_simd", "new_simd",
        "confirmed_acceleration",
    ))
    for row in report["cases"]:
        attempts = row["attempts"]
        accepted = {a["simd_acceptance"] for a in attempts if a["simd_acceptance"]}
        writer.writerow((
            row["case_id"], len(attempts), row["terminal_reason"],
            row["baseline_packed_compute"]["GCC"], row["baseline_packed_compute"]["Clang"],
            "|".join(sorted(accepted)),
            any(a["new_simd"] for a in attempts),
            any(a["speed_confirmation"]["status"] == "confirmed" for a in attempts),
        ))
    _write_text(target / "cases.csv", stream.getvalue())
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = write_report(args.input, args.output)
    except (ValueError, KeyError, OSError) as error:
        print(json.dumps({"error": str(error)}), flush=True)
        return 1
    print(json.dumps({"status": report["status"], **report["summary"]}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
