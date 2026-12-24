"""Robust, dependency-free statistics for ISSAVCT performance measurements."""

from __future__ import annotations

import math
from statistics import fmean, median, stdev
from typing import Any, Iterable, Sequence


REQUIRED_COMPILERS = ("GCC -O3", "Clang -O3")
DEFAULT_PERFORMANCE_SAMPLES = 15
DEFAULT_MAX_SPEEDUP_CV = 0.10


def summarize_paired_timings(
    original_samples: Sequence[float],
    optimized_samples: Sequence[float],
    *,
    confidence: float = 0.95,
) -> dict[str, object]:
    """Summarize paired timings without assuming a normal distribution."""
    if len(original_samples) != len(optimized_samples) or not original_samples:
        raise ValueError("paired benchmark samples must be non-empty and equal in size")
    original = [_positive_finite(value) for value in original_samples]
    optimized = [_positive_finite(value) for value in optimized_samples]
    speedups = [left / right for left, right in zip(original, optimized)]
    average = fmean(speedups)
    classic_cv = (
        stdev(speedups) / average if len(speedups) > 1 and average > 0 else 0.0
    )
    speedup_median = median(speedups)
    median_absolute_deviation = median(
        abs(value - speedup_median) for value in speedups
    )
    # A robust CV keeps an isolated scheduler/interrupt outlier from deciding
    # selection while still rejecting consistently noisy measurements.
    robust_cv = (
        1.4826 * median_absolute_deviation / speedup_median
        if speedup_median > 0
        else 0.0
    )
    ci_low, ci_high, actual_confidence = median_confidence_interval(
        speedups, confidence=confidence
    )
    return {
        "sample_count": len(speedups),
        "original_median_us": _rounded(median(original)),
        "optimized_median_us": _rounded(median(optimized)),
        "speedup": _rounded(speedup_median),
        "speedup_cv": _rounded(robust_cv),
        "speedup_cv_classic": _rounded(classic_cv),
        "speedup_ci_low": _rounded(ci_low),
        "speedup_ci_high": _rounded(ci_high),
        "confidence_level": confidence,
        "actual_confidence": _rounded(actual_confidence),
        "original_samples_us": [_rounded(value) for value in original],
        "optimized_samples_us": [_rounded(value) for value in optimized],
        "speedup_samples": [_rounded(value) for value in speedups],
    }


