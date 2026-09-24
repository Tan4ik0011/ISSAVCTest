"""Tests for bandwidth estimation and roofline model."""

from __future__ import annotations

from Backend.bandwidth import (
    RooflineProfile,
    RooflineResult,
    analyze_roofline,
    get_roofline_profile,
    roofline_to_annotation,
    roofline_to_fact,
    estimate_bandwidth,
    bandwidth_to_annotation,
)


# ── Roofline model ────────────────────────────────────────────────────────


def test_roofline_profile_lookup() -> None:
    profile = get_roofline_profile("skylake_avx512")
    assert profile is not None
    assert profile.peak_fp_gflops == 64.0
    assert profile.peak_bw_gbs == 51.2

    profile = get_roofline_profile("zen4_avx512")
    assert profile is not None
    assert profile.peak_fp_gflops == 96.0

    profile = get_roofline_profile("nvidia_a100")
    assert profile is not None
    assert profile.name == "NVIDIA A100"

    # Unknown profile
    assert get_roofline_profile("unknown_chip") is None


def test_roofline_memory_bound() -> None:
    """Low operational intensity → memory-bound."""
    profile = RooflineProfile(
        name="test",
        peak_fp_gflops=100.0,
        peak_bw_gbs=50.0,
    )
    # 1 FLOP per 8 bytes = 0.125 OI, ridge = 2.0 → memory bound
    result = analyze_roofline(
        flops_per_iter=1,
        bytes_per_iter=8,
        profile=profile,
        loop_id="L1",
    )
    assert result.bound_by == "memory"
    assert result.operational_intensity == 0.12
    assert result.flops_per_iter == 1
    assert result.bytes_per_iter == 8
    assert result.loop_id == "L1"


def test_roofline_compute_bound() -> None:
    """High operational intensity → compute-bound."""
    profile = RooflineProfile(
        name="test",
        peak_fp_gflops=100.0,
        peak_bw_gbs=50.0,
    )
    # 32 FLOP per 1 byte = 32.0 OI, ridge = 2.0 → compute bound
    result = analyze_roofline(
        flops_per_iter=32,
        bytes_per_iter=1,
        profile=profile,
    )
    assert result.bound_by == "compute"
    assert result.operational_intensity == 32.0


def test_roofline_ridge_point() -> None:
    """OI exactly at ridge point → compute-bound (since it's the ceiling)."""
    profile = RooflineProfile(
        name="test",
        peak_fp_gflops=100.0,
        peak_bw_gbs=50.0,
    )
    # OI = 2.0, ridge = 2.0 → exactly at ridge, should be compute-bound
    result = analyze_roofline(
        flops_per_iter=2,
        bytes_per_iter=1,
        profile=profile,
    )
    assert result.bound_by == "compute"
    assert result.predicted_gflops == 100.0  # compute-bound


def test_roofline_zero_bytes() -> None:
    """Zero bytes → unknown bound."""
    profile = RooflineProfile(name="test", peak_fp_gflops=100.0, peak_bw_gbs=50.0)
    result = analyze_roofline(flops_per_iter=1, bytes_per_iter=0, profile=profile)
    assert result.bound_by == "unknown"


def test_roofline_zero_flops() -> None:
    """Zero FLOPs → unknown bound."""
    profile = RooflineProfile(name="test", peak_fp_gflops=100.0, peak_bw_gbs=50.0)
    result = analyze_roofline(flops_per_iter=0, bytes_per_iter=8, profile=profile)
    assert result.bound_by == "unknown"


def test_roofline_to_annotation() -> None:
    profile = RooflineProfile(name="t", peak_fp_gflops=100.0, peak_bw_gbs=50.0)
    result = analyze_roofline(flops_per_iter=1, bytes_per_iter=8, profile=profile)

    annotation = roofline_to_annotation(result)
    assert annotation is not None
    assert "ROOF01" in annotation
    assert "memory" in annotation.lower()
    assert "GFLOPS" in annotation


def test_roofline_to_annotation_unknown() -> None:
    assert roofline_to_annotation(RooflineResult()) is None


def test_roofline_to_fact() -> None:
    profile = RooflineProfile(name="t", peak_fp_gflops=100.0, peak_bw_gbs=50.0)
    result = analyze_roofline(
        flops_per_iter=4, bytes_per_iter=8, profile=profile, loop_id="L1",
    )
    fact = roofline_to_fact(result)
    assert fact is not None
    assert fact["fact"] == "roofline_analysis"
    assert fact["attributes"]["loop_id"] == "L1"
    assert fact["attributes"]["bound_by"] == "memory"
    assert fact["source"] == "bandwidth"


def test_roofline_to_fact_unknown() -> None:
    assert roofline_to_fact(RooflineResult()) is None


# ── Backward-compat bandwidth estimation ───────────────────────────────


def test_estimate_bandwidth_basic() -> None:
    source = [
        "void foo(double* a, double* b, int n) {",
        "    for (int i = 0; i < n; i++) {",
        "        a[i] = b[i] * 2.0;",
        "    }",
        "}",
    ]
    result = estimate_bandwidth(source, 2)
    assert isinstance(result, dict)
    assert "estimated_bandwidth_gbs" in result
    assert result["arrays_detected"] >= 1


def test_estimate_bandwidth_no_body() -> None:
    assert estimate_bandwidth([], 1) == {}


def test_bandwidth_to_annotation() -> None:
    annotation = bandwidth_to_annotation({
        "estimated_bandwidth_gbs": 100.0,
        "ddr4_2ch_peak": 51.2,
        "ddr5_2ch_peak": 89.6,
    }, 1)
    assert annotation is not None
    assert "BAN01" in annotation


def test_bandwidth_to_annotation_empty() -> None:
    assert bandwidth_to_annotation({}, 1) is None
