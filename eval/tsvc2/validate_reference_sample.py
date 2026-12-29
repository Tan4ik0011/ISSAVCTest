"""Check that the curated TSVC sample matches the pinned compiler profile.

This is an audit of recorded evidence, not a substitute for an independent
second reviewer or a causal experiment on disputed examples.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path


CLASSES = {
    "possible_aliasing",
    "reduction_not_recognized",
    "complex_control_flow",
    "unsupported_call",
    "non_contiguous_access",
}
SPLITS = {"train", "dev", "test"}
DECISIONS = {
    "provisional_positive",
    "confirmed_negative",
    "disputed",
    "out_of_scope",
}
FIELDS = {
    "case_id", "source_sha256", "function", "line", "split",
    "candidate_class", "decision", "compiler", "evidence", "review_note",
}


def validate(sample: Path, profile_path: Path) -> dict:
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    with sample.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        if set(reader.fieldnames or []) != FIELDS:
            raise ValueError("unexpected sample columns")
        rows = list(reader)
    if not rows:
        raise ValueError("empty sample")

    cases = defaultdict(list)
    for case in profile["cases"]:
        cases[(case["function"], case["line"])].append(case)
    ids: set[str] = set()
    function_splits: dict[str, str] = {}
    for row in rows:
        case_id = row["case_id"]
        if case_id in ids:
            raise ValueError(f"duplicate case id: {case_id}")
        ids.add(case_id)
        if row["source_sha256"] != profile["source_sha256"]:
            raise ValueError(f"source hash mismatch: {case_id}")
        if row["split"] not in SPLITS or row["decision"] not in DECISIONS:
            raise ValueError(f"invalid split or decision: {case_id}")
        if row["candidate_class"] not in CLASSES | {"none"}:
            raise ValueError(f"invalid class: {case_id}")
        if not row["review_note"].strip():
            raise ValueError(f"missing explanation: {case_id}")
        function = row["function"]
        if function in function_splits and function_splits[function] != row["split"]:
            raise ValueError(f"function appears in multiple splits: {function}")
        function_splits[function] = row["split"]
        matching = cases[(function, int(row["line"]))]
        if len(matching) != 1:
            raise ValueError(f"expected one loop in profile: {case_id}")
        case = matching[0]
        remarks = case["compiler_remarks"]
        if row["decision"] == "provisional_positive":
            if row["candidate_class"] == "none" or row["compiler"] not in {"GCC", "Clang"}:
                raise ValueError(f"positive lacks a specific compiler/class: {case_id}")
            if row["compiler"] in case["vectorized_by"]:
                raise ValueError(f"diagnosing compiler vectorized this loop: {case_id}")
            if not any(
                remark["compiler"] == row["compiler"]
                and remark["kind"] == "not_vectorized"
                and remark["blocker_code"] == row["candidate_class"]
                for remark in remarks
            ):
                raise ValueError(f"no supporting compiler remark: {case_id}")
        if row["decision"] == "confirmed_negative":
            if set(case["vectorized_by"]) != {"GCC", "Clang"}:
                raise ValueError(f"negative is not vectorized by both: {case_id}")

    by_split = {
        split: dict(sorted(Counter(row["decision"] for row in rows
                                   if row["split"] == split).items()))
        for split in ("train", "dev", "test")
    }
    provisional = Counter(
        row["candidate_class"] for row in rows
        if row["decision"] == "provisional_positive"
    )
    return {
        "source_sha256": profile["source_sha256"],
        "sample_size": len(rows),
        "functions": len(function_splits),
        "by_split": by_split,
        "provisional_positive_by_class": dict(sorted(provisional.items())),
        "classes_without_confirmed_positive": sorted(CLASSES - provisional.keys()),
        "independently_adjudicated_gold_cases": 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--sample", type=Path,
        default=Path("eval/tsvc2/reference_sample_v1.csv"),
    )
    parser.add_argument("--profile", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(validate(args.sample, args.profile), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