def median_confidence_interval(
    values: Sequence[float], *, confidence: float = 0.95
) -> tuple[float, float, float]:
    """Return a conservative distribution-free confidence interval for a median.

    The bounds are binomial order statistics.  The returned third value is the
    actual coverage. For small samples even the full range can fall short
    of the requested confidence.
    """
    if not 0.0 < confidence < 1.0:
        raise ValueError("confidence must be between zero and one")
    ordered = sorted(_positive_finite(value) for value in values)
    if not ordered:
        raise ValueError("confidence interval requires at least one value")
    count = len(ordered)
    selected_k = 1
    # The full range misses the median when all observations lie on one side.
    selected_coverage = 1.0 - 2.0 ** (1 - count)
    for k in range(1, (count + 1) // 2 + 1):
        tail = sum(math.comb(count, index) for index in range(k)) / (2 ** count)
        coverage = max(0.0, 1.0 - 2.0 * tail)
        if coverage + 1e-12 < confidence:
            break
        selected_k = k
        selected_coverage = coverage
    lower = ordered[selected_k - 1]
    upper = ordered[count - selected_k]
    return lower, upper, selected_coverage


def strict_benchmark_decision(
    benchmark_result: dict[str, object] | None,
    *,
    min_speedup: float,
    max_cv: float = DEFAULT_MAX_SPEEDUP_CV,
    min_samples: int = DEFAULT_PERFORMANCE_SAMPLES,
    required_compilers: Sequence[str] = REQUIRED_COMPILERS,
) -> tuple[bool, str]:
    """Apply the single strict selection policy used by eval and production."""
    if not benchmark_result or benchmark_result.get("success") is not True:
        return False, "benchmark_failed"
    if benchmark_result.get("validation_passed") is not True:
        return False, "verification_failed"
    branch_coverage = benchmark_result.get("branch_coverage")
    if isinstance(branch_coverage, dict) and branch_coverage.get("required"):
        if branch_coverage.get("verified") is not True:
            return False, "branch_paths_unverified"
    alias_guard = benchmark_result.get("alias_guard")
    if isinstance(alias_guard, dict) and alias_guard.get("required"):
        if not alias_guard.get("range_proof"):
            return False, "alias_range_unproven"
        if not (
            alias_guard.get("fast_path_verified")
            and alias_guard.get("fallback_path_verified")
        ):
            return False, "alias_paths_unverified"
    rows = {
        str(item.get("config")): item
        for item in _result_rows(benchmark_result)
        if item.get("valid") is True
    }
    threshold = max(1.0, float(min_speedup))
    for compiler in required_compilers:
        row = rows.get(compiler)
        if row is None:
            return False, f"missing_compiler:{compiler}"
        sample_count = _non_bool_int(row.get("sample_count"))
        if sample_count is None or sample_count < min_samples:
            return False, f"insufficient_samples:{compiler}"
        speedup = _number(row.get("speedup"))
        cv = _number(row.get("speedup_cv"))
        ci_low = _number(row.get("speedup_ci_low"))
        if speedup is None or cv is None or ci_low is None:
            return False, f"missing_statistics:{compiler}"
        if cv < 0 or cv > max_cv:
            return False, f"unstable_cv:{compiler}"
        if speedup <= threshold or ci_low <= threshold:
            return False, f"no_confident_gain:{compiler}"
    return True, "selected_strict"


def conservative_benchmark_speedup(
    benchmark_result: dict[str, object] | None,
    *,
    required_compilers: Sequence[str] = REQUIRED_COMPILERS,
) -> float | None:
    """Return the worst compiler median when both required compilers are present."""
    rows = list(_result_rows(benchmark_result))
    by_compiler = {
        str(item.get("config")): _number(item.get("speedup"))
        for item in rows
        if item.get("valid") is True
    }
    required = [by_compiler.get(name) for name in required_compilers]
    if all(value is not None for value in required):
        return min(float(value) for value in required if value is not None)
    legacy = [
        value for value in by_compiler.values()
        if value is not None and value > 0
    ]
    return float(median(legacy)) if legacy else None


def select_strict_candidate(
    suggestions: Sequence[Any],
    *,
    verified_status: Any,
    min_speedup: float,
    max_cv: float = DEFAULT_MAX_SPEEDUP_CV,
    min_samples: int = DEFAULT_PERFORMANCE_SAMPLES,
) -> int | None:
    eligible: list[int] = []
    for index, suggestion in enumerate(suggestions):
        if getattr(suggestion, "verification_status", None) is not verified_status:
            continue
        accepted, _ = strict_benchmark_decision(
            getattr(suggestion, "benchmark_result", None),
            min_speedup=min_speedup,
            max_cv=max_cv,
            min_samples=min_samples,
        )
        if accepted:
            eligible.append(index)
    return max(
        eligible,
        key=lambda index: conservative_benchmark_speedup(
            getattr(suggestions[index], "benchmark_result", None)
        ) or 0.0,
        default=None,
    )


def _result_rows(payload: dict[str, object] | None) -> Iterable[dict[str, Any]]:
    if not payload:
        return ()
    rows = payload.get("results", [])
    if not isinstance(rows, list):
        return ()
    return (item for item in rows if isinstance(item, dict))


def _positive_finite(value: float) -> float:
    numeric = float(value)
    if not math.isfinite(numeric) or numeric <= 0:
        raise ValueError("benchmark samples must be positive finite numbers")
    return numeric


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    numeric = float(value)
    return numeric if math.isfinite(numeric) else None


def _non_bool_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _rounded(value: float) -> float:
    return round(float(value), 6)
