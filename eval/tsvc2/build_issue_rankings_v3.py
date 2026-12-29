"""Review the two-compiler TSVC 2 misses under VecTrans-like flags.

Families below are manually reviewed *source patterns*, not proven causal
labels. Compiler phrases are counted independently and may overlap.
"""

from __future__ import annotations

import collections
import csv
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
REPORT = HERE / "compiler_reports_v3.json"
INVENTORY = HERE / "all_loops_grouped_v2.csv"
SOURCE = ROOT / "work" / "tsvc2-source" / "src" / "tsvc.c"
CASES_OUT = HERE / "issue_cases_v3.csv"
RANKINGS_OUT = HERE / "issue_rankings_v3.json"
REPORT_OUT = HERE / "ISSUE_RANKINGS_V3.md"

# One primary, provisional source pattern per case. These assignments were
# checked against the loop body; they must not be inferred from a single remark.
FAMILIES = {
    "fixed_element_dependency": ("Чтение фиксированного элемента записываемого массива", 1,
        "Выделить итерацию, которая пишет читаемый элемент, и доказать порядок чтений; затем проверить границы и точное совпадение результатов.",
        "s1113 s293"),
    "lagged_state": ("Предыдущий индекс или значение в скалярном состоянии", 2,
        "Вывести закрытую форму сдвига, выделить начальные итерации и доказать начальные значения и отсутствие изменяющих записей.",
        "s255 s291 s292"),
    "statement_reordering": ("Порядок операторов и соседние обращения", 3,
        "Построить зависимости чтение/запись для соседних итераций; менять порядок только при доказанном сохранении значений.",
        "s211 s212 s1213"),
    "loop_distribution": ("Разделение операторов по проходам", 3,
        "Проверить все межоператорные зависимости и наблюдаемое состояние между проходами; отдельно оценить, станет ли этап векторным.",
        "s221 s222"),
    "node_splitting": ("Расщепление через временный массив", 4,
        "Доказать границы и зависимость между исходными/промежуточными массивами, выделить память и сохранить порядок вычислений.",
        "s241 s242 s244 s1244"),
    "nested_induction": ("Вложенная индукция и зависимость по j", 5,
        "Проверить формулу индекса k и границы; отдельно решать настоящую зависимость bb[j-1][i] → bb[j][i].",
        "s126"),
    "packed_array_index": ("Упакованный двумерный индекс", 4,
        "Проверить формулу смещения, переполнение и пределы массива; реконструировать независимые итерации.",
        "s141"),
    "conditional_argmax": ("Условный максимум с индексом", 4,
        "Сохранить правило выбора индекса при равенстве, NaN и signed zero; для s318 также разобрать goto и индекс k.",
        "s315 s318 s3110 s13110"),
    "goto_control": ("Переход внутри цикла", 4,
        "Построить CFG и доказать число итераций, а также отсутствие изменения порядка побочных эффектов.",
        "s277"),
    "switch_control": ("switch с переходами", 4,
        "Развернуть ветви лишь после проверки CFG, fallthrough и эквивалентности каждого пути.",
        "s442"),
    "reverse_crossing": ("Встречные индексы одного массива", 4,
        "Разделить область на независимые участки и доказать, какие чтения видят старые или новые значения.",
        "s281"),
    "triangular_transpose": ("Треугольный обход с транспонированным чтением", 3,
        "Доказать непересечение чтений верхнего и записей нижнего треугольника; проверить границы и перестановку обхода.",
        "s114"),
    "linear_memory_dependence": ("Линейная зависимость в массиве", 5,
        "Нужен специальный параллельный алгоритм или волновой обход с доказательством порядка и точности.",
        "s116"),
    "data_dependent_output_index": ("Индекс записи зависит от данных", 5,
        "Определить итоговые позиции через префиксную сумму/упаковку и проверить порядок записей и границы.",
        "s123 s341 s342 s343"),
    "scalar_carry": ("Оставшееся скалярное состояние между итерациями", 5,
        "Зависимость по состоянию требует отдельной алгебраической формы и проверки всех путей управления.",
        "s2251 s258 s261"),
    "loop_interchange": ("Вложенный обход с зависимостью", 5,
        "Перестановка возможна только после анализа векторов зависимостей и порядка вычислений; название теста не доказывает допустимость.",
        "s232 s233 s2233"),
    "array_expansion": ("Расширение временного массива", 5,
        "Проверить размер временного состояния, инициализацию и перенос значения между итерациями.",
        "s256"),
    "wavefront": ("Волновая зависимость", 5,
        "Нужен волновой порядок с доказательством зависимостей по обеим координатам.",
        "s2111"),
    "running_sum": ("Накопленная сумма", 5,
        "Для floating point требуется учитывать порядок сложений; параллельная scan меняет результат при строгой точности.",
        "s3112"),
    "linear_recurrence": ("Линейная рекуррентность", 5,
        "Нужен специальный параллельный алгоритм; для floating point проверить порядок и точность.",
        "s321 s322 s323"),
}

