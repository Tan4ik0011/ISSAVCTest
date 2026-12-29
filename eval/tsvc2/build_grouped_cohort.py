"""Partition every pinned TSVC 2 loop and select an unbiased two-compiler cohort.

Groups describe source structure, not proven causes or safe transformations.
The evaluation cohort includes every computational loop with an explicit
loop-scoped missed-vectorization remark from both GCC and Clang.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from Backend.analyzer import setup_clang
from Backend.ast.extractor import LoopIRExtractor


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "work" / "tsvc2-source" / "src" / "tsvc.c"
PROFILE = ROOT / "work" / "tsvc2-profile-fiveclass-20260927.json"
REFERENCE = ROOT / "eval" / "tsvc2" / "reference_sample_v1.csv"
ALL_OUTPUT = ROOT / "eval" / "tsvc2" / "all_loops_grouped_v2.csv"
COHORT_OUTPUT = ROOT / "eval" / "tsvc2" / "evaluation_cohort_v2.csv"
SUMMARY_OUTPUT = ROOT / "eval" / "tsvc2" / "grouped_cohort_v2.json"

GROUPS = {
    "H00_driver": "Outer repetition and measurement loops; never a direct vectorization target",
    "G01_fixed_element": "Write a[i] while reading a fixed element of the same array",
    "G02_reduction": "Scalar reduction candidate, including conditional reductions",
    "G03_branch": "Branching without a detected reduction or recurrence",
    "G04_call": "Function call within a computational loop",
    "G05_recurrence": "Detected loop-carried recurrence",
    "G06_nested": "Nested computational loop requiring joint dependence review",
    "G07_mixed_recurrence_branch": "Recurrence combined with branching",
    "G08_indirect": "Indirect or non-affine indexing",
    "G09_stride": "Strided access or non-unit iteration step",
    "G10_switch": "Switch-based control flow",
    "G90_unclassified": "No listed structural marker; requires source-level diagnosis",
}

FIELDS = (
    "case_id", "function", "line", "loop_id", "induction", "role", "group",
    "static_labels", "calls", "nested", "fixed_element_arrays", "gcc_status",
    "clang_status", "evaluation_role", "split", "reference_v1", "review_state",
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _compiler_status(case: dict, compiler: str) -> str:
    remarks = [item["kind"] for item in case["compiler_remarks"]
               if item["compiler"] == compiler]
    if "vectorized" in remarks:
        return "vectorized"
    if "not_vectorized" in remarks:
        return "missed"
    return "no_scoped_remark"


def _fixed_element_arrays(loop) -> list[str]:
    induction = re.escape(loop.induction_var)
    text = loop.source_text
    writes = {match.group(1) for match in re.finditer(
        rf"\b([A-Za-z_]\w*)\s*\[\s*{induction}\s*\]\s*(?:[+*/%-]?=)", text)}
    fixed = {match.group(1) for match in re.finditer(
        r"\b([A-Za-z_]\w*)\s*\[\s*(?:0|1|LEN_1D\s*/\s*2)\s*\]", text)}
    return sorted(writes & fixed)


def _group(loop, labels: set[str], fixed: list[str]) -> str:
    if loop.induction_var == "nl":
        return "H00_driver"
    if loop.function_calls:
        return "G04_call"
    if fixed:
        return "G01_fixed_element"
    if re.search(r"\bswitch\s*\(", loop.source_text):
        return "G10_switch"
    if loop.nested:
        return "G06_nested"
    if "complex_indexing" in labels:
        return "G08_indirect"
    if "recurrence" in labels and "branching" in labels:
        return "G07_mixed_recurrence_branch"
    if "recurrence" in labels:
        return "G05_recurrence"
    if "reduction" in labels:
        return "G02_reduction"
    if "branching" in labels:
        return "G03_branch"
    if "stride" in labels:
        return "G09_stride"
    return "G90_unclassified"


def _evaluation_role(row: dict) -> str:
    if row["role"] == "driver":
        return "excluded_driver"
    gcc, clang = row["gcc_status"], row["clang_status"]
    if gcc == clang == "missed":
        return "target_both_explicit_miss"
    if gcc == clang == "vectorized":
        return "control_both_vectorized"
    if "vectorized" in {gcc, clang}:
        return "compiler_disagreement_or_partial_report"
    return "unresolved_without_two_explicit_misses"


def _assign_splits(rows: list[dict], pinned_splits: dict[str, str]) -> None:
    by_group: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        if row["evaluation_role"] == "target_both_explicit_miss":
            by_group[row["group"]].append(row)
    function_splits = dict(pinned_splits)
    for group in sorted(by_group):
        cases = sorted(by_group[group], key=lambda row: hashlib.sha256(
            f"tsvc2-cohort-v2:{row['function']}".encode()).hexdigest())
        n = len(cases)
        n_test = max(1, round(n * 0.2)) if n >= 2 else 0
        n_dev = max(1, round(n * 0.2)) if n >= 3 else 0
        if n_test + n_dev >= n:
            n_dev = max(0, n - n_test - 1)
        assigned = Counter(function_splits[row["function"]] for row in cases
                           if row["function"] in function_splits)
        for row in cases:
            if row["function"] in function_splits:
                continue
            split = ("test" if assigned["test"] < n_test else
                     "dev" if assigned["dev"] < n_dev else "train")
            function_splits[row["function"]] = split
            assigned[split] += 1
    for row in rows:
        row["split"] = function_splits.get(row["function"], "not_in_target_cohort")


def build() -> tuple[list[dict], dict]:
    profile = json.loads(PROFILE.read_text(encoding="utf-8"))
    source_hash = _sha(SOURCE)
    if profile["source_sha256"] != source_hash or len(profile["cases"]) != 300:
        raise ValueError("TSVC source or pinned profile changed")
    with REFERENCE.open(newline="", encoding="utf-8") as stream:
        reference_rows = list(csv.DictReader(stream))
    reference_ids = {row["case_id"] for row in reference_rows}
    pinned_splits = {row["function"]: row["split"] for row in reference_rows}
    setup_clang()
    parsed = LoopIRExtractor(SOURCE).extract()
    if parsed is None:
        raise RuntimeError("cannot parse TSVC source")
    by_id = {case["loop_id"]: case for case in profile["cases"]}
    rows = []
    for function_name, function in parsed.functions.items():
        if not re.fullmatch(r"s\d+", function_name):
            continue
        for loop in function.loop_map.values():
            case = by_id.get(loop.id)
            if case is None or case["function"] != function_name or case["line"] != loop.line:
                raise ValueError(f"profile/AST mismatch: {function_name}:{loop.line}")
            labels = set(case["static_labels"])
            fixed = _fixed_element_arrays(loop)
            row = {
                "case_id": f"tsvc_{function_name}_{loop.line}",
                "function": function_name, "line": loop.line, "loop_id": loop.id,
                "induction": loop.induction_var,
                "role": "driver" if loop.induction_var == "nl" else "computational",
                "group": _group(loop, labels, fixed),
                "static_labels": "|".join(sorted(labels)),
                "calls": "|".join(sorted(set(loop.function_calls))),
                "nested": bool(loop.nested),
                "fixed_element_arrays": "|".join(fixed),
                "gcc_status": _compiler_status(case, "GCC"),
                "clang_status": _compiler_status(case, "Clang"),
                "reference_v1": f"tsvc_{function_name}_{loop.line}" in reference_ids,
                "review_state": "unreviewed_structural_group",
            }
            row["evaluation_role"] = _evaluation_role(row)
            rows.append(row)
    if len(rows) != 300 or len({row["loop_id"] for row in rows}) != 300:
        raise ValueError("grouping does not cover each pinned loop exactly once")
    _assign_splits(rows, pinned_splits)
    rows.sort(key=lambda row: (row["line"], row["function"]))
    target = [row for row in rows if row["evaluation_role"] == "target_both_explicit_miss"]
    if len(target) != 50 or len({row["function"] for row in target}) != 50:
        raise ValueError("the pinned two-compiler target population changed")
    by_group = Counter(row["group"] for row in rows)
    target_by_group = Counter(row["group"] for row in target)
    summary = {
        "schema_version": 2,
        "source": SOURCE.relative_to(ROOT).as_posix(), "source_sha256": source_hash,
        "profile": PROFILE.relative_to(ROOT).as_posix(), "profile_sha256": _sha(PROFILE),
        "selection_rule": "computational loop with explicit missed remark from GCC and Clang and no vectorized remark at its header",
        "diagnostic_scope": "exact AST loop header line; missing remark remains unresolved",
        "compiler_runs": profile["compiler_runs"],
        "totals": {
            "all_loops": len(rows),
            "driver_loops": sum(row["role"] == "driver" for row in rows),
            "computational_loops": sum(row["role"] == "computational" for row in rows),
            "target_loops": len(target),
            "target_functions": len({row["function"] for row in target}),
            "by_evaluation_role": dict(sorted(Counter(row["evaluation_role"] for row in rows).items())),
            "target_splits": dict(sorted(Counter(row["split"] for row in target).items())),
        },
        "groups": [{"group": group, "description": description,
                    "all_loops": by_group[group], "target_loops": target_by_group[group],
                    "target_examples": [row["case_id"] for row in target if row["group"] == group][:6]}
                   for group, description in GROUPS.items()],
        "review_policy": "group and class labels are screening hypotheses, not gold causes or transformation safety proofs",
    }
    return rows, summary


def _write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    rows, summary = build()
    _write_csv(ALL_OUTPUT, rows)
    _write_csv(COHORT_OUTPUT, [row for row in rows
                               if row["evaluation_role"] == "target_both_explicit_miss"])
    SUMMARY_OUTPUT.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                              encoding="utf-8")
    print(json.dumps({"totals": summary["totals"], "groups": summary["groups"]},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
