"""End-to-end integer-scalar fission certificates and native SIMD evidence.

The input corpus and its native drivers are already frozen. This runner never
changes selection, labels, sources or transformation groups. Correctness,
emitted SIMD and speedup are deliberately separate evidence classes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from collections import Counter
from pathlib import Path

from Backend.verification.certificate_verifier import verify_certificate
from Backend.verification.expression_provenance import build_clang_provenance
from Backend.verification.fission_certificate import certify_fission
from eval.expression_study.hpc_native_validation import CONFIGS, _execute, _version

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL = "isac-integer-scalar-reduction-native-v1"
IMPLEMENTATION = (
    "Backend/verification/source_fission.py",
    "Backend/verification/integer_reduction.py",
    "Backend/verification/integer_reduction_replay.py",
    "Backend/verification/certificate_verifier.py",
    "Backend/verification/fission_certificate.py",
    "Backend/verification/effect_ir.py",
    "Backend/verification/loop_split.py",
    "Backend/verification/expression_provenance.py",
    "eval/expression_study/integer_reduction_study.py",
)


def _digest(value: str | bytes) -> str:
    if isinstance(value, str):
        value = value.encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _native(case: dict, output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    driver = case.get("provenance", {}).get("native_driver")
    if not driver:
        return {
            "executions": [],
            "mismatches": 0,
            "infrastructure_errors": 1,
            "errors": [{"stage": "native_driver", "error": "native_driver is absent"}],
            "speedup_measured": False,
        }
    executions = []
    for config, compiler, flags in CONFIGS:
        try:
            revisions = {
                revision: _execute(
                    case[revision], driver, compiler, flags, output, revision
                )
                for revision in ("original", "candidate")
            }
        except Exception as error:  # Preserve the remaining corpus on adapter failure.
            executions.append(
                {
                    "config": config,
                    "status": "infrastructure_error",
                    "errors": [{"stage": "native_execution", "error": repr(error)}],
                }
            )
            continue
        errors = [item for item in revisions.values() if "error" in item]
        if errors:
            executions.append(
                {"config": config, "status": "infrastructure_error", "errors": errors}
            )
            continue
        original = revisions["original"]["records"]
        candidate = revisions["candidate"]["records"]
        failed = sorted(
            name for name, value in original.items() if candidate.get(name) != value
        )
        failed.extend(f"missing_{name}" for name in sorted(set(original) ^ set(candidate)))
        executions.append(
            {
                "config": config,
                "compiler": compiler,
                "flags": list(flags),
                "status": "mismatch" if failed else "verified",
                "executed_cases": len(original),
                "mismatches": len(failed),
                "failed_case_ids": failed,
                "original_records": original,
                "candidate_records": candidate,
            }
        )
    return {
        "executions": executions,
        "mismatches": sum(item.get("mismatches", 0) for item in executions),
        "infrastructure_errors": sum(
            item["status"] == "infrastructure_error" for item in executions
        ),
        "speedup_measured": False,
    }


def _unknown_certificate(errors: list[dict]) -> dict:
    return {
        "status": "unknown",
        "reason": "analysis_infrastructure_error",
        "errors": errors,
        "source_schedule": {
            "recognized": False,
            "status": "unknown",
            "reason": "analysis_infrastructure_error",
        },
        "simd_evidence": {"status": "unknown", "transitions": {}},
    }


def _run_case(case: dict, output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    provenance = {}
    errors = []
    for revision in ("original", "candidate"):
        try:
            provenance[revision] = build_clang_provenance(
                case[revision], "kernel", artifacts=output / revision
            )
        except Exception as error:  # A malformed adapter must not hide other cases.
            errors.append({"stage": f"provenance_{revision}", "error": repr(error)})
    if errors:
        certificate = _unknown_certificate(errors)
        independent = {
            "valid": False,
            "replayed": False,
            "status": "unknown",
            "reason": "not_run_after_analysis_infrastructure_error",
        }
    else:
        try:
            certificate = certify_fission(
                case["original"],
                case["candidate"],
                before_provenance=provenance["original"],
                after_provenance=provenance["candidate"],
                function="kernel",
            )
            independent = verify_certificate(
                certificate, case["original"], case["candidate"]
            )
        except Exception as error:
            errors.append({"stage": "certificate_or_replay", "error": repr(error)})
            certificate = _unknown_certificate(errors)
            independent = {
                "valid": False,
                "replayed": False,
                "status": "unknown",
                "reason": "not_completed_after_analysis_infrastructure_error",
            }
    transitions = certificate["simd_evidence"].get("transitions", {})
    traced = {
        expression_id: item
        for expression_id, item in transitions.items()
        if item.get("transition") in {"gained", "lost", "retained", "not_vectorized"}
        and item.get("before", {}).get("status") == "resolved"
        and item.get("after", {}).get("status") == "resolved"
    }
    replayed_verified = (
        certificate["status"] == "verified"
        and independent["valid"]
        and independent["replayed"]
        and independent["status"] == "verified"
    )
    native = _native(case, output / "native")
    driver = case.get("provenance", {}).get("native_driver")
    if driver:
        (output / "native_driver.cpp").write_text(driver, encoding="utf-8", newline="\n")
    return {
        "case_id": case["case_id"],
        "project": case.get("project"),
        "upstream_provenance": case.get("provenance"),
        "role": case.get("role", "development_example_rule_selected_after_inventory"),
        "ground_truth": case.get("ground_truth"),
        "source_sha256": {
            revision: _digest(case[revision]) for revision in ("original", "candidate")
        },
        "provenance": provenance,
        "analysis_errors": errors,
        "certificate": certificate,
        "independent_verification": independent,
        "native": native,
        "summary": {
            "certificate_status": certificate["status"],
            "independently_replayed_verified": replayed_verified,
            "expression_status": certificate.get("expression_status"),
            "traced_expression_ids": sorted(traced),
            "traced_transitions": {
                expression_id: item["transition"] for expression_id, item in traced.items()
            },
            "correctness_and_traced_simd_same_pair": replayed_verified and bool(traced),
            "simd_gained_same_pair": replayed_verified
            and any(item["transition"] == "gained" for item in traced.values()),
            "analysis_infrastructure_errors": len(errors),
            "native_mismatches": native["mismatches"],
            "native_infrastructure_errors": native["infrastructure_errors"],
            "speedup_measured": False,
        },
    }


def _markdown(report: dict) -> str:
    lines = [
        "# Integer scalar fission: correctness and native ExpressionID/SIMD",
        "",
        f"Protocol: `{report['protocol']}`",
        "",
        "| Case | Producer | Replay | ExpressionID | SIMD | Native mismatches |",
        "|---|---|---|---|---|---:|",
    ]
    for case in report["cases"]:
        summary = case["summary"]
        replay = case["independent_verification"]
        lines.append(
            f"| `{case['case_id']}` | {summary['certificate_status']} | "
            f"{replay['status']} (replayed={replay['replayed']}) | "
            f"{summary['expression_status']} | "
            f"{json.dumps(summary['traced_transitions'], sort_keys=True)} | "
            f"{summary['native_mismatches']} |"
        )
    lines.extend(
        [
            "",
            f"Independently replayed verified + traced SIMD on the same pair: "
            f"**{report['summary']['correctness_and_traced_simd_pairs']}/{len(report['cases'])}**.",
            "",
            "Correctness, emitted SIMD and speedup are separate. No speedup was measured.",
            "Development and transfer roles are recorded per case; "
            "roles never alter verdicts.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--corpus",
        type=Path,
        default=ROOT / "eval/expression_study/results_rev4_holdout/corpus.json",
    )
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    corpus_path = arguments.corpus.resolve()
    output = arguments.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
    cases = [_run_case(case, output / case["case_id"]) for case in corpus["cases"]]
    implementation_hashes = {
        path: _digest((ROOT / path).read_bytes()) for path in IMPLEMENTATION
    }
    report = {
        "protocol": PROTOCOL,
        "corpus_path": str(corpus_path),
        "corpus_sha256": _digest(corpus_path.read_bytes()),
        "implementation_sha256": _digest(_canonical(implementation_hashes)),
        "implementation_files": implementation_hashes,
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "clang": _version("clang++"),
            "gcc": _version("g++"),
            "objdump": _version("objdump"),
            "network": "none",
        },
        "cases": cases,
        "summary": {
            "selected_cases": len(cases),
            "target_pairs": corpus.get("target_pairs"),
            "selection_shortfall": max(
                0, int(corpus.get("target_pairs", len(cases))) - len(cases)
            ),
            "certificate_outcomes": dict(
                Counter(case["certificate"]["status"] for case in cases)
            ),
            "independent_outcomes": dict(
                Counter(case["independent_verification"]["status"] for case in cases)
            ),
            "independently_replayed": sum(
                case["independent_verification"]["replayed"] for case in cases
            ),
            "independently_replayed_verified": sum(
                case["summary"]["independently_replayed_verified"] for case in cases
            ),
            "traced_simd_pairs": sum(
                bool(case["summary"]["traced_expression_ids"]) for case in cases
            ),
            "correctness_and_traced_simd_pairs": sum(
                case["summary"]["correctness_and_traced_simd_same_pair"] for case in cases
            ),
            "simd_gained_pairs": sum(
                case["summary"]["simd_gained_same_pair"] for case in cases
            ),
            "traced_transition_counts": dict(
                Counter(
                    transition
                    for case in cases
                    for transition in case["summary"]["traced_transitions"].values()
                )
            ),
            "analysis_infrastructure_errors": sum(
                case["summary"]["analysis_infrastructure_errors"] for case in cases
            ),
            "native_mismatches": sum(
                case["summary"]["native_mismatches"] for case in cases
            ),
            "native_infrastructure_errors": sum(
                case["summary"]["native_infrastructure_errors"] for case in cases
            ),
            "speedup_measured": False,
        },
        "limitations": [
            "This runner evaluates an already selected corpus; "
            "freshness is defined by its corpus protocol.",
            "Native differential inputs are bounded by the frozen adapter contract.",
            "Emitted SIMD is tied to concrete ExpressionIDs and hashed ELF objects.",
            "No runtime-path or speedup claim is made.",
        ],
    }
    report["report_sha256"] = _digest(_canonical(report))
    (output / "study.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (output / "study.md").write_text(_markdown(report), encoding="utf-8", newline="\n")
    print(json.dumps(report["summary"], indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
