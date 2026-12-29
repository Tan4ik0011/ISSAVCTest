"""Validate the full TSVC 2 grouping and two-compiler evaluation cohort."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / "eval" / "tsvc2"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def validate() -> dict:
    summary = json.loads((DIRECTORY / "grouped_cohort_v2.json").read_text(encoding="utf-8"))
    source = ROOT / summary["source"]
    profile_path = ROOT / summary["profile"]
    if _sha(source) != summary["source_sha256"] or _sha(profile_path) != summary["profile_sha256"]:
        raise ValueError("source or compiler profile changed")
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    if profile["source_sha256"] != summary["source_sha256"]:
        raise ValueError("compiler profile uses another source")
    all_rows = _read_csv(DIRECTORY / "all_loops_grouped_v2.csv")
    cohort = _read_csv(DIRECTORY / "evaluation_cohort_v2.csv")
    if len(all_rows) != 300 or len(cohort) != 50:
        raise ValueError("incorrect complete-loop or evaluation-cohort count")
    by_id = {case["loop_id"]: case for case in profile["cases"]}
    if len(by_id) != 300 or {row["loop_id"] for row in all_rows} != set(by_id):
        raise ValueError("not every pinned AST loop occurs exactly once")
    all_by_case = {row["case_id"]: row for row in all_rows}
    if len(all_by_case) != 300 or len({row["case_id"] for row in cohort}) != 50:
        raise ValueError("duplicate case identifier")
    splits_by_function = defaultdict(set)
    for row in all_rows:
        case = by_id[row["loop_id"]]
        if row["function"] != case["function"] or int(row["line"]) != case["line"]:
            raise ValueError(f"case/profile mismatch: {row['case_id']}")
        for compiler, key in (("GCC", "gcc"), ("Clang", "clang")):
            kinds = {remark["kind"] for remark in case["compiler_remarks"]
                     if remark["compiler"] == compiler}
            expected_status = ("vectorized" if "vectorized" in kinds else
                               "missed" if "not_vectorized" in kinds else "no_scoped_remark")
            if row[f"{key}_status"] != expected_status:
                raise ValueError(f"compiler status/profile mismatch: {row['case_id']}/{compiler}")
        if row["role"] == "driver" and (row["induction"] != "nl" or row["evaluation_role"] != "excluded_driver"):
            raise ValueError(f"invalid repetition-loop role: {row['case_id']}")
        if row["role"] == "computational" and row["induction"] == "nl":
            raise ValueError(f"repetition loop selected as computational: {row['case_id']}")
        if row["split"] != "not_in_target_cohort":
            splits_by_function[row["function"]].add(row["split"])
        selected = row["evaluation_role"] == "target_both_explicit_miss"
        expected = row["role"] == "computational" and all(
            row[f"{name}_status"] == "missed" for name in ("gcc", "clang"))
        if selected != expected:
            raise ValueError(f"incorrect selection: {row['case_id']}")
    if any(len(splits) > 1 for splits in splits_by_function.values()):
        raise ValueError("one function crosses data splits")
    if {row["case_id"] for row in cohort} != {
        row["case_id"] for row in all_rows
        if row["evaluation_role"] == "target_both_explicit_miss"
    }:
        raise ValueError("cohort CSV differs from the selected full-inventory rows")
    for row in cohort:
        if row != all_by_case[row["case_id"]]:
            raise ValueError(f"cohort row differs from inventory: {row['case_id']}")
    with (DIRECTORY / "reference_sample_v1.csv").open(newline="", encoding="utf-8") as stream:
        old = {row["function"]: row["split"] for row in csv.DictReader(stream)}
    if any(row["split"] != old[row["function"]] for row in all_rows
           if row["function"] in old):
        raise ValueError("previously pinned train/dev/test split changed")
    group_counts = Counter(row["group"] for row in all_rows)
    target_group_counts = Counter(row["group"] for row in cohort)
    if set(group_counts) != {group["group"] for group in summary["groups"]}:
        raise ValueError("group catalog differs from grouped inventory")
    for group in summary["groups"]:
        name = group["group"]
        if (group["all_loops"] != group_counts[name]
                or group["target_loops"] != target_group_counts[name]):
            raise ValueError(f"stored group count changed: {name}")
    return summary["totals"]


if __name__ == "__main__":
    print(json.dumps(validate(), ensure_ascii=False, indent=2))
