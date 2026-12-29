"""Compare complete pytest logs without inferring causality from count changes."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "eval" / "expression_study" / "results_rev3_summary"
BASELINE = OUTPUT / "pytest_baseline_6998a907.txt"
CURRENT = OUTPUT / "pytest_current_rev3.txt"
COUNT_RE = re.compile(r"(\d+)\s+(failed|passed|skipped|warnings?|errors?)\b")
DURATION_RE = re.compile(r"\bin\s+(\d+(?:\.\d+)?)s\b")


def parse_log(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    failures = []
    for line in text.splitlines():
        if not line.startswith("FAILED "):
            continue
        payload = line[len("FAILED ") :]
        nodeid = payload.rsplit(" - ", 1)[0].strip()
        if nodeid not in failures:
            failures.append(nodeid)
    summary_line = next(
        (
            line
            for line in reversed(text.splitlines())
            if "passed" in line and " in " in line and COUNT_RE.search(line)
        ),
        None,
    )
    if summary_line is None:
        raise ValueError(f"pytest summary not found: {path}")
    counts = dict.fromkeys(("failed", "passed", "skipped", "warnings", "errors"), 0)
    for value, name in COUNT_RE.findall(summary_line):
        counts["warnings" if name == "warning" else name] = int(value)
    duration = DURATION_RE.search(summary_line)
    if len(failures) != counts["failed"]:
        raise ValueError(
            f"failed node IDs ({len(failures)}) != summary ({counts['failed']}): {path}"
        )
    return {
        "path": str(path.relative_to(ROOT)),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "counts": counts,
        "duration_seconds": float(duration.group(1)) if duration else None,
        "summary": summary_line,
        "failures": failures,
    }


def markdown(report: dict) -> str:
    lines = [
        "# Сравнение полного pytest: baseline 6998a907 и rev3",
        "",
        "Сравниваются фактические node ID из short test summary. `current_only` — это "
        "set difference, а не автоматически доказанная причинная регрессия. "
        "`baseline_only` не называется исправленным дефектом, поскольку набор тестов "
        "изменился.",
        "",
        "| Run | Failed | Passed | Skipped | Warnings | Errors | Duration, s |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for key in ("baseline", "current"):
        item = report[key]
        counts = item["counts"]
        lines.append(
            f"| {key} | {counts['failed']} | {counts['passed']} | {counts['skipped']} "
            f"| {counts['warnings']} | {counts['errors']} | {item['duration_seconds']} |"
        )
    lines.extend(
        [
            "",
            f"Полный pytest **не является зелёным**: current failures = "
            f"{report['current']['counts']['failed']}.",
            "",
            "Current-only `test_hpc_split_has_no_family_or_source_revision_leakage` "
            "падает с "
            "`KeyError: source_schedule`: тест безусловно обращается к полю, которого нет "
            "в части fail-closed сертификатов rev3. "
            "Семантический код после freeze не менялся; "
            "этот открытый дефект тестового ожидания не скрывается и "
            "не переименовывается в pass.",
            "",
        ]
    )
    for key, title in (
        ("common_failures", "Общие падения"),
        ("introduced_failures", "Только current (set difference)"),
        ("baseline_only_failures", "Только baseline (set difference)"),
    ):
        lines.extend([f"## {title}: {len(report[key])}", ""])
        lines.extend(f"- `{nodeid}`" for nodeid in report[key])
        if not report[key]:
            lines.append("Нет.")
        lines.append("")
    lines.extend(
        [
            "## Итоговая строка current",
            "",
            f"`{report['current']['summary']}`",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    baseline = parse_log(BASELINE)
    current = parse_log(CURRENT)
    baseline_set = set(baseline["failures"])
    current_set = set(current["failures"])
    report = {
        "schema": "isac.pytest-log-comparison.v1",
        "baseline": baseline,
        "current": current,
        "common_failures": sorted(baseline_set & current_set),
        "introduced_failures": sorted(current_set - baseline_set),
        "baseline_only_failures": sorted(baseline_set - current_set),
        "current_failure_assessment": {
            "tests/test_hpc_corpus.py::"
            "test_hpc_split_has_no_family_or_source_revision_leakage": (
                "Current-only set difference. KeyError on certificate['source_schedule']; "
                "the frozen fail-closed certificate can omit this field. "
                "Left open after freeze."
            )
        },
        "interpretation": (
            "Set differences only. Current-only entries are not proven causal regressions; "
            "baseline-only entries are not claimed as fixed bugs because "
            "the test suite changed."
        ),
        "full_suite_green": current["counts"]["failed"] == 0,
    }
    (OUTPUT / "pytest_comparison.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (OUTPUT / "pytest_comparison.md").write_text(
        markdown(report), encoding="utf-8", newline="\n"
    )
    print(
        json.dumps(
            {
                "baseline": baseline["counts"],
                "current": current["counts"],
                "common_failures": report["common_failures"],
                "introduced_failures": report["introduced_failures"],
                "baseline_only_count": len(report["baseline_only_failures"]),
                "full_suite_green": report["full_suite_green"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