DIAGNOSTIC_PHRASES = {
    "clang_unidentified_reduction": ("Clang", "value that could not be identified as reduction"),
    "clang_unsafe_dependent_memory": ("Clang", "unsafe dependent memory operations"),
    "clang_unknown_array_bounds": ("Clang", "cannot identify array bounds"),
    "clang_unknown_trip_count": ("Clang", "could not determine number of loop iterations"),
    "clang_switch": ("Clang", "loop contains a switch statement"),
    "gcc_control_flow": ("GCC", "control flow in loop"),
    "gcc_complicated_access": ("GCC", "complicated access pattern"),
    "gcc_no_vectype": ("GCC", "no vectype for stmt"),
}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build() -> dict:
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    if report["source_sha256"] != sha(SOURCE):
        raise ValueError("Pinned TSVC source checksum differs from report")
    if report["grouped_inventory_sha256"] != sha(INVENTORY):
        raise ValueError("Inventory differs from report")
    if len(report["runs"]) != 4:
        raise ValueError("Expected four compiler runs")
    for run in report["runs"]:
        if not run["compile_ok"] or sha(ROOT / run["raw_log"]) != run["raw_log_sha256"]:
            raise ValueError(f"Invalid compile or raw log: {run['raw_log']}")
    runs = {(r["configuration"], r["compiler"]): r for r in report["runs"]}
    if set(runs) != {(m, c) for m in ("baseline", "paper_flags") for c in ("GCC", "Clang")}:
        raise ValueError("Wrong compiler/configuration matrix")
    per_run = {key: {case["case_id"]: case for case in run["cases"]}
               for key, run in runs.items()}
    inventory = {row["case_id"]: row for row in csv.DictReader(INVENTORY.open(encoding="utf-8", newline=""))}
    if len(inventory) != 300 or any(set(cases) != set(inventory) for cases in per_run.values()):
        raise ValueError("The four runs must cover all 300 inventory loops")
    for key, row in inventory.items():
        for compiler, field in (("GCC", "gcc_status"), ("Clang", "clang_status")):
            if row[field] != per_run[("baseline", compiler)][key]["status"]:
                raise ValueError(f"Recollected baseline differs from pinned inventory: {key}, {compiler}")
    computational = {key for key, row in inventory.items() if row["role"] == "computational"}
    if len(computational) != 162:
        raise ValueError("Expected 162 computational loops")

    def dual_misses(mode: str) -> set[str]:
        return {key for key in computational
                if all(per_run[(mode, compiler)][key]["status"] == "missed"
                       for compiler in ("GCC", "Clang"))}

    target = dual_misses("paper_flags")
    baseline = dual_misses("baseline")
    families_by_case = {}
    for family, (_, _, _, names) in FAMILIES.items():
        for name in names.split():
            matches = [key for key in target if inventory[key]["function"] == name]
            if len(matches) != 1 or matches[0] in families_by_case:
                raise ValueError(f"Ambiguous manual mapping: {name}")
            families_by_case[matches[0]] = family
    if target != set(families_by_case) or len(target) != 41 or len(baseline) != 50:
        raise ValueError(f"Review target changed: target={len(target)}, mapping={len(families_by_case)}, baseline={len(baseline)}")
    lines = SOURCE.read_text(encoding="utf-8").splitlines()
    records = []
    phrase_counts = collections.Counter()
    for key in sorted(target, key=lambda k: (inventory[k]["line"], k)):
        row = inventory[key]
        line = int(row["line"])
        if not 1 <= line <= len(lines) or "for (" not in lines[line - 1]:
            raise ValueError(f"Loop location no longer matches source: {key}")
        messages = {compiler: list(dict.fromkeys(
            item["message"] for item in per_run[("paper_flags", compiler)][key]["own_scope_diagnostics"]
            if item["severity"] in ("missed", "analysis", "remark")))
            for compiler in ("GCC", "Clang")}
        tags = [tag for tag, (compiler, phrase) in DIAGNOSTIC_PHRASES.items()
                if any(phrase in message.lower() for message in messages[compiler])]
        phrase_counts.update(tags)
        records.append({
            "case_id": key, "function": row["function"], "line": line,
            "source_sha256": report["source_sha256"],
            "source_excerpt": "\n".join(lines[line - 1:min(line + 2, len(lines))]),
            "structural_group_v2": row["group"], "source_pattern": families_by_case[key],
            "review_state": "provisional_source_pattern_not_causal_proof",
            "gcc_baseline_status": per_run[("baseline", "GCC")][key]["status"],
            "clang_baseline_status": per_run[("baseline", "Clang")][key]["status"],
            "gcc_paper_flags_status": "missed", "clang_paper_flags_status": "missed",
            "diagnostic_tags": "|".join(tags),
            "gcc_messages": " | ".join(messages["GCC"]),
            "clang_messages": " | ".join(messages["Clang"]),
        })
    with CASES_OUT.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    counts = collections.Counter(item["source_pattern"] for item in records)

    def entry(family: str) -> dict:
        title, ease, condition, _ = FAMILIES[family]
        return {"source_pattern": family, "title_ru": title, "count": counts[family],
                "share_of_41": round(counts[family] / 41, 4), "ease_score": ease,
                "ease_condition": condition,
                "functions": [item["function"] for item in records if item["source_pattern"] == family],
                "review_state": "provisional_source_pattern_not_causal_proof"}

    result = {
        "schema_version": 3, "source_revision": report["source_revision"],
        "source_sha256": report["source_sha256"], "compiler_reports_sha256": sha(REPORT),
        "raw_log_sha256": {f"{r['configuration']}_{r['compiler']}": r["raw_log_sha256"] for r in report["runs"]},
        "flags_and_versions": {f"{mode}_{compiler}": {"flags": run["flags"], "version": run["version"]}
                               for (mode, compiler), run in runs.items()},
        "population": {"ast_loops": 300, "computational_loops": 162,
                       "baseline_dual_explicit_misses": len(baseline),
                       "paper_flags_dual_explicit_misses": len(target),
                       "baseline_only_functions": sorted(inventory[key]["function"] for key in baseline - target)},
        "selection": "Computational AST loop with explicit missed status from both GCC and Clang at -O3 -ffast-math; one source-pattern label per selected loop.",
        "interpretation": "Source patterns are provisional manual review labels, not proven causal blockers. Compiler diagnostic phrase counts overlap and are not categories of failure.",
        "ease_scale": "1=local bounded split with controlled pilot; 2=local index normalization with boundary proof; 3=multi-statement dependence proof; 4=complex bounds/control/FP semantics; 5=parallel algorithm or hard recurrence. Estimated effort, not measured speedup.",
        "diagnostic_phrase_counts_overlapping": dict(sorted(phrase_counts.items())),
        "by_count": [entry(family) for family in sorted(counts, key=lambda k: (-counts[k], k))],
        "by_ease": [entry(family) for family in sorted(counts, key=lambda k: (FAMILIES[k][1], -counts[k], k))],
    }
    RANKINGS_OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_markdown(result)
    return result


