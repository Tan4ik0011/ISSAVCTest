import csv
import json

import pytest

from eval.tsvc2.validate_reference_sample import FIELDS, validate


def _fixture(tmp_path, rows):
    profile = {
        "source_sha256": "a" * 64,
        "cases": [
            {
                "function": "s1", "line": 10, "vectorized_by": [],
                "compiler_remarks": [{
                    "compiler": "Clang", "kind": "not_vectorized",
                    "blocker_code": "reduction_not_recognized",
                }],
            },
            {
                "function": "s2", "line": 20,
                "vectorized_by": ["GCC", "Clang"],
                "compiler_remarks": [],
            },
        ],
    }
    profile_path = tmp_path / "profile.json"
    profile_path.write_text(json.dumps(profile), encoding="utf-8")
    sample_path = tmp_path / "sample.csv"
    with sample_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=sorted(FIELDS))
        writer.writeheader()
        writer.writerows(rows)
    return sample_path, profile_path


def _row(function, line, decision, candidate_class, split, compiler):
    return {
        "case_id": function + str(line), "source_sha256": "a" * 64,
        "function": function, "line": str(line), "split": split,
        "candidate_class": candidate_class, "decision": decision,
        "compiler": compiler, "evidence": "compiler_remark",
        "review_note": "Reviewed source and diagnostic.",
    }


def test_valid_sample_reports_missing_classes(tmp_path):
    rows = [
        _row("s1", 10, "provisional_positive", "reduction_not_recognized", "train", "Clang"),
        _row("s2", 20, "confirmed_negative", "none", "test", "both"),
    ]
    sample, profile = _fixture(tmp_path, rows)
    summary = validate(sample, profile)
    assert summary["sample_size"] == 2
    assert summary["independently_adjudicated_gold_cases"] == 0
    assert "possible_aliasing" in summary["classes_without_confirmed_positive"]


def test_positive_requires_matching_compiler_evidence(tmp_path):
    rows = [_row("s1", 10, "provisional_positive", "unsupported_call", "train", "Clang")]
    sample, profile = _fixture(tmp_path, rows)
    with pytest.raises(ValueError, match="no supporting compiler remark"):
        validate(sample, profile)


def test_same_function_cannot_cross_splits(tmp_path):
    rows = [
        _row("s1", 10, "disputed", "reduction_not_recognized", "train", "Clang"),
        _row("s1", 10, "disputed", "reduction_not_recognized", "test", "Clang"),
    ]
    rows[1]["case_id"] = "another-id"
    sample, profile = _fixture(tmp_path, rows)
    with pytest.raises(ValueError, match="multiple splits"):
        validate(sample, profile)


def test_negative_requires_both_compilers_vectorizing(tmp_path):
    rows = [_row("s1", 10, "confirmed_negative", "none", "dev", "both")]
    sample, profile = _fixture(tmp_path, rows)
    with pytest.raises(ValueError, match="not vectorized by both"):
        validate(sample, profile)
