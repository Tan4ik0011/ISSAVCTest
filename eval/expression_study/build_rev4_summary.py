# ruff: noqa: E501 -- generated Markdown tables and evidence descriptions
"""Build the sole numeric source for rev4 tables, figures and thesis prose."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STUDY = ROOT / "eval/expression_study"
OUTPUT = STUDY / "results_rev4_summary"
FREEZE_COMMIT = "da684f31d196321b6073b46566903226e6ca51a1"
BASE_COMMIT = "4d5f2ea7bf746a28b6770ecaa1a9d0b8c98cf293"
PATHS = {
    "pre_fix": "results_rev4_pre_fix/report.json",
    "s319": "results_upstream_simd_rev4/study.json",
    "holdout": "results_rev4_holdout/study.json",
    "corpus": "results_rev4_holdout/corpus.json",
    "selection": "results_rev4_holdout/selection.json",
    "initial_holdout": "results_rev4_holdout/study_initial_infra_error.json",
    "initial_corpus": "results_rev4_holdout/corpus_initial.json",
}


def load(relative: str) -> dict:
    return json.loads((STUDY / relative).read_text(encoding="utf-8"))


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compact_s319(variant: dict) -> dict:
    return {
        "certificate_status": variant["certificate"]["status"],
        "proof_rule_id": variant["certificate"]["proof_rule_id"],
        "effective_loop_bound": variant["certificate"]["source_schedule"][
            "effective_loop_bound"
        ],
        "independent_verification": variant["independent_verification"],
        "native": variant["native"]["summary"],
        "summary": variant["summary"],
    }


def markdown(report: dict) -> str:
    holdout = report["holdout"]
    native = holdout["native"]
    lines = [
        "# ISAC rev4: единый числовой отчёт",
        "",
        f"Base: `{report['base_commit']}`; freeze: `{report['freeze_commit']}`.",
        "Rev3 и её исходные отчёты не перезаписывались. Все новые рисунки и числовые утверждения rev4 читают этот summary.",
        "",
        "## 1. Фактическая граница цикла",
        "",
        "| Контроль | До rev4 | После rev4: producer / independent verifier |",
        "|---|---|---|",
    ]
    for item in report["macro_regressions"]:
        lines.append(f"| {item['case']} | {item['before']} | {item['after']} |")
    lines.extend(
        [
            "",
            "Pre-fix Clang и GCC на пяти непересекающихся массивах с `c[0]=1` вернули original `2`, candidate `0`. Post-fix оба модуля возвращают `unknown`; forged positive также не подтверждается.",
            "",
            "## 2. Development `s319`: correctness и SIMD",
            "",
            "| Memory model | Producer | Independent replay | Native | Strict SIMD | Emitted SIMD |",
            "|---|---|---|---|---|---|",
        ]
    )
    for name, item in report["s319"]["variants"].items():
        summary = item["summary"]
        lines.append(
            f"| {name} | {item['certificate_status']} | {item['independent_verification']['status']} "
            f"(replayed={item['independent_verification']['replayed']}) | "
            f"{item['native']['valid_input_executions']} executions, {item['native']['mismatches']} mismatches | "
            f"{summary['strict_gained_destinations'] or 'no strict gained'} | "
            f"{summary['gained_destinations'] or 'no emitted gained'} |"
        )
    lines.extend(
        [
            "",
            "`s319` использован при разработке правила и не является transfer evidence. Pointer adapter сохраняет scalar fallback; aligned arrays дают strict `gained` для `a` и `b`.",
            "",
            "## 3. Действительно новые проекты после freeze",
            "",
            "| Проект | Commit | Eligible | Selected | Shortfall |",
            "|---|---|---:|---:|---:|",
        ]
    )
    for name, item in holdout["projects"].items():
        lines.append(
            f"| {name} | `{item['commit']}` | {item['eligible_unique_loops']} | "
            f"{item['selected_loops']} | {item['shortfall']} |"
        )
    lines.extend(
        [
            "",
            "| Project / function / lines | Expected | Producer | Independent replay | Ordinary / alias mismatches | Strict SIMD | Emitted SIMD | Verified+SIMD |",
            "|---|---|---|---|---:|---|---|---|",
        ]
    )
    for item in holdout["cases_detail"]:
        lines.append(
            f"| {item['project']} / `{item['function']}` / {item['lines']} | {item['expected']} | "
            f"{item['producer']} | {item['independent']} (replayed={item['replayed']}) | "
            f"{item['ordinary_mismatches']} / {item['alias_mismatches']} | {item['strict_simd']} | "
            f"{item['emitted_simd']} | {item['verified_and_simd']} |"
        )
    lines.extend(
        [
            "",
            f"Выбрано **{holdout['selected_cases']}** пар. Independently replayed decisive: **{holdout['independently_replayed_decisive']}**; independently replayed verified: **{holdout['independently_replayed_verified']}**; verified+SIMD: **{holdout['verified_and_traced_simd_pairs']}**.",
            f"Native: **{native['ordinary_executions']}** ordinary + **{native['adapter_alias_executions']}** adapter-alias executions; mismatches **{native['ordinary_mismatches']} / {native['adapter_alias_mismatches']}**; infrastructure errors **{native['infrastructure_errors']}**.",
            "ExpressionID для выбранного integer-reduction loop не сформированы: strict и emitted SIMD transitions отсутствуют. Это не нулевое число векторных инструкций в объектном файле, а отсутствие прослеживаемого expression-level перехода.",
            "",
            "### Технический повтор",
            "",
            f"Первый запуск сохранён отдельно: 4 infrastructure errors из-за попытки компоновщика записать executable в уже существующие provenance directories `original` и `candidate`. Исправлено только размещение temporary native executables. Semantic cases, labels, inputs, selection и rules не изменены: **{report['technical_rerun']['semantic_cases_unchanged']}**. Итоговый запуск не содержит infrastructure errors.",
            "",
            "## 4. Вывод",
            "",
            "Ложный `verified` для фактической macro-границы устранён. На ранее не виденных парах независимо подтверждённый полезный verified с прослеживаемым SIMD получен на **0 из 1**. Малая выборка — результат заранее зафиксированных критериев; shortfall не восполнялся вручную. Speedup не измерялся.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    reports = {key: load(path) for key, path in PATHS.items()}
    pre = reports["pre_fix"]
    s319 = reports["s319"]
    holdout = reports["holdout"]
    corpus = reports["corpus"]
    initial = reports["initial_holdout"]
    semantic_cases_unchanged = reports["initial_corpus"]["cases"] == corpus["cases"]
    if not semantic_cases_unchanged:
        raise RuntimeError("Technical rerun changed frozen semantic cases")
    positive = s319["variants"]["pointer_adapter"]
    decisions = s319["effective_bound_regression"]["decisions"]
    regressions = [
        {
            "case": "Неизменённый s319, LEN_1D=32000",
            "before": "verified / replayed verified",
            "after": f"{positive['certificate']['status']} / {positive['independent_verification']['status']}, replayed={positive['independent_verification']['replayed']}",
        },
        {
            "case": "Одинаковая data-dependent граница",
            "before": "не засчитывалась как доказанная",
            "after": f"{decisions['same_data_dependent_bound']['producer_status']} / {decisions['same_data_dependent_bound']['independent_verification']['status']}",
        },
        {
            "case": "#define 32000 → #undef → #define (32000 * (a[0] == 0))",
            "before": f"{pre['producer']['status']} / {pre['independent_verification']['status']}, replayed={pre['independent_verification']['replayed']}",
            "after": f"{decisions['undef_redefine_data_dependent_bound']['producer_status']} / {decisions['undef_redefine_data_dependent_bound']['independent_verification']['status']}",
        },
        {
            "case": "Только candidate 32000 → 31999",
            "before": "verified у producer; independent verifier не подтверждал",
            "after": f"{decisions['candidate_changed_bound']['producer_status']} / {decisions['candidate_changed_bound']['independent_verification']['status']}",
        },
        {
            "case": "Изменение только перед вторым проходом",
            "before": "не покрывалось",
            "after": f"{decisions['second_pass_changed_bound']['producer_status']} / {decisions['second_pass_changed_bound']['independent_verification']['status']}",
        },
        {
            "case": "Другое значение в #if 0",
            "before": "не покрывалось",
            "after": "verified / replayed verified (tests/test_macro_bound_rev4.py)",
        },
        {
            "case": "Header/CLI bound; missing или wrong replay context",
            "before": "не проверялось independent replay",
            "after": "verified при том же context; unknown при missing/wrong context",
        },
        {
            "case": "Forged positive certificate",
            "before": "подтверждался для macro-контрпримера",
            "after": "integrity/semantic disagreement, unknown",
        },
    ]
    cases_detail = []
    corpus_by_id = {case["case_id"]: case for case in corpus["cases"]}
    for item in holdout["cases"]:
        source = corpus_by_id[item["case_id"]]["provenance"]
        cases_detail.append(
            {
                "case_id": item["case_id"],
                "project": source["project"],
                "repository": source["repository"],
                "commit": source["commit"],
                "path": source["path"],
                "function": source["function"],
                "lines": f"{source['start_line']}–{source['end_line']}",
                "loop_sha256": source["loop_sha256"],
                "expected": item["ground_truth"]["label"],
                "producer": item["summary"]["producer_status"],
                "producer_reason": item["certificate"].get("reason"),
                "independent": item["summary"]["independent_status"],
                "replayed": item["summary"]["independent_replayed"],
                "ordinary_mismatches": item["summary"]["native_ordinary_mismatches"],
                "alias_mismatches": item["summary"]["native_adapter_alias_mismatches"],
                "infrastructure_errors": item["summary"]["native_infrastructure_errors"],
                "strict_simd": item["strict_simd"] or "no ExpressionID",
                "emitted_simd": item["emitted_simd"] or "no ExpressionID",
                "verified_and_simd": item["summary"]["verified_and_traced_simd_same_pair"],
            }
        )
    summary = {
        "schema": "isac.rev4-consolidated-results.v1",
        "base_commit": BASE_COMMIT,
        "freeze_commit": FREEZE_COMMIT,
        "protocol": "docs/rev4_protocol.md",
        "macro_regressions": regressions,
        "pre_fix_native": pre["native"],
        "s319": {
            "role": s319["s319_role"],
            "report_sha256": s319["report_sha256"],
            "runner_sha256": s319["study_script_sha256"],
            "environment": s319["environment"],
            "variants": {name: compact_s319(item) for name, item in s319["variants"].items()},
            "effective_bound_regression": s319["effective_bound_regression"],
        },
        "holdout": {
            **holdout["summary"],
            "projects": holdout["projects"],
            "native": holdout["cases"][0]["native"]["summary"] if holdout["cases"] else {},
            "cases_detail": cases_detail,
            "runner_sha256": holdout["runner_sha256"],
            "selection_sha256": holdout["selection_sha256"],
            "corpus_payload_sha256": holdout["corpus_payload_sha256"],
            "report_payload_sha256": holdout["report_payload_sha256"],
        },
        "technical_rerun": {
            "initial_report": "eval/expression_study/results_rev4_holdout/study_initial_infra_error.json",
            "initial_report_sha256": digest(STUDY / PATHS["initial_holdout"]),
            "initial_infrastructure_errors": initial["summary"]["native_infrastructure_errors"],
            "reason": "Linker output names collided with existing original/candidate provenance directories.",
            "fix": "Temporary native executables now use separate per-configuration temporary directories.",
            "semantic_cases_unchanged": semantic_cases_unchanged,
            "selection_labels_inputs_transformation_rules_changed": False,
            "final_infrastructure_errors": holdout["summary"]["native_infrastructure_errors"],
        },
        "speedup_measured": False,
        "limitations": [
            "Only one loop satisfied the frozen criteria across two projects; shortfall was published, not manually repaired.",
            "The unseen source label is single-agent semantics review, not independent human annotation.",
            "Native equality covers bounded deterministic inputs and declared read-only alias only; shifted overlaps are untested.",
            "The selected integer-reduction loop produced no ExpressionID, so no strict or emitted SIMD transition is claimed.",
            "s319 is development evidence and is excluded from unseen transfer counts.",
            "No runtime vector-path coverage or speedup was measured.",
        ],
        "source_reports": {
            key: {
                "path": f"eval/expression_study/{path}",
                "sha256": digest(STUDY / path),
            }
            for key, path in PATHS.items()
        },
    }
    canonical = json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    summary["summary_payload_sha256"] = hashlib.sha256(canonical.encode()).hexdigest()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (OUTPUT / "summary.md").write_text(markdown(summary), encoding="utf-8", newline="\n")
    print(json.dumps({"output": str(OUTPUT / "summary.json"), "holdout": summary["holdout"], "speedup_measured": False}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
