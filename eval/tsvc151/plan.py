"""Prepare the pinned TSVC2 functions and single-goal prompts without model calls.

Optional native checks use the existing isolated runner and unchanged sources.
They qualify harness readiness, not a generated transformation or a speedup.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from Backend.candidate_patch import HEADERS, harness_contract, validate_candidate
from Backend.generation_client import GenerationClient
from Backend.generation_context import semantic_contract
from Backend.tsvc_context import ROOT, catalog, split_context
from Backend.tsvc_planning import plan_source

VERSION = "tsvc2_preparation_v1"


def _selected_cases(case_ids: list[str] | None) -> list[dict]:
    cases = catalog()["cases"]
    if case_ids is None:
        return cases
    unknown = set(case_ids) - {case["id"] for case in cases}
    if unknown:
        raise ValueError("unknown TSVC2 cases: " + ", ".join(sorted(unknown)))
    if not case_ids:
        raise ValueError("Select at least one TSVC2 case")
    return [case for case in cases if case["id"] in case_ids]


def build_inventory(case_ids: list[str] | None = None) -> dict:
    """Retain every requested function, including helper-only and review cases."""
    rows = []
    for case in _selected_cases(case_ids):
        source = (ROOT / case["source"]).read_text(encoding="utf-8")
        plan = plan_source(source)  # Verifies the pinned full source hash.
        contract = harness_contract(source)
        supported = contract["case_id"] == case["id"]
        rows.append({
            **plan,
            "source": case["source"],
            "harness_status": "supported" if supported else "unsupported",
            "compiler_screening": {
                "scope": "historical upstream C99",
                "stratum": case["compiler_stratum"],
                "statuses": case["original_status"],
                "current_adapted_simd": "not_checked",
            },
        })
    return {
        "version": VERSION,
        "upstream_revision": catalog()["source_revision"],
        "upstream_sha256": catalog()["source_sha256"],
        "scope": "Pinned adapted TSVC2 functions; source-only development inventory",
        "limitations": [
            "Syntax features and goals are hypotheses, not dependence proofs.",
            "Historical compiler screening is not current C++17 SIMD evidence.",
            "This is not a new independent test split or an optimization result.",
            "Native source-versus-source checks establish harness readiness only.",
        ],
        "model_requests": 0,
        "prompt_previews": [],
        "summary": {
            "functions": len(rows),
            "harness_supported": sum(
                row["harness_status"] == "supported" for row in rows
            ),
            "tiers": dict(Counter(row["tier"] for row in rows)),
            "first_goals": dict(Counter(
                row["next_goal"]["id"] if row["next_goal"] else "review"
                for row in rows
            )),
        },
        "cases": rows,
    }


def prompt_preview(row: dict, route: str = "source_refactor") -> dict:
    """Use the production message formatter with exactly one source-derived goal."""
    if route not in {"source_refactor", "direct_simd"}:
        raise ValueError("Unknown generation route")
    source = (ROOT / row["source"]).read_text(encoding="utf-8")
    fresh = plan_source(source)
    if any(fresh[key] != row[key] for key in ("case_id", "source_sha256")):
        raise ValueError("TSVC2 source identity changed")
    goal = fresh["next_goal"]
    if goal is None or fresh["tier"] == "review":
        raise ValueError("Review this case before requesting a transformation")
    environment, kernel = split_context(source)
    payload = {
        "prompt_strategy": VERSION,
        "MODEL_INTERFACE": "cpp_dialogue_v1",
        "SOURCE": kernel,
        "IMMUTABLE_ENVIRONMENT": environment,
        "CONTRACT": semantic_contract(harness_contract(source)),
        "SEARCH_OBJECTIVE": "simd_transformation",
        "TASK": "generate_candidate",
        "allowed_headers": sorted(HEADERS),
        "GENERATION_PLAN": {
            "policy": VERSION,
            "route": route,
            "family": goal["id"],
            "exploration_instruction": goal["instruction"],
            "requires_proof": goal["requires_proof"],
            "extra_model_calls": 0,
            "scope": "One source-derived goal; legality remains to be established",
        },
        "EVIDENCE": {
            "syntax_features": fresh["features"],
            "blockers": fresh["blockers"],
            "legality": fresh["legality"],
            "arithmetic_policy": fresh["arithmetic_policy"],
            "additional_obligations": list(dict.fromkeys(
                proof for task in fresh["goals"] for proof in task["requires_proof"]
            )),
        },
    }
    prompt = GenerationClient.format_prompt("", payload)
    return {
        "case_id": fresh["case_id"],
        "source_sha256": fresh["source_sha256"],
        "model_requests": 0,
        "prompt": prompt,
        "messages": GenerationClient.messages(prompt),
    }


def _save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def verify_baselines(report: dict, case_ids: list[str], output: Path) -> bool:
    """Check selected unchanged sources using production isolation and exact FP."""
    from Backend.benchmarker import BenchmarkEngine, CompilerConfig
    from Backend.generated_runner import FLAGS, compiler_evidence
    from Backend.generated_tsvc import run_tsvc_job

    selected = {case["id"] for case in _selected_cases(case_ids)}
    if selected - {row["case_id"] for row in report["cases"]}:
        raise ValueError("Native cases must be present in this inventory")
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002)
    engine.configs = (
        CompilerConfig("GCC -O3", "g++", FLAGS),
        CompilerConfig("Clang -O3", "clang++", FLAGS),
    )
    engine.sanitizer_flags = tuple(
        (name, (*flags, "-mavx2", "-ffp-contract=off"))
        for name, flags in engine.sanitizer_flags
    )
    passed = True
    for row in report["cases"]:
        if row["case_id"] not in selected:
            continue
        source = (ROOT / row["source"]).read_text(encoding="utf-8")
        # Recheck identity at execution, even if the inventory was built earlier.
        if plan_source(source)["source_sha256"] != row["source_sha256"]:
            raise ValueError("TSVC2 source identity changed before native verification")
        diagnostics = validate_candidate(source, source)
        result = run_tsvc_job(
            engine, source, source, harness_contract(source), measure_performance=False
        )
        evidence = compiler_evidence(engine, source)
        native = {
            "case_id": row["case_id"],
            "source_sha256": row["source_sha256"],
            "scope": "Unchanged SOURCE versus itself; harness baseline only",
            "source_policy_diagnostics": diagnostics,
            "correctness": result,
            "simd": evidence,
            "speedup": "not_measured",
        }
        relative_path = f"baselines/{row['case_id']}.json"
        _save(output / relative_path, native)
        row["baseline_verification"] = {
            "report": relative_path,
            "validation_passed": result["validation_passed"],
            "failure_stage": result.get("failure_stage"),
            "gcc_assembly_compile_ok": evidence["assembly_compile_ok"],
            "gcc_target_packed_compute_count": evidence["packed_compute_operation_count"],
            "speedup": "not_measured",
            "scope": native["scope"],
        }
        ok = (result["validation_passed"] and evidence["assembly_compile_ok"]
              and not diagnostics)
        passed &= ok
        print(
            json.dumps({"case": row["case_id"], **row["baseline_verification"]}),
            flush=True,
        )
    report["summary"]["native_baselines_checked"] = len(selected)
    report["summary"]["native_correctness_passed"] = sum(
        row.get("baseline_verification", {}).get("validation_passed") is True
        for row in report["cases"]
    )
    return passed


def write_report(report: dict, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    _save(output / "plan.json", report)
    with (output / "plan.csv").open("w", encoding="utf-8", newline="") as handle:
        fields = [
            "case_id", "source_sha256", "harness_status", "tier", "blockers",
            "first_goal", "historical_c99_stratum", "candidate_correctness",
            "candidate_simd", "speedup",
        ]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in report["cases"]:
            writer.writerow({
                **{key: row[key] for key in fields[:4]},
                "blockers": "; ".join(row["blockers"]),
                "first_goal": row["next_goal"]["id"] if row["next_goal"] else "review",
                "historical_c99_stratum": row["compiler_screening"]["stratum"],
                "candidate_correctness": row["checks"]["correctness"],
                "candidate_simd": row["checks"]["simd"],
                "speedup": row["checks"]["speedup"],
            })
    lines = [
        "# Подготовка TSVC2 к векторизации", "",
        f"Функций: {len(report['cases'])}; harness поддерживает: "
        f"{report['summary']['harness_supported']}. Запросов модели: 0.", "",
        "Исходники и единый интерфейс C++17 сохранены. Exact FP, без FMA/fast-math.",
        "Признаки получены из AST: это гипотезы для выбора цели, а не доказательства",
        "независимости. Векторизация компиляторов из каталога — исторический C99.",
        "Проверки SOURCE против SOURCE подтверждают только работу harness.",
        "Корректность кандидата, новая SIMD и ускорение требуют отдельных проверок.", "",
        "Актуальные запросы перечислены в prompt_previews файла plan.json.",
        "При повторном запуске состав запросов определяется этим списком.", "",
        "Сначала рассмотреть direct; для boundary установить точную границу;",
        "для ordered сохранить скалярный порядок; indexed/control/layout требуют",
        "проверки конфликтов, предикатов и расписания. review остаётся в датасете.", "",
        "| Функция | Группа | Первая цель | Препятствия |",
        "|---|---|---|---|",
    ]
    for row in report["cases"]:
        goal = row["next_goal"]["id"] if row["next_goal"] else "review"
        blockers = ", ".join(row["blockers"]) or "не установлены; независимость неизвестна"
        lines.append(f"| {row['case_id']} | {row['tier']} | {goal} | {blockers} |")
    (output / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", nargs="+", help="Default: all 151 TSVC2 functions")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--prompts", action="store_true", help="Save previews; no model calls"
    )
    parser.add_argument("--route", choices=("source_refactor", "direct_simd"),
                        default="source_refactor")
    parser.add_argument(
        "--native-cases", nargs="+", help="Run only inside the isolated runner"
    )
    args = parser.parse_args(argv)
    report = build_inventory(args.cases)
    if args.prompts:
        for row in report["cases"]:
            if row["next_goal"] and row["tier"] != "review":
                relative_path = f"prompts/{row['case_id']}.json"
                _save(args.output / relative_path, prompt_preview(row, args.route))
                report["prompt_previews"].append({
                    "case_id": row["case_id"], "path": relative_path,
                    "source_sha256": row["source_sha256"], "route": args.route,
                    "goal": row["next_goal"]["id"],
                })
    write_report(report, args.output)
    passed = report["summary"]["harness_supported"] == len(report["cases"])
    if args.native_cases:
        passed = verify_baselines(report, args.native_cases, args.output) and passed
        write_report(report, args.output)
    print(json.dumps(report["summary"], ensure_ascii=False), flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
