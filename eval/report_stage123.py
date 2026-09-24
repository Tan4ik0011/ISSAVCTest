"""Render saved eval JSON without rerunning models or benchmarks."""
import argparse
import json
from pathlib import Path


def render(reports):
    lines = ["# P6 SIMD: проверки, воспроизводимый eval и строгий отбор", "",
             "Coverage = выбранные ускоряющие замены / допустимые циклы. Это не покрытие строк.", "",
             "Mock-числа синтетические. Реальные замеры могут различаться между запусками; "
             "этот отчёт воспроизводится из сохранённых JSON без новых измерений.", ""]
    for report in reports:
        m = report["metrics"]
        contract = report.get("corpus_contract", {})
        lines += [f"## {report['provider']} ({report['measurement_mode']})", "",
                  f"Analysis: `{report['analysis_id']}`. Corpus: `{report['corpus_hash']}`.", "",
                  f"Corpus contract: `{contract.get('corpus_version', 'legacy')}`; "
                  f"execution: `{contract.get('execution_model', 'unknown')}`; "
                  f"seed: `{contract.get('seed', 'unknown')}`.", "",
                  f"Implementation: `{report.get('implementation_hash', 'legacy')}`.", "",
                  f"Циклов: {m['total_loops']}; допустимых: {m['eligible_loops']}; "
                  f"кандидатов: {m['llm_candidate_count']}; полностью проверены: {m['fully_verified_candidate_count']}.", "",
                  f"Выбрано: {m['accelerated_loop_count']}/{m['eligible_loops']}; coverage: {m['coverage']:.2%}. "
                  f"Compile rate: {m['compile_rate']:.2%}; verified rate: {m['verified_rate']:.2%}.", "",
                  f"Target SIMD coverage (включая generator_pending): "
                  f"{m.get('target_simd_coverage', m['coverage']):.2%} "
                  f"({m['accelerated_loop_count']}/{m.get('target_eligible_loops', m['eligible_loops'])}).", "",
                  f"SIMD candidate rate: {m.get('simd_candidate_rate', m['candidate_creation_rate']):.2%}; "
                  f"verified_no_gain: {m.get('verified_no_gain_candidate_count', 0)}; "
                  f"compiler_specific_gain: {m.get('compiler_specific_gain_candidate_count', 0)}.", "",
                  f"Safety accuracy: {m['safety_correct_loops']}/{m['safety_evaluable_loops']}. "
                  "Это результат на данном корпусе, не доказательство безопасности произвольного кода.", "",
                  "| Case | Obstacle | Expected | Strategy | Level | GCC median [CI] / CV | Clang median [CI] / CV | Решение |",
                  "|---|---|---|---|---:|---|---|---|"]
        for case in report["cases"]:
            candidates = [c for c in case["candidates"] if c["generated"]] or [{}]
            for candidate in candidates:
                values = {}
                for row in candidate.get("benchmark_speedups", []):
                    values[row["compiler"]] = (f"{row['speedup']:.3f}× "
                        f"[{row['speedup_ci_low']:.3f}, {row['speedup_ci_high']:.3f}] / {row['speedup_cv']:.1%}")
                decision = candidate.get("benchmark_decision") or case["outcome"]
                lines.append(f"| {case['case_id']} | {case.get('obstacle', '—')} | "
                             f"{case.get('expected_outcome', '—')} | {candidate.get('strategy', '—')} | {case['level']} | "
                             f"{values.get('GCC -O3', '—')} | {values.get('Clang -O3', '—')} | {decision} |")
        lines += ["", "Причины отсутствия выбранной замены: " +
                  ", ".join(f"{k}: {v}" for k, v in sorted(m["no_result_reasons"].items())) + ".", "",
                  "### Speedup по компиляторам и уровням", "",
                  "| Compiler | Level | N | Median | Geomean | Median CV | Median CI | Min samples |",
                  "|---|---:|---:|---:|---:|---:|---|---:|"]
        groups = m.get("speedup_by_compiler_and_level", [])
        if groups:
            for group in groups:
                lines.append(
                    f"| {group['compiler']} | {group['level']} | {group['count']} | "
                    f"{group['median_speedup']} | {group['geometric_mean_speedup']} | "
                    f"{group['median_cv']} | [{group['median_ci_low']}, "
                    f"{group['median_ci_high']}] | {group['min_sample_count']} |"
                )
        else:
            lines.append("| — | — | 0 | — | — | — | — | — |")
        lines.append("")
    lines += ["## Как трактовать результат", "",
              "- selected требует корректности, sanitizer-проверок, проверенных путей и выигрыша на обоих компиляторах.",
              "- В каждом замере ≥15 пар; CV — робастная оценка 1.4826×MAD/median. "
              "95% CI медианы — по биномиальным порядковым статистикам. Нижняя граница должна превышать порог ускорения.",
              "- verified_no_gain означает отсутствие подтверждённого выигрыша по строгому критерию, "
              "а не доказанное отсутствие любого ускорения. Точная причина указана в последнем столбце.",
              "- compiler_specific_gain означает подтверждённый выигрыш только на одном из обязательных компиляторов; "
              "такой кандидат не получает selected и не увеличивает performance coverage.",
              "- generator_pending — целевой положительный кейс корпуса, для которого trusted-генератор ещё не реализован; "
              "он не включается в текущий знаменатель performance coverage.",
              "- deterministic выбирает trusted-план без LLM; live запрашивает выбор у модели. "
              "Код trusted-планов создаёт тот же генератор. Разница замеров сама по себе не доказывает преимущество модели.",
              "- Portable masked SIMD проходит проверки, но если он медленнее scalar baseline, он не выбирается.", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("reports", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(render([json.loads(p.read_text(encoding="utf-8-sig")) for p in args.reports]), encoding="utf-8")
