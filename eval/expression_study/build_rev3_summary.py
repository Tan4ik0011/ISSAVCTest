# ruff: noqa: E501 -- generated Markdown tables and evidence descriptions
"""Build the sole numeric source for rev3 tables, figures and thesis prose."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STUDY = ROOT / "eval/expression_study"
OUTPUT = STUDY / "results_rev3_summary"
PROTOCOL_COMMIT = "6c3d73f76ea89e69a63f2c1a39e6343ce4a06abd"
BASELINE_COMMIT = "6998a9070fa4b59ea84dc076ee5d8be596c3c9d5"

PATHS = {
    "adversarial": "results_adversarial_rev3/matrix.json",
    "adversarial_native": "results_adversarial_rev3/native.json",
    "real": "results_real_rev3/matrix.json",
    "real_native": "results_real_rev3/native.json",
    "hpc": "results_hpc_rev3/matrix.json",
    "hpc_native": "results_hpc_rev3/native.json",
    "external_holdout": "results_external_holdout_rev3/study.json",
    "s319": "results_upstream_simd_rev3/study.json",
}


def load(relative: str) -> dict:
    return json.loads((STUDY / relative).read_text(encoding="utf-8"))


def matrix_metrics(report: dict) -> dict:
    metrics = report["ground_truth_evaluation"]["all"]
    return {
        "cases": metrics["cases"],
        "labels": metrics["labels"],
        "outcomes": metrics["certificate_outcomes"],
        "decisive": sum(
            metrics["certificate_outcomes"].get(status, 0)
            for status in ("verified", "rejected")
        ),
        "decisive_coverage": metrics["decisive_coverage"],
        "decisive_accuracy": metrics["decisive_accuracy"],
        "end_to_end_accuracy": metrics["end_to_end_accuracy"],
        "false_verified": metrics["false_verified"],
        "false_rejected": metrics["false_rejected"],
        "missed_verified": metrics["missed_verified"],
    }


def split_metrics(report: dict) -> dict:
    result = {}
    for split in ("development", "holdout"):
        records = [record for record in report["records"] if record["split"] == split]
        outcomes = {
            status: sum(record["certificate"]["status"] == status for record in records)
            for status in ("verified", "rejected", "unknown")
        }
        decisive = outcomes["verified"] + outcomes["rejected"]
        correct = sum(
            (
                record["certificate"]["status"] == "verified"
                and record["ground_truth"]["label"] == "equivalent"
            )
            or (
                record["certificate"]["status"] == "rejected"
                and record["ground_truth"]["label"] == "non_equivalent"
            )
            for record in records
        )
        result[split] = {
            "cases": len(records),
            "outcomes": outcomes,
            "false_verified": sum(
                record["certificate"]["status"] == "verified"
                and record["ground_truth"]["label"] == "non_equivalent"
                for record in records
            ),
            "decisive_accuracy": correct / decisive if decisive else None,
            "end_to_end_accuracy": correct / len(records) if records else None,
        }
    return result


def verdict_changes(name: str, current: dict) -> list[dict]:
    previous = load(f"results_{name}/matrix.json")
    old = {record["case_id"]: record for record in previous["records"]}
    changes = []
    for record in current["records"]:
        before = old.get(record["case_id"], {}).get("certificate", {}).get("status")
        after = record["certificate"]["status"]
        if before == after:
            continue
        changes.append(
            {
                "case_id": record["case_id"],
                "family": record["family"],
                "ground_truth": record["ground_truth"]["label"],
                "previous": before,
                "current": after,
                "reason": record["certificate"]
                .get("source_schedule", {})
                .get("reason", record["certificate"].get("reason", "not_recognized")),
                "lost_decisive": before in {"verified", "rejected"} and after == "unknown",
            }
        )
    return changes


def markdown(report: dict) -> str:
    lines = [
        "# ISAC rev3: единый числовой отчёт",
        "",
        f"Protocol commit: `{report['protocol_commit']}`; baseline: `{report['baseline_commit']}`.",
        "Все рисунки, таблицы и числовые утверждения DOCX rev3 должны читать `summary.json`.",
        "",
        "## Correctness",
        "",
        "| Corpus | Cases | Verified | Rejected | Unknown | Decisive | Replayed decisive | Coverage | Accuracy | False V/R |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|---:|",
    ]
    for key in ("adversarial", "real", "hpc"):
        item = report["corpora"][key]
        metrics = item["correctness"]
        accuracy = metrics["decisive_accuracy"]
        lines.append(
            f"| {key} | {metrics['cases']} | {metrics['outcomes'].get('verified', 0)} "
            f"| {metrics['outcomes'].get('rejected', 0)} | {metrics['outcomes'].get('unknown', 0)} "
            f"| {metrics['decisive']} | {item['independently_replayed_decisive']} "
            f"| {metrics['decisive_coverage']:.3f} | {accuracy if accuracy is not None else 'n/a'} "
            f"| {metrics['false_verified']}/{metrics['false_rejected']} |"
        )
    holdout = report["external_holdout"]
    lines.append(
        f"| external NPB | {holdout['cases']} | 0 | 0 | {holdout['statuses'].get('unknown', 0)} "
        f"| 0 | 0 | {holdout['decisive_coverage']:.3f} | n/a | "
        f"{holdout['false_verified']}/{holdout['false_rejected']} |"
    )
    lines.extend(
        [
            "",
            "## Native executions",
            "",
            f"Adversarial: **{report['corpora']['adversarial']['native']['valid_input_executions']}** ordinary + "
            f"**{report['corpora']['adversarial']['native']['alias_input_executions']}** alias = "
            f"**{report['corpora']['adversarial']['native']['valid_input_executions'] + report['corpora']['adversarial']['native']['alias_input_executions']}**; "
            f"infrastructure errors **{report['corpora']['adversarial']['native']['infrastructure_errors']}**.",
            "",
            "## s319 development example",
            "",
            "Обе memory models имеют independently replayed `verified` и packed `vaddps`. "
            "Pointer adapter: emitted `gained` для `a` и `b`, scalar fallback сохранён. "
            "Aligned arrays: strict `gained` для `a` и `b`, scalar fallback отсутствует. "
            "Это development case, не transfer hold-out.",
            "",
            "## Цена fail-closed на HPC",
            "",
            "| Case | Ground truth | Rev2 | Rev3 | Причина |",
            "|---|---|---|---|---|",
        ]
    )
    for item in report["verdict_changes"]["hpc"]:
        lines.append(
            f"| `{item['case_id']}` | {item['ground_truth']} | {item['previous']} "
            f"| {item['current']} | `{item['reason']}` |"
        )
    lines.extend(
        [
            "",
            "Потерянные решения не заменялись эвристиками после просмотра hold-out. "
            "Native differential остаётся отдельным bounded evidence и не повышает producer verdict.",
            "",
            "## Speedup",
            "",
            "Не измерялся.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    reports = {key: load(path) for key, path in PATHS.items()}
    adversarial = reports["adversarial"]
    real = reports["real"]
    hpc = reports["hpc"]
    holdout = reports["external_holdout"]["summary"]
    replay_count = sum(
        record["independent_verification"]["valid"]
        and record["independent_verification"]["replayed"]
        and record["independent_verification"]["status"] in {"verified", "rejected"}
        for record in adversarial["records"]
    )
    real_replay = sum(
        record["certificate"]["status"] in {"verified", "rejected"}
        for record in real["records"]
    )
    # Generic real/HPC certificates have integrity evidence but are not claimed
    # as independent semantic replay by the four-rule bounded verifier.
    summary = {
        "schema": "isac.rev3-consolidated-results.v1",
        "protocol_commit": PROTOCOL_COMMIT,
        "baseline_commit": BASELINE_COMMIT,
        "protocol": "docs/rev3_protocol.md",
        "corpora": {
            "adversarial": {
                "correctness": matrix_metrics(adversarial),
                "independently_replayed_decisive": replay_count,
                "independent_replay": adversarial["construction_evaluation"][
                    "independent_replay"
                ],
                "family_cluster_bootstrap": adversarial["construction_evaluation"][
                    "family_cluster_bootstrap"
                ],
                "arms": adversarial["construction_evaluation"]["all"],
                "split_correctness": split_metrics(adversarial),
                "native": reports["adversarial_native"]["summary"],
                "corpus_sha256": adversarial["corpus_sha256"],
                "native_implementation_sha256": reports["adversarial_native"][
                    "native_validation_sha256"
                ],
                "native_report_sha256": reports["adversarial_native"]["report_sha256"],
                "split": adversarial["split"],
                "implementation_sha256": adversarial["implementation_sha256"],
                "report_sha256": adversarial["report_sha256"],
            },
            "real": {
                "correctness": matrix_metrics(real),
                "blinded_correctness": real["ground_truth_evaluation"]["blinded"],
                "independently_replayed_decisive": 0,
                "producer_decisive_not_independent_replay": real_replay,
                "native": reports["real_native"]["summary"],
                "report_sha256": real["report_sha256"],
            },
            "hpc": {
                "correctness": matrix_metrics(hpc),
                "independently_replayed_decisive": 0,
                "native": reports["hpc_native"]["summary"],
                "report_sha256": hpc["report_sha256"],
            },
        },
        "external_holdout": {
            **holdout,
            "runner_sha256": reports["external_holdout"]["runner_sha256"],
            "cases_detail": [
                {
                    "case_id": certificate["case_id"],
                    "ground_truth": certificate["ground_truth"],
                    "producer": certificate["certificate"]["status"],
                    "independent_replay": replay["status"],
                    "replayed": replay["replayed"],
                }
                for certificate, replay in zip(
                    reports["external_holdout"]["certificates"],
                    reports["external_holdout"]["independent_replay"],
                    strict=True,
                )
            ],
        },
        "s319": {
            "role": reports["s319"]["s319_role"],
            "environment": reports["s319"]["environment"],
            "study_script_sha256": reports["s319"]["study_script_sha256"],
            "report_sha256": reports["s319"]["report_sha256"],
            "summary": reports["s319"]["summary"],
            "variants": {
                name: {
                    "summary": variant["summary"],
                    "native": variant["native"]["summary"],
                    "certificate": {
                        "status": variant["certificate"]["status"],
                        "proof_rule_id": variant["certificate"]["proof_rule_id"],
                        "source_sha256": variant["certificate"]["source_sha256"],
                        "candidate_sha256": variant["certificate"]["candidate_sha256"],
                    },
                    "independent_verification": variant["independent_verification"],
                }
                for name, variant in reports["s319"]["variants"].items()
            },
            "effective_bound_regression": reports["s319"]["effective_bound_regression"],
        },
        "verdict_changes": {
            name: verdict_changes(name, reports[name])
            for name in ("adversarial", "real", "hpc")
        },
        "tool_comparison": {
            "case": "TSVC_2 s319 pointer_adapter (development example)",
            "isac": {
                "execution": "measured",
                "result": "independently replayed verified; a/b ExpressionIDs; scalar fadd/vaddss before; vector fadd/vaddps after; CFG-bound alias checks and scalar fallback",
            },
            "llvm_opt_diff": {
                "execution": "not_run_tool_unavailable",
                "official_capability": "Diffs optimization remarks from two YAML records; shows changed optimization remarks, not source-level semantic correctness or hashed ExpressionID-to-ELF provenance.",
                "source": "https://llvm.org/docs/Remarks.html#opt-diff-py",
            },
            "maqao_cqa": {
                "execution": "not_run_tool_unavailable",
                "official_capability": "Static binary loop quality and vectorization/performance model; does not establish original-candidate semantic equivalence.",
                "source": "https://www.maqao.org/documentation/MAQAO.Tutorial.CQA.xphi.v3.pdf",
            },
        },
        "speedup_measured": False,
        "limitations": [
            "s319 was used to develop the bounded reduction rule and is not external transfer evidence.",
            "External NPB hold-out has zero decisive coverage; decisive accuracy is undefined.",
            "Source-semantics labels are single-agent review, not independent human annotation.",
            "Native checksum differentials are bounded evidence, not general formal proofs.",
            "Real/HPC generic producer decisions are not counted as independently replayed by the four-rule verifier.",
            "No speedup or universal vector-path execution claim is made.",
        ],
        "source_reports": {
            key: {
                "path": f"eval/expression_study/{path}",
                "sha256": hashlib.sha256((STUDY / path).read_bytes()).hexdigest(),
            }
            for key, path in PATHS.items()
        },
    }
    canonical = json.dumps(
        summary, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    summary["summary_payload_sha256"] = hashlib.sha256(canonical.encode()).hexdigest()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (OUTPUT / "summary.md").write_text(markdown(summary), encoding="utf-8", newline="\n")
    print(
        json.dumps(
            {
                "output": str(OUTPUT / "summary.json"),
                "adversarial": summary["corpora"]["adversarial"]["correctness"],
                "external": summary["external_holdout"],
                "speedup_measured": False,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
