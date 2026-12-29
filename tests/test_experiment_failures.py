import json
import sqlite3

import pytest

from eval.tsvc151.experiment_failures import (
    analyze,
    archive,
    classify_failure,
    verify_archive,
)


def test_wrong_signature_is_not_an_infrastructure_failure():
    result = classify_failure(
        "candidate",
        {
            "status": "generated_compile_failure",
            "error": (
                "cannot convert __m256 to __mmask8; _mm256_mask_add_ps; avx512vlintrin.h"
            ),
        },
    )
    assert result["category"] == "instruction_error"
    assert result["detail"] == "wrong_signature"
    assert result["owner"] == "model"
    assert "unsupported_extension_indicated" in result["secondary"]


def test_unknown_intrinsic_and_unavailable_target_are_separate_details():
    unknown = classify_failure(
        "candidate",
        {
            "status": "generated_compile_failure",
            "error": "error: _mm256_imaginary_ps was not declared in this scope",
        },
    )
    unavailable = classify_failure(
        "candidate",
        {
            "status": "generated_compile_failure",
            "error": "inlining failed in call: target specific option mismatch",
        },
    )
    assert unknown["detail"] == "undeclared_instruction_or_constant"
    assert unavailable["detail"] == "unsupported_extension"


def test_fragment_compile_failure_reads_real_nested_compiler_diagnostics():
    result = classify_failure(
        "hypothesis",
        {
            "status": "compile_failed",
            "executed": False,
            "reports": [
                {
                    "compile_returncode": 1,
                    "diagnostics": "error: cannot convert __m256 to __mmask8",
                }
            ],
        },
    )
    assert result["category"] == "instruction_error"
    assert result["detail"] == "wrong_signature"
    assert result["owner"] == "model"


def test_unsupported_hypothesis_is_scope_feedback_not_numeric_or_harness_error():
    result = classify_failure(
        "hypothesis",
        {
            "status": "unsupported_hypothesis",
            "executed": False,
            "error": "Only fixed arrays x/y/z/out are supported",
        },
    )
    assert result["category"] == "unsupported_hypothesis"
    assert result["detail"] == "documented_tool_scope"
    assert result["owner"] == "interaction"


def test_plain_nan_mismatch_does_not_prove_dependence_error():
    result = classify_failure(
        "candidate",
        {
            "status": "public_correctness_failed",
            "failure": {
                "counterexample": {
                    "first_buffer": "a",
                    "first_index": "3",
                    "first_expected": "nan",
                    "first_actual": "1",
                }
            },
        },
    )
    assert result["category"] == "numerical_behavior"
    assert result["detail"] == "nan_classification"
    assert result["uncertainty"]
    assert "dependence" not in result["secondary"]


def test_signed_zero_is_supported_by_observed_counterexample():
    result = classify_failure(
        "candidate",
        {
            "status": "public_correctness_failed",
            "failure": {"counterexample": {"first_expected": "-0", "first_actual": "0"}},
        },
    )
    assert result["detail"] == "signed_zero"


def test_policy_rejection_is_not_silently_attributed_to_numeric_bug():
    result = classify_failure(
        "candidate",
        {
            "status": "policy_rejected",
            "error": "Call not permitted in first version",
        },
    )
    assert result["category"] == "harness_policy"
    assert result["owner"] == "harness_policy"
    assert result["uncertainty"]


def test_simd_request_rejected_by_scalar_tool_records_interaction_gap():
    result = classify_failure(
        "hypothesis",
        {
            "status": "invalid_tool_request",
            "error": "Only x, y and documented std math calls are allowed",
        },
        model_action={"action": "hypothesis", "original": "_mm256_and_ps(mask,prod)"},
    )
    assert result["category"] == "invalid_tool_request"
    assert result["detail"] == "simd_outside_scalar_tool_scope"
    assert result["owner"] == "interaction"


def test_budget_is_not_counted_as_invalid_instruction():
    result = classify_failure(
        "invalid",
        {
            "status": "invalid_action",
            "error": "Candidate budget exhausted",
        },
    )
    assert result["category"] == "budget_exhausted"
    assert result["owner"] == "budget"


def test_counterexample_is_tool_success_not_candidate_failure():
    result = classify_failure("hypothesis", {"status": "counterexample", "proof": False})
    assert result["category"] == "successful_action"
    assert result["detail"] == "hypothesis_disproved"


def test_correct_without_gain_and_manual_review_are_separate():
    correct = {"public_passed": True, "closed_passed": True, "accepted": False}
    no_gain = classify_failure(
        "candidate",
        {
            **correct,
            "status": "verified_no_confirmed_gain",
            "semantic_certificate": True,
            "speed": {"status": "not_confirmed"},
        },
    )
    manual = classify_failure(
        "candidate",
        {
            **correct,
            "status": "pending_manual_review",
            "speed": {"status": "confirmed"},
        },
    )
    assert no_gain["category"] == "correct_without_acceleration"
    assert manual["category"] == "manual_review"


def make_run(tmp_path):
    root = tmp_path / "run"
    arm = root / "s271" / "C"
    arm.mkdir(parents=True)
    (root / "state.json").write_text(json.dumps({"status": "stopped"}))
    (root / "campaign.json").write_text(
        json.dumps(
            {
                "cohort": ["s271"],
                "tasks": [{"case": "s271", "mode": "C"}],
            }
        )
    )
    (arm / "state.json").write_text(json.dumps({"status": "finished", "seconds": 2}))
    (arm / "results.json").write_text(
        json.dumps(
            [
                {
                    "turn": 0,
                    "action": "invalid",
                    "result": {
                        "status": "invalid_action",
                        "error": "Candidate budget exhausted",
                    },
                }
            ]
        )
    )
    with sqlite3.connect(arm / "calls.sqlite3") as db:
        db.execute(
            "CREATE TABLE calls (stage TEXT, status TEXT, response TEXT, seconds REAL)"
        )
        db.execute(
            "INSERT INTO calls VALUES (?,?,?,?)",
            (
                "turn-000",
                "success",
                json.dumps(
                    {
                        "usage": {"total_tokens": 12},
                        "choices": [
                            {"message": {"content": '{"action":"candidate","code":"..."}'}}
                        ],
                    }
                ),
                0.1,
            ),
        )
    return root


def test_analysis_keeps_call_cost_and_action_evidence(tmp_path):
    root = make_run(tmp_path)
    report = analyze(root)
    assert report["totals"]["model_calls"] == 1
    assert report["totals"]["tokens"] == 12
    assert report["records"][0]["model_action"]["action"] == "candidate"
    assert report["records"][0]["evidence"]
    assert report["failure_counts"]["budget_exhausted"] == 1


def test_archive_detects_changed_or_missing_frozen_artifacts(tmp_path):
    root = make_run(tmp_path)
    output = tmp_path / "analysis"
    archive(root, output)
    verify_archive(output / "archive-manifest.json")
    (root / "s271/C/results.json").unlink()
    with pytest.raises(ValueError, match="missing or changed"):
        verify_archive(output / "archive-manifest.json")


def test_refuse_to_archive_running_comparison(tmp_path):
    root = make_run(tmp_path)
    (root / "state.json").write_text('{"status":"running"}')
    with pytest.raises(ValueError, match="stopped"):
        archive(root, tmp_path / "analysis")
