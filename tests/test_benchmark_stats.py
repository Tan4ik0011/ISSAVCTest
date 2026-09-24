from __future__ import annotations

import pytest

from Backend.benchmark_stats import (
    conservative_benchmark_speedup,
    median_confidence_interval,
    strict_benchmark_decision,
    summarize_paired_timings,
)


def _result(
    *,
    gcc: float = 1.20,
    clang: float = 1.15,
    cv: float = 0.03,
    ci_low: float = 1.08,
    samples: int = 15,
) -> dict[str, object]:
    return {
        "success": True,
        "validation_passed": True,
        "results": [
            {
                "config": compiler,
                "valid": True,
                "speedup": speedup,
                "sample_count": samples,
                "speedup_cv": cv,
                "speedup_ci_low": ci_low,
                "speedup_ci_high": max(speedup, ci_low) + 0.08,
            }
            for compiler, speedup in (("GCC -O3", gcc), ("Clang -O3", clang))
        ],
    }


def test_paired_summary_reports_median_cv_and_distribution_free_ci() -> None:
    original = [120.0, 118.0, 121.0, 119.0, 122.0] * 3
    optimized = [100.0, 100.0, 100.0, 100.0, 100.0] * 3

    summary = summarize_paired_timings(original, optimized)

    assert summary["sample_count"] == 15
    assert summary["speedup"] == 1.2
    assert 0 < summary["speedup_cv"] < 0.02
    assert summary["speedup_ci_low"] <= summary["speedup"]
    assert summary["speedup_ci_high"] >= summary["speedup"]
    assert summary["actual_confidence"] >= 0.95
    assert len(summary["speedup_samples"]) == 15


def test_median_confidence_interval_rejects_invalid_samples() -> None:
    with pytest.raises(ValueError, match="positive finite"):
        median_confidence_interval([1.0, 0.0, 1.2])


def test_strict_selection_requires_both_compilers() -> None:
    payload = _result()
    payload["results"] = payload["results"][:1]

    accepted, reason = strict_benchmark_decision(payload, min_speedup=1.0)

    assert accepted is False
    assert reason == "missing_compiler:Clang -O3"


@pytest.mark.parametrize(
    ("changes", "reason_prefix"),
    [
        ({"samples": 9}, "insufficient_samples:"),
        ({"cv": 0.11}, "unstable_cv:"),
        ({"ci_low": 1.0}, "no_confident_gain:"),
    ],
)
def test_strict_selection_rejects_weak_statistics(changes, reason_prefix) -> None:
    accepted, reason = strict_benchmark_decision(
        _result(**changes), min_speedup=1.0
    )

    assert accepted is False
    assert reason.startswith(reason_prefix)


def test_strict_selection_accepts_stable_gain_and_uses_worst_compiler() -> None:
    payload = _result(gcc=1.22, clang=1.14)

    accepted, reason = strict_benchmark_decision(payload, min_speedup=1.0)

    assert accepted is True
    assert reason == "selected_strict"
    assert conservative_benchmark_speedup(payload) == 1.14


def test_strict_selection_requires_both_alias_guard_paths() -> None:
    payload = _result()
    payload["alias_guard"] = {
        "required": True,
        "range_proof": True,
        "fast_path_verified": True,
        "fallback_path_verified": False,
    }

    accepted, reason = strict_benchmark_decision(payload, min_speedup=1.0)

    assert accepted is False
    assert reason == "alias_paths_unverified"


def test_strict_selection_accepts_fully_verified_alias_guard() -> None:
    payload = _result()
    payload["alias_guard"] = {
        "required": True,
        "range_proof": True,
        "fast_path_verified": True,
        "fallback_path_verified": True,
    }

    assert strict_benchmark_decision(payload, min_speedup=1.0) == (
        True,
        "selected_strict",
    )


def test_strict_selection_requires_observed_branch_paths():
    payload = _result()
    payload["branch_coverage"] = {"required": True, "verified": False}
    assert strict_benchmark_decision(payload, min_speedup=1.0) == (False, "branch_paths_unverified")
    payload["branch_coverage"]["verified"] = True
    assert strict_benchmark_decision(payload, min_speedup=1.0)[0]