def write_markdown(data: dict) -> None:
    def table(entries: list[dict], order: str) -> list[str]:
        lines = []
        if order == "count":
            lines += ["| Случаев | Форма цикла | Сложность¹ | Примеры |",
                      "|---:|---|---:|---|"]
            for row in entries:
                lines.append(f"| {row['count']} | {row['title_ru']} | {row['ease_score']} | "
                             f"{', '.join('`' + name + '`' for name in row['functions'])} |")
        else:
            lines += ["| Сложность¹ | Форма цикла | Случаев | Что нужно доказать перед изменением |",
                      "|---:|---|---:|---|"]
            for row in entries:
                lines.append(f"| {row['ease_score']} | {row['title_ru']} | {row['count']} | "
                             f"{row['ease_condition']} |")
        return lines

    count = data["by_count"]
    ease = data["by_ease"]
    if sum(row["count"] for row in count) != 41 or set(row["source_pattern"] for row in count) != set(row["source_pattern"] for row in ease):
        raise ValueError("Ranking totals differ from the reviewed cohort")
    versions = data["flags_and_versions"]
    notes = [
        "# TSVC 2: сообщения компиляторов и два рейтинга проблем",
        "",
        "## Как получены данные",
        "",
        "Закреплённая ревизия TSVC 2: `" + data["source_revision"] + "`. "
        "В исходнике 300 AST-циклов; 138 внешних циклов измеряют время, "
        "162 выполняют вычисления. Полный исходник скомпилирован каждым компилятором "
        "дважды: с базовыми флагами `-O3 -march=native -std=c99` и с добавленным "
        "`-ffast-math`. Оба прогона включали флаги диагностик векторизации.",
        "",
        f"- GCC: `{versions['paper_flags_GCC']['version']}`; отчёт `-fopt-info-vec-all`.",
        f"- Clang: `{versions['paper_flags_Clang']['version']}`; отчёты "
        "`-Rpass=loop-vectorize -Rpass-missed=loop-vectorize -Rpass-analysis=loop-vectorize`.",
        "- Критерий основного рейтинга: вычислительный цикл получил **явный отказ** "
        "от обоих компиляторов с `-ffast-math`. Таких циклов **41**. "
        "Один только пропуск положительного сообщения не считается отказом.",
        ("- Без `-ffast-math` таких циклов **50**. Девять случаев из базового набора "
         "не входят в основной рейтинг при флагах статьи: "
         + ", ".join('`' + name + '`' for name in data["population"]["baseline_only_functions"]) + "."),
        "",
        "Это **похожая процедура сбора**, а не численное воспроизведение "
        "[VecTrans](https://arxiv.org/html/2503.19449v3): версии компиляторов, "
        "состав источника и набор компиляторов отличаются. `-march=native` зависит "
        "от CPU окружения; `-ffast-math` меняет правила вычислений с плавающей точкой.",
        "",
        "Каждый из 41 циклов просмотрен по телу исходника. В CSV сохранены "
        "исходная строка, предварительная группа по форме, оба статуса без и с "
        "`-ffast-math`, а также тексты диагностик. Эти группы **не являются "
        "доказанными причинами**: подтвердить причину помогут анализ зависимостей "
        "и проверяемое контрольное преобразование.",
        "",
        "## Рейтинг по количеству",
        "",
        "Каждый цикл учтён ровно один раз, по преобладающей форме кода. "
        "Группы с одинаковым числом случаев равны по частоте.",
        "",
        *table(count, "count"),
        "",
        "## Рейтинг по простоте безопасного преобразования",
        "",
        "¹ Оценка труда для **проверяемого шаблона**: 1 — локальное выделение "
        "итерации с уже выполненным контрольным опытом; 2 — замена индекса "
        "с выделением границы; 3 — доказательство зависимостей нескольких операторов; "
        "4 — сложные границы, управление или семантика floating point; "
        "5 — специальный параллельный алгоритм или настоящая рекуррентность. "
        "Это экспертная оценка, а не измеренная вероятность успеха или ускорение. "
        "Внутри одной ступени сначала показаны более частые случаи.",
        "",
        *table(ease, "ease"),
        "",
        "Первый практический кандидат — `s1113`: разделение исходного цикла "
        "на два участка уже проверено отдельным контрольным опытом, в котором "
        "GCC и Clang сообщили о векторизации, а для каждого компилятора прошли "
        "576 точных сравнений массивов. Это **ещё не зарегистрированный автоматический шаблон** и "
        "не измеренное ускорение. Для `s293` нужна отдельная проверка граничной "
        "итерации и поведения при чтении `a[0]`.",
        "",
        "## Что именно написали компиляторы",
        "",
        "Фразы ниже взяты из исходных сообщений **внутри выбранных 41 циклов**; "
        "один цикл может дать несколько фраз. Это не распределение причин.",
        "",
        "| Буквальная фраза / краткое обозначение | Циклов |",
        "|---|---:|",
        f"| Clang: value could not be identified as reduction | {data['diagnostic_phrase_counts_overlapping']['clang_unidentified_reduction']} |",
        f"| Clang: unsafe dependent memory operations | {data['diagnostic_phrase_counts_overlapping']['clang_unsafe_dependent_memory']} |",
        f"| GCC: no vectype for stmt | {data['diagnostic_phrase_counts_overlapping']['gcc_no_vectype']} |",
        f"| GCC: complicated access pattern | {data['diagnostic_phrase_counts_overlapping']['gcc_complicated_access']} |",
        f"| Clang: unknown array bounds | {data['diagnostic_phrase_counts_overlapping']['clang_unknown_array_bounds']} |",
        f"| Clang: unknown trip count | {data['diagnostic_phrase_counts_overlapping']['clang_unknown_trip_count']} |",
        f"| Clang: switch | {data['diagnostic_phrase_counts_overlapping']['clang_switch']} |",
        f"| GCC: control flow | {data['diagnostic_phrase_counts_overlapping']['gcc_control_flow']} |",
        "",
        "Например, `s291` и `s292` попали в строку Clang про reduction, "
        "но исходник переносит значения индексов `im1` и `im2` между итерациями. "
        "А `s318` попал в старую структурную категорию вызовов, хотя выбранный "
        "цикл включает поиск максимума и `goto`. Поэтому рейтинг пересмотрен "
        "по исходному коду, а не составлен из слов диагностик.",
        "",
        "## Файлы и воспроизведение",
        "",
        "- `compiler_reports_v3/` — четыре полных исходных лога GCC/Clang.",
        "- `compiler_reports_v3.json` — привязанные к 300 циклам сообщения, "
        "флаги, версии компиляторов, SHA-256 файлов.",
        "- `issue_cases_v3.csv` — 41 строка с исходником, статусами и сообщениями.",
        "- `issue_rankings_v3.json` — оба рейтинга и машинные условия включения.",
        "- `collect_compiler_reports_v3.py` и `build_issue_rankings_v3.py` — "
        "сбор и построение рейтингов. Сначала выполнить сбор в контейнере "
        "проекта, затем `py -3 -m eval.tsvc2.build_issue_rankings_v3`.",
    ]
    REPORT_OUT.write_text("\n".join(notes) + "\n", encoding="utf-8")


if __name__ == "__main__":
    data = build()
    print(json.dumps({"population": data["population"],
                      "families": len(data["by_count"]),
                      "diagnostic_phrase_counts_overlapping": data["diagnostic_phrase_counts_overlapping"]},
                     ensure_ascii=False, indent=2))
