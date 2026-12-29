import math

from Backend.cost_diagnosis import diagnose


def test_data_movement_does_not_count_as_existing_compute():
    baseline = {
        "compiler_feedback": {
            "packed_data_operation_count": 4,
            "packed_compute_operation_count": 0,
        }
    }
    report = {
        "success": True,
        "validation_passed": True,
        "compiler_feedback": {
            "packed_data_operation_count": 6,
            "packed_compute_operation_count": 2,
        },
    }
    result = diagnose(baseline, report)
    assert result["public_verified"]
    assert "new_packed_compute" in result["labels"]
    assert result["hardware_bottleneck"] == "unknown"


def test_reports_per_compiler_uncertainty_without_manufacturing_speed():
    report = {
        "success": True,
        "validation_passed": True,
        "results": [
            {
                "config": "GCC -O3",
                "valid": True,
                "speedup": 1.01,
                "speedup_ci_low": 0.98,
                "speedup_ci_high": 1.04,
                "speedup_cv": 0.04,
            },
            {
                "config": "Clang -O3",
                "valid": True,
                "speedup": 0.8,
                "speedup_ci_low": 0.75,
                "speedup_ci_high": 0.85,
                "speedup_cv": 0.02,
            },
        ],
    }
    result = diagnose({}, report)
    assert result["measurements"][0]["status"] == "uncertain"
    assert result["measurements"][1]["status"] == "no_gain"
    assert "confirmed_speed" not in result


def test_unknown_and_nonfinite_evidence_stays_unknown():
    result = diagnose(
        {},
        {
            "success": True,
            "validation_passed": False,
            "compiler_feedback": {
                "packed_compute_operation_count": True,
                "packed_data_operation_count": -1,
            },
            "results": [
                {
                    "config": "GCC -O3",
                    "valid": True,
                    "speedup": math.inf,
                    "speedup_cv": math.nan,
                }
            ],
        },
    )
    assert not result["public_verified"]
    assert result["candidate"]["packed_compute_operations"] is None
    assert result["candidate"]["packed_data_operations"] is None
    assert result["measurements"][0]["status"] == "unverified"
