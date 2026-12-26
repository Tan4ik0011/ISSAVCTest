"""Bounded public compiler/timing facts; static counts are not runtime costs."""

from __future__ import annotations

import math
import re


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return value if math.isfinite(value) and value >= 0 else None
    except OverflowError:
        return None


def _compiler(report):
    feedback = report.get("compiler_feedback") or {}
    if not isinstance(feedback, dict):
        feedback = {}
    examples = feedback.get("assembly_examples") or []
    if not isinstance(examples, list):
        examples = []
    shuffle = any(
        re.search(r"\b(?:v?shuf|v?perm|v?unpck|v?pack)", str(line))
        for line in examples[:24]
    )
    gather = any("gather" in str(line) for line in examples[:24])
    return {
        "packed_data_operations": _number(feedback.get("packed_data_operation_count")),
        "packed_compute_operations": _number(
            feedback.get("packed_compute_operation_count")
        ),
        "shuffle_or_gather_observed": shuffle or gather,
        "scope": "Static instructions in the inspected GCC function; "
        "runtime path and bandwidth unknown.",
    }


def diagnose(baseline, report):
    """Use public verification only, never closed qualification or invented gain."""
    baseline = baseline if isinstance(baseline, dict) else {}
    report = report if isinstance(report, dict) else {}
    before, after = _compiler(baseline), _compiler(report)
    labels = []
    verified = report.get("success") is True and report.get("validation_passed") is True
    if (
        before["packed_compute_operations"] is not None
        and before["packed_compute_operations"] > 0
    ):
        labels.append("baseline_packed_compute")
    if (
        before["packed_compute_operations"] == 0
        and (after["packed_compute_operations"] or 0) > 0
    ):
        labels.append("new_packed_compute")
    if after["shuffle_or_gather_observed"]:
        labels.append("shuffle_or_gather_present")
    if (
        before["packed_data_operations"] is not None
        and after["packed_data_operations"] is not None
        and after["packed_data_operations"] > before["packed_data_operations"]
    ):
        labels.append("more_static_data_operations")
    if not verified:
        labels.append("no_public_verification")
    measurements = []
    rows = report.get("results") or []
    if not isinstance(rows, list):
        rows = []
    for row in rows[:4]:
        if not isinstance(row, dict):
            continue
        gain, low, high, cv = (
            _number(row.get(key))
            for key in ("speedup", "speedup_ci_low", "speedup_ci_high", "speedup_cv")
        )
        status = "unknown"
        if not verified or row.get("valid") is not True:
            status = "unverified"
        elif None not in (gain, low, high, cv):
            if cv > 0.10:
                status = "noisy"
            elif low > 1 and gain > 1:
                status = "public_gain"
            elif low <= 1 <= high:
                status = "uncertain"
            else:
                status = "no_gain"
        if status in {"uncertain", "noisy"}:
            labels.append("timing_" + status)
        measurements.append(
            {
                "compiler": str(row.get("config", "unknown"))[:80],
                "status": status,
                "speedup": gain,
                "ci_low": low,
                "ci_high": high,
                "robust_cv": cv,
                "classic_cv": _number(row.get("speedup_cv_classic")),
                "samples": _number(row.get("sample_count")),
                "baseline_us": _number(row.get("original_median_us")),
                "candidate_us": _number(row.get("optimized_median_us")),
            }
        )
    return {
        "version": "public_cost_v1",
        "public_verified": verified,
        "baseline": before,
        "candidate": after,
        "measurements": measurements,
        "labels": list(dict.fromkeys(labels)),
        "hardware_bottleneck": "unknown",
        "scope": "Public facts guide search. Final correctness, used SIMD "
        "and two-series speed remain separate.",
    }
