"""Read-only, evidence-limited audit of a closed standalone experiment.

No native code or model requests are executed here. Numeric mismatches establish
failed behavior, not a guessed dependence/aliasing cause. Archive output is a
separate directory; the recorded experiment and its protocol are never rewritten.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from collections import Counter
from pathlib import Path

from Backend.atomic_json import write_json

CONTROLS = {"s271", "s1113"}
NON_FAILURES = {"successful_action", "accepted", "manual_review"}


def _message(value):
    if isinstance(value, dict):
        return "\n".join(_message(item) for item in value.values())
    if isinstance(value, list):
        return "\n".join(_message(item) for item in value)
    return "" if value is None else str(value)


def classify_failure(action, result, *, code="", model_action=None):
    """Classify the observed gate failure; do not promote a hypothesis to proof."""
    status = result.get("status", "")
    message = _message(result.get("error")) + "\n" + _message(result.get("failure"))
    if status == "compile_failed":
        message += "\n" + "\n".join(
            _message(report.get("diagnostics")) for report in result.get("reports", [])
        )
    lower = message.lower()
    secondary = []
    uncertainty = []
    observation = {}
    category, detail, owner = "unresolved", status or "unknown_status", "unresolved"
    reason = "The saved result does not establish a more specific cause."
    if result.get("accepted"):
        category, detail, owner = "accepted", "accepted_acceleration", "none"
        reason = "The saved final gate accepted this candidate."
    elif any(
        word in lower
        for word in ("budget exhausted", "token budget", "time budget", "insufficient_time")
    ) or status == ("insufficient_time_for_action"):
        category, detail, owner = "budget_exhausted", "resource_ceiling", "budget"
        reason = message.strip() or status
    elif status in {"generated_compile_failure", "compile_error", "compile_failed"}:
        category, owner = "instruction_error", "model"
        if any(
            word in lower
            for word in (
                "cannot convert",
                "no matching function",
                "too few arguments",
                "too many arguments",
                "incompatible type",
                "invalid conversion",
            )
        ):
            detail = "wrong_signature"
        elif any(
            word in lower
            for word in (
                "target specific option mismatch",
                "requires target feature",
                "needs target feature",
            )
        ):
            detail = "unsupported_extension"
        elif ("_mm" in message or "_MM" in message) and any(
            word in lower for word in ("not declared", "undeclared", "unknown builtin")
        ):
            detail = "undeclared_instruction_or_constant"
        else:
            detail = "generated_cpp_compile_error"
            uncertainty.append(
                "Compilation failure is not automatically an intrinsic error."
            )
        reason = "Compiler diagnostics rejected the generated C++: " + message.strip()
        if "avx512" in lower or "avx512" in code.lower():
            secondary.append("unsupported_extension_indicated")
            uncertainty.append(
                "AVX-512 is outside -mavx2; a signature error may be the "
                "first observed gate, before target checking."
            )
    elif status == "unsupported_hypothesis":
        category, detail, owner = (
            "unsupported_hypothesis",
            "documented_tool_scope",
            "interaction",
        )
        reason = message.strip() or "The tool cannot express the proposed hypothesis."
        uncertainty.append(
            "No C++ experiment ran; this is neither a numeric counterexample "
            "nor evidence that the proposed transformation is wrong."
        )
    elif status == "policy_rejected":
        category, detail, owner = "harness_policy", "policy_rejection", "harness_policy"
        reason = (
            message.strip() or "The policy gate rejected the candidate before execution."
        )
        uncertainty.append(
            "A policy rejection alone does not prove numeric incorrectness "
            "or a harness defect."
        )
        if re.search(r"_mm\w*fmadd", code):
            secondary.append("explicit_fma_outside_strict_contract")
            owner = "model_constraint"
    elif status in {
        "public_correctness_failed",
        "closed_correctness_failed",
        "native_validation_failed",
    }:
        failure = result.get("failure") or {}
        observation = failure.get("counterexample") or {}
        if any(
            word in lower
            for word in (
                "heap-buffer-overflow",
                "stack-buffer-overflow",
                "out-of-bounds",
                "index out of bounds",
            )
        ):
            category, detail, owner = (
                "dependence_bounds_effects",
                "bounds_violation",
                "model",
            )
            reason = "The saved sanitizer diagnostic reports a memory bounds violation."
        elif observation.get("first_buffer") in {
            "tsvc_observed_scalar",
            "observed_scalar",
            "return",
            "xx",
            "yy",
            "xx_pointer",
            "yy_pointer",
            "termination",
        }:
            category, detail, owner = (
                "dependence_bounds_effects",
                "observable_effect_mismatch",
                "model",
            )
            reason = "The counterexample identifies a mismatched observable scalar/pointer."
        else:
            category, detail, owner = "numerical_behavior", "value_mismatch", "model"
            expected = str(observation.get("first_expected", "")).lower()
            actual = str(observation.get("first_actual", "")).lower()
            if {expected, actual} <= {"0", "-0", "+0", "0.0", "-0.0", "+0.0"} and (
                expected.startswith("-") != actual.startswith("-")
            ):
                detail = "signed_zero"
            elif ("nan" in expected) != ("nan" in actual):
                detail = "nan_classification"
            elif "inf" in expected or "inf" in actual:
                detail = "infinity_behavior"
            reason = "The full-function checker found an observable value mismatch."
            uncertainty.append(
                "The output mismatch alone does not establish whether "
                "arithmetic, predicate, dependence, aliasing or bounds caused it."
            )
    elif status in {
        "invalid_tool_request",
        "invalid_action",
        "generated_transport_failure",
    }:
        category, detail, owner = (
            "invalid_tool_request",
            "invalid_action_format",
            "model_request",
        )
        if status == "generated_transport_failure":
            detail = "candidate_transport_format"
        if status == "invalid_tool_request":
            detail = "invalid_tool_schema_or_expression"
            text = _message(model_action)
            if "_mm" in text and ("only x, y" in lower or "scalar" in lower):
                detail, owner = "simd_outside_scalar_tool_scope", "interaction"
                secondary.append("tool_task_scope_gap")
                uncertainty.append(
                    "The request exceeds the documented scalar API; "
                    "the task also needs SIMD semantics not supported by that API."
                )
        reason = (
            message.strip() or "The saved action failed the request/transport validator."
        )
    elif status == "not_found" and action == "lookup":
        category, detail, owner = "instruction_error", "unknown_instruction", "model"
        reason = (
            "The requested instruction was absent from both installed compiler headers."
        )
    elif status in {
        "infrastructure_error",
        "execution_error",
        "experiment_failed",
        "needs_attention",
        "uncertain",
        "reserved",
    }:
        category, detail, owner = (
            "harness_failure",
            "execution_or_dispatch_failure",
            "harness",
        )
        reason = (
            message.strip() or "The infrastructure did not return a completed valid result."
        )
        uncertainty.append(
            "This is not evidence that the candidate is semantically wrong; "
            "a timeout or interrupted dispatch may need manual diagnosis."
        )
    elif result.get("public_passed") and result.get("closed_passed"):
        if status == "pending_manual_review" or not result.get("semantic_certificate"):
            category, detail, owner = (
                "manual_review",
                "certificate_not_established",
                "review",
            )
            reason = (
                "Finite full-function tests passed; final semantic review is incomplete."
            )
        elif result.get("speed", {}).get("status") != "confirmed":
            category, detail, owner = (
                "correct_without_acceleration",
                "no_confirmed_speedup",
                "none",
            )
            reason = "Full correctness passed; stable acceleration was not confirmed."
        else:
            category, detail, owner = "manual_review", "other_acceptance_gate", "review"
            reason = (
                "Correctness and speed passed; another final acceptance condition remains."
            )
    elif status == "unchanged_source":
        category, detail, owner = "correct_without_acceleration", "unchanged_source", "none"
        reason = (
            "The candidate equals the original source; no new acceleration was submitted."
        )
    elif status in {"found", "counterexample", "no_counterexample", "model_finished"}:
        category, owner = "successful_action", "none"
        detail = {
            "counterexample": "hypothesis_disproved",
            "no_counterexample": "finite_experiment_only",
        }.get(status, status)
        reason = "The action completed. An experimental counterexample is useful feedback, "
        reason += "not a failure of the tool or a complete-function correctness verdict."
    return {
        "category": category,
        "detail": detail,
        "owner": owner,
        "reason": reason,
        "secondary": secondary,
        "uncertainty": uncertainty,
        "observation": observation,
    }


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _call_rows(folder):
    path = folder / "calls.sqlite3"
    if not path.is_file():
        return []
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute("SELECT * FROM calls ORDER BY stage")]


def _model_action(row):
    if not row or not row.get("response"):
        return None
    reply = json.loads(row["response"])
    try:
        content = reply["choices"][0]["message"]["content"]
        return json.loads(content)
    except (KeyError, IndexError, TypeError, ValueError):
        return {"unparsed_content": reply.get("choices", [{}])[0].get("message", {})}


def analyze(root):
    root = Path(root).resolve()
    protocol = _read(root / "campaign.json")
    records, arms = [], []
    counts, owners = Counter(), Counter()
    totals = {
        "model_calls": 0,
        "tokens": 0,
        "unknown_usage_calls": 0,
        "seconds": 0.0,
        "finished_arms": 0,
        "prepared_arms": 0,
        "candidate_checks": 0,
        "lookup_requests": 0,
        "hypothesis_requests": 0,
        "accepted": 0,
        "full_correctness": 0,
        "useful_simd": 0,
        "confirmed_speed": 0,
    }
    for task in protocol["tasks"]:
        folder = root / task["case"] / task["mode"]
        state = _read(folder / "state.json")
        rows = _call_rows(folder)
        calls = {r["stage"]: r for r in rows}
        results_path = folder / "results.json"
        results = _read(results_path) if results_path.exists() else []
        totals["model_calls"] += len(rows)
        totals["seconds"] += state.get("seconds", 0.0)
        totals["finished_arms"] += state["status"] == "finished"
        totals["prepared_arms"] += state["status"] == "prepared"
        for row in rows:
            response = json.loads(row["response"]) if row.get("response") else {}
            usage = response.get("usage", {}).get("total_tokens")
            if type(usage) is int and usage >= 0:
                totals["tokens"] += usage
            else:
                totals["unknown_usage_calls"] += 1
        arms.append(
            {
                "case": task["case"],
                "mode": task["mode"],
                "state": state,
                "known_control": task["case"] in CONTROLS,
                "calls": len(rows),
                "completed_actions": len(results),
            }
        )
        for result in results:
            stage = f"turn-{result['turn']:03d}"
            action = _model_action(calls.get(stage))
            code = action.get("code", "") if isinstance(action, dict) else ""
            entry = classify_failure(
                result["action"], result["result"], code=code, model_action=action
            )
            refs = [str(results_path), str(folder / "calls.sqlite3") + "#stage=" + stage]
            for name in (
                "candidate.cpp",
                "native-result.json",
                "structural-audit.json",
                "native/public.json",
                "native/closed.json",
                "native/summary.json",
            ):
                candidate = folder / stage / name
                if candidate.is_file():
                    refs.append(str(candidate))
            entry.update(
                case=task["case"],
                mode=task["mode"],
                turn=result["turn"],
                action=result["action"],
                model_action=action,
                known_control=task["case"] in CONTROLS,
                evidence=refs,
                raw_status=result["result"].get("status"),
            )
            records.append(entry)
            if entry["category"] not in NON_FAILURES:
                counts[entry["category"]] += 1
                owners[entry["owner"]] += 1
            if result["action"] == "candidate":
                totals["candidate_checks"] += 1
            if result["action"] in {"lookup", "hypothesis"}:
                totals[result["action"] + "_requests"] += 1
        candidates = [r["result"] for r in results if r["action"] == "candidate"]
        totals["accepted"] += any(r.get("accepted") for r in candidates)
        totals["full_correctness"] += any(
            r.get("public_passed") and r.get("closed_passed") for r in candidates
        )
        totals["useful_simd"] += any(r.get("substantive_simd") for r in candidates)
        totals["confirmed_speed"] += any(
            r.get("speed", {}).get("status") == "confirmed" for r in candidates
        )
        for row in rows:
            if row["status"] in {"reserved", "uncertain", "failure"}:
                entry = classify_failure(
                    "dispatch", {"status": row["status"], "error": row.get("error")}
                )
                entry.update(
                    case=task["case"],
                    mode=task["mode"],
                    stage=row["stage"],
                    action="dispatch",
                    evidence=[str(folder / "calls.sqlite3")],
                    known_control=task["case"] in CONTROLS,
                )
                records.append(entry)
                counts[entry["category"]] += 1
                owners[entry["owner"]] += 1
    return {
        "version": 1,
        "experiment": str(root),
        "state": _read(root / "state.json"),
        "protocol_sha256": hashlib.sha256(
            (root / "campaign.json").read_bytes()
        ).hexdigest(),
        "protocol_declared_identity": protocol.get("sha256"),
        "cohort": protocol["cohort"],
        "controls": sorted(CONTROLS),
        "totals": totals,
        "failure_counts": dict(counts),
        "owner_counts": dict(owners),
        "arms": arms,
        "records": records,
        "limitations": [
            "This incomplete exploratory experiment is not a completed 30-case comparison.",
            "Failure counts use actions; final correctness/SIMD/speed use case-mode arms.",
            "An output counterexample alone does not prove a causal dependence error.",
            "A policy restriction differs from a broken harness or numeric failure.",
            "Only saved evidence is used. No candidate, experiment or model call is rerun.",
        ],
    }


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_archive(manifest_path):
    manifest = _read(manifest_path)
    root = Path(manifest["experiment"]).resolve()
    for name, expected in manifest["files"].items():
        path = (root / name).resolve()
        if not path.is_relative_to(root) or not path.is_file() or _sha(path) != expected:
            raise ValueError("Archived experiment artifact missing or changed: " + name)
    return manifest


def archive(root, output):
    root, output = Path(root).resolve(), Path(output).resolve()
    if output.is_relative_to(root):
        raise ValueError("Analysis output must be separate from the frozen experiment")
    if _read(root / "state.json")["status"] not in {"stopped", "finished"}:
        raise ValueError("Archive requires a stopped or finished experiment")
    manifest_path = output / "archive-manifest.json"
    if manifest_path.exists():
        verify_archive(manifest_path)
        return _read(output / "analysis.json")
    report = analyze(root)
    files = {
        p.relative_to(root).as_posix(): _sha(p)
        for p in sorted(root.rglob("*"))
        if p.is_file() and not p.name.endswith(".lock")
    }
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "analysis.json", report)
    write_json(
        manifest_path,
        {
            "version": 1,
            "experiment": str(root),
            "files": files,
            "protocol_sha256": report["protocol_sha256"],
            "scope": "Immutable source experiment, not a protocol revision",
        },
    )
    verify_archive(manifest_path)
    lines = [
        "# Closed exploratory experiment: failure audit",
        "",
        f"Experiment: `{root}`",
        "",
        "The protocol and raw evidence were retained unchanged; this audit is separate.",
        "",
        "## Recorded totals",
        "",
        "```json",
        json.dumps(report["totals"], indent=2),
        "```",
        "",
        "## Failure counts (actions)",
        "",
        "```json",
        json.dumps(report["failure_counts"], indent=2),
        "```",
        "",
        "## Each observed failure",
        "",
        "| Case | Mode | Turn | Category / detail | Attribution | Evidence |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in report["records"]:
        if row["category"] in NON_FAILURES:
            continue
        evidence = "; ".join(Path(p.split("#")[0]).name for p in row["evidence"])
        lines.append(
            f"| {row['case']} | {row['mode']} | {row.get('turn', row.get('stage'))} "
            f"| {row['category']} / {row['detail']} | {row['owner']} | {evidence} |"
        )
    lines += ["", "## Interpretation limits", ""]
    lines += ["- " + item for item in report["limitations"]]
    lines += [
        "",
        "Detailed reasons, saved model actions, uncertainties and complete evidence "
        "paths are in analysis.json. archive-manifest.json verifies all retained files.",
        "",
    ]
    (output / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(archive(args.input, args.output)["totals"]), flush=True)
