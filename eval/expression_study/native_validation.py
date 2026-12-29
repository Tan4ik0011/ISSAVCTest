"""Run native fission certificates, exact-FP differential tests and SIMD controls.

The module is intended for the existing networkless verification container.
Correctness, emitted instructions and timing are separate evidence classes;
this report deliberately discards all timing and speedup fields.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
from collections import Counter
from pathlib import Path

from Backend.benchmarker import BenchmarkEngine, CompilerConfig
from Backend.verification.experiment_matrix import (
    load_corpus,
    run_matrix,
    write_matrix,
)
from Backend.verification.simd_mutation_testing import evaluate_simd_loss_mutations

PROTOCOL = "fission-expression-native-validation-v1"
OPTIMIZED_FLAGS = ("-O3", "-mavx2", "-std=c++17", "-ffp-contract=off")
SANITIZER_COMMON = ("-O1", "-g", "-mavx2", "-std=c++17", "-ffp-contract=off")
SIMD_MUTATION_SOURCE = """void kernel(
    float *__restrict a, float *__restrict b, float *__restrict c
) {
  const int n = 32;
  for (int i = 0; i < n; ++i) {
    a[i] += b[i] * c[i];
  }
  for (int j = 0; j < n; ++j) {
    b[j] += c[j] * c[j];
  }
}
"""


def _digest(value) -> str:
    if not isinstance(value, str):
        value = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(value.encode()).hexdigest()


def configure_exact_fp_engine() -> BenchmarkEngine:
    """Configure the existing isolated harness without FMA or timing claims."""
    engine = BenchmarkEngine(
        sandbox_uid=10002,
        sandbox_gid=10002,
        performance_samples=9,
        adaptive_max_samples=9,
        warmup_samples=1,
        benchmark_iterations=2,
    )
    engine.configs = (
        CompilerConfig("GCC -O3 exact-FP", "g++", OPTIMIZED_FLAGS),
        CompilerConfig("Clang -O3 exact-FP", "clang++", OPTIMIZED_FLAGS),
    )
    engine.sanitizer_flags = (
        (
            "ASan",
            (
                *SANITIZER_COMMON,
                "-fsanitize=address",
                "-fno-omit-frame-pointer",
                "-fno-pie",
                "-no-pie",
            ),
        ),
        (
            "UBSan",
            (
                *SANITIZER_COMMON,
                "-fsanitize=undefined",
                "-fno-sanitize-recover=all",
            ),
        ),
    )
    return engine


def _execution_summary(result: dict) -> list[dict]:
    summaries = []
    for item in result.get("sanitizers", []) + result.get("results", []):
        cases = item.get("cases", [])
        summaries.append(
            {
                "config": item.get("config"),
                "valid": item.get("valid"),
                "executed_cases": len(cases),
                "mismatches": item.get("mismatches"),
                "failed_case_ids": [
                    case.get("case_id") for case in cases if not case.get("valid")
                ],
                "first_counterexample": next(
                    (
                        case.get("counterexample")
                        for case in cases
                        if case.get("counterexample")
                    ),
                    None,
                ),
            }
        )
    return summaries


def run_differential_case(case: dict, engine: BenchmarkEngine) -> dict:
    """Compare outputs on the harness boundary, alias and special-value inputs."""
    try:
        result = engine.run(
            case["original"],
            case["candidate"],
            benchmark_size=1024,
            measure_performance=False,
        )
    except Exception as exc:
        record = {
            "case_id": case["case_id"],
            "family": case["family"],
            "status": "infrastructure_error",
            "error": str(exc),
            "executions": [],
            "boundary_case_count": 0,
        }
        if "ground_truth" in case:
            record["ground_truth"] = case["ground_truth"]
        return record
    success = result.get("success") is True
    validated = success and result.get("validation_passed") is True
    executions = _execution_summary(result)
    boundary_case_count = len(result.get("boundary_cases", [])) or max(
        (item["executed_cases"] for item in executions),
        default=0,
    )
    record = {
        "case_id": case["case_id"],
        "family": case["family"],
        "status": "verified"
        if validated
        else "mismatch"
        if success
        else ("infrastructure_error"),
        "failure_stage": result.get("failure_stage"),
        "error": result.get("error"),
        "boundary_case_count": boundary_case_count,
        "executions": executions,
    }
    if "ground_truth" in case:
        record["ground_truth"] = case["ground_truth"]
    return record


def _independent_metrics(
    records: list[dict],
    *,
    status_key: str,
    rejection_status: str,
) -> dict | None:
    if not records or any("ground_truth" not in record for record in records):
        return None
    labels = [record["ground_truth"]["label"] for record in records]
    decisions = [record[status_key] for record in records]
    verified_equivalent = sum(
        label == "equivalent" and decision == "verified"
        for label, decision in zip(labels, decisions, strict=True)
    )
    rejected_non_equivalent = sum(
        label == "non_equivalent" and decision == rejection_status
        for label, decision in zip(labels, decisions, strict=True)
    )
    decisive = sum(decision in {"verified", rejection_status} for decision in decisions)
    total = len(records)
    return {
        "cases": total,
        "labels": dict(Counter(labels)),
        "outcomes": dict(Counter(decisions)),
        "false_verified": sum(
            label == "non_equivalent" and decision == "verified"
            for label, decision in zip(labels, decisions, strict=True)
        ),
        "false_rejected": sum(
            label == "equivalent" and decision == rejection_status
            for label, decision in zip(labels, decisions, strict=True)
        ),
        "missed_verified": sum(
            label == "equivalent" and decision != "verified"
            for label, decision in zip(labels, decisions, strict=True)
        ),
        "verified_rate": verified_equivalent / total,
        "decisive_coverage": decisive / total,
        "decisive_accuracy": (
            (verified_equivalent + rejected_non_equivalent) / decisive if decisive else 0.0
        ),
        "end_to_end_accuracy": (verified_equivalent + rejected_non_equivalent) / total,
    }


def _version(command: str) -> str:
    completed = subprocess.run(
        [command, "--version"],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    output = completed.stdout or completed.stderr
    return output.splitlines()[0] if output else "unknown"


def run_native_validation(
    corpus_path: str | Path,
    *,
    engine_factory=configure_exact_fp_engine,
    matrix_runner=run_matrix,
    mutation_runner=evaluate_simd_loss_mutations,
) -> tuple[dict, dict]:
    corpus_path = Path(corpus_path)
    corpus = load_corpus(corpus_path)
    if corpus["version"] == "expression-fission-corpus-v3":
        from eval.expression_study.hpc_native_validation import (
            run_hpc_native_validation,
        )

        return run_hpc_native_validation(
            corpus_path,
            matrix_runner=matrix_runner,
            mutation_runner=mutation_runner,
        )
    matrix = matrix_runner(corpus_path, native=True)
    engine = engine_factory()
    differential = [run_differential_case(case, engine) for case in corpus["cases"]]
    mutation = mutation_runner(SIMD_MUTATION_SOURCE, "kernel", timeout=60)
    certificates = {record["case_id"]: record for record in matrix["records"]}
    for record in differential:
        certificate = certificates[record["case_id"]]["certificate"]
        record["certificate_status"] = certificate["status"]
        record["simd_evidence_status"] = certificate["simd_evidence"]["status"]

    statuses = Counter(record["status"] for record in differential)
    transitions = Counter(
        item["transition"]
        for record in matrix["records"]
        for item in record["certificate"]["simd_evidence"]
        .get(
            "transitions",
            {},
        )
        .values()
    )
    script = Path(__file__).read_bytes()
    report = {
        "protocol": PROTOCOL,
        "corpus_version": corpus["version"],
        "corpus_sha256": matrix["corpus_sha256"],
        "matrix_report_sha256": matrix["report_sha256"],
        "native_validation_sha256": hashlib.sha256(script).hexdigest(),
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "clang": _version("clang++"),
            "objdump": _version("objdump"),
            "isolated_container_required": True,
            "network": "none",
        },
        "numerical_contract": {
            "policy": "exact existing BenchmarkEngine comparison",
            "optimized_flags": list(OPTIMIZED_FLAGS),
            "sanitizer_common_flags": list(SANITIZER_COMMON),
            "scope": (
                "Boundary sizes, misalignment, special values and supported alias "
                "profiles; bounded differential evidence, not a formal proof"
            ),
        },
        "differential": differential,
        "simd_mutation": mutation,
        "summary": {
            "cases": len(differential),
            "differential_statuses": dict(statuses),
            "certificate_verified_differential_mismatch": sum(
                record["certificate_status"] == "verified"
                and record["status"] == "mismatch"
                for record in differential
            ),
            "matrix_simd_transitions": dict(transitions),
            "resolved_fixed_simd_expressions": sum(
                item.get("status") == "resolved" and item.get("vectorized") is True
                for item in mutation["baseline"].get("attributions", [])
            ),
            "confirmed_simd_loss_mutations": mutation["summary"]["confirmed"],
        },
        "limitations": [
            "Eight synthetic source pairs are smoke evidence, not a statistical corpus.",
            "Differential testing covers bounded inputs and is not a formal proof.",
            "Mixed vector-body/scalar-epilogue provenance remains unknown by design.",
            "Timing and speedup fields are discarded; no performance claim is made.",
        ],
    }
    if any("ground_truth" in record for record in differential):
        blinded = [record for record in differential if record["ground_truth"]["blinded"]]
        report["ground_truth_evaluation"] = {}
        for scope, records in (("all", differential), ("blinded", blinded)):
            report["ground_truth_evaluation"][scope] = {
                "certificate": _independent_metrics(
                    records,
                    status_key="certificate_status",
                    rejection_status="rejected",
                ),
                "differential": _independent_metrics(
                    records,
                    status_key="status",
                    rejection_status="mismatch",
                ),
            }
        report["limitations"] = [
            "Source labels are a single-agent semantics review, not human annotation.",
            "Sixteen blinded TSVC-derived cases are reported separately from eight "
            "retrospectively labeled synthetic cases.",
            "Differential testing covers bounded inputs and is not a formal proof.",
            "Mixed vector-body/scalar-epilogue provenance remains unknown by design.",
            "Timing and speedup fields are discarded; no performance claim is made.",
        ]
    report["report_sha256"] = _digest(report)
    return report, matrix


def render_markdown(report: dict) -> str:
    lines = [
        "# Native fission/FP validation",
        "",
        f"Protocol: `{report['protocol']}`",
        f"Matrix SHA-256: `{report['matrix_report_sha256']}`",
        f"Report SHA-256: `{report['report_sha256']}`",
        f"Compiler: `{report['environment']['clang']}`",
        f"Objdump: `{report['environment']['objdump']}`",
        "",
        f"Correctness uses {report['numerical_contract']['policy']} with "
        "`-ffp-contract=off`. SIMD evidence is compile-only. Timing and speedup "
        "are excluded.",
        "",
        "## Differential correctness",
        "",
        "| Case | Certificate | Differential | Boundary arguments |",
        "|---|---|---|---:|",
    ]
    for record in report["differential"]:
        lines.append(
            f"| `{record['case_id']}` | {record['certificate_status']} "
            f"| {record['status']} | {record['boundary_case_count']} |"
        )
    summary = report["summary"]
    lines.extend(
        [
            "",
            f"Certificate-verified cases with a differential mismatch: "
            f"**{summary['certificate_verified_differential_mismatch']}**.",
        ]
    )
    if "ground_truth_evaluation" in report:
        lines.extend(
            [
                "",
                "## Independent source-semantics evaluation",
                "",
                "Labels are single-agent source review, not human annotation. "
                "Certificate and bounded differential outcomes are scored separately.",
                "",
                "| Scope | Method | Cases | False verified | False rejected | "
                "Missed verified | Decisive coverage | Decisive accuracy | "
                "End-to-end accuracy |",
                "|---|---|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for scope, methods in report["ground_truth_evaluation"].items():
            for method, metrics in methods.items():
                if metrics is None:
                    continue
                lines.append(
                    f"| {scope} | {method} | {metrics['cases']} "
                    f"| {metrics['false_verified']} | {metrics['false_rejected']} "
                    f"| {metrics['missed_verified']} "
                    f"| {metrics['decisive_coverage']:.3f} "
                    f"| {metrics['decisive_accuracy']:.3f} "
                    f"| {metrics['end_to_end_accuracy']:.3f} |"
                )
    lines.extend(
        [
            "",
            "## SIMD evidence",
            "",
            f"Resolved vectorized fixed-bound expressions: "
            f"**{summary['resolved_fixed_simd_expressions']}**.",
            f"Confirmed SIMD-loss mutations: "
            f"**{summary['confirmed_simd_loss_mutations']}**.",
            "",
            "| Evidence | Transition | Count |",
            "|---|---|---:|",
        ]
    )
    for transition, count in sorted(summary["matrix_simd_transitions"].items()):
        lines.append(f"| paired corpus provenance | {transition} | {count} |")
    mutation_summary = report["simd_mutation"]["summary"]
    for key in ("generated", "confirmed", "partial", "not_confirmed", "unknown"):
        lines.append(f"| fixed-bound mutation | {key} | {mutation_summary[key]} |")
    lines.extend(["", "## Limitations", ""])
    lines.extend(f"- {item}" for item in report["limitations"])
    lines.append("")
    return "\n".join(lines)


def write_outputs(report: dict, matrix: dict, output_dir: str | Path) -> tuple[Path, Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    write_matrix(matrix, output_dir)
    json_path = output_dir / "native.json"
    markdown_path = output_dir / "native.md"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, markdown_path


def main() -> None:
    if not Path("/.dockerenv").is_file():
        raise RuntimeError("Run native validation inside the isolated Docker container")
    root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--corpus",
        type=Path,
        default=root / "eval/expression_study/corpus.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=root / "eval/expression_study/results",
    )
    arguments = parser.parse_args()
    report, matrix = run_native_validation(arguments.corpus)
    paths = write_outputs(report, matrix, arguments.output)
    print(json.dumps({"json": str(paths[0]), "markdown": str(paths[1])}))


if __name__ == "__main__":
    main()
