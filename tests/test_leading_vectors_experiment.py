"""Source binding and interpretable comparisons for the standalone MVV experiment."""
from pathlib import Path

import pytest

from Backend.checked_transformations import PlanRejected
from Backend.leading_vectors_experiment import (
    PAIRS, build_experiment_source, summarize_measurement, summarize_report,
)

SOURCE = (Path(__file__).resolve().parents[1] / "examples/e41_leading_vectors.cpp").read_text()


@pytest.mark.parametrize("samples", [True, 8, 10, 52, 15.0])
def test_experiment_refuses_invalid_sampling(samples):
    with pytest.raises(ValueError):
        build_experiment_source(SOURCE, samples=samples)


def test_experiment_rejects_other_arithmetic_before_generation():
    with pytest.raises(PlanRejected):
        build_experiment_source(SOURCE.replace("scalar *= gamma", "scalar += gamma"))


def test_experiment_binds_reordered_source_parameters_and_does_not_expand_source_comments():
    source = SOURCE.replace(
        "double* matrix, const double* vector,\n                      int rows, int lda, int start, int n, double gamma",
        "double gamma, int n, int start, int lda, int rows, const double* vector, double* matrix",
    )
    source = "// @@SAMPLES@@ is caller data\n" + source
    suite = build_experiment_source(source, samples=9, quick=True)
    assert "exp_original_source(gamma, n, start, lda, rows, v, a);" in suite
    assert "exp_production_source(gamma, n, start, lda, rows, v, a);" in suite
    assert "// @@SAMPLES@@ is caller data" in suite
    assert "sample<9" in suite


def measurement():
    base = [10 + j*0.01 for j in range(15)]
    scales = {"scalar": 8, "U1": 4, "U4": 2.5, "M1": 2, "M4": 1,
              "N1": 3, "N4": 1.5, "prepare": 0.1, "M1_reused": 1.7, "M4_reused": 0.7, "production": 2}
    return {"rows": 64, "n": 256, "lda": 257, "start": 1, "matrix_offset": 1, "vector_offset": 0,
            "samples_us": {k: [x*scale for x in base] for k, scale in scales.items()}}


def test_comparisons_separate_control_practical_and_reuse_and_keep_raw_pairs():
    raw = measurement()
    result = summarize_measurement(raw)
    assert result["samples_us"] == raw["samples_us"]
    assert set(result["comparisons"]) == set(PAIRS)
    assert result["comparisons"]["mvv_one_accumulator"]["speedup"] == 2
    assert result["comparisons"]["mvv_one_accumulator"]["gain_status"] == "confirmed_gain"
    assert result["comparisons"]["practical_one_accumulator"]["kind"] == "practical"
    assert result["comparisons"]["reuse_one_accumulator"]["kind"] == "reuse_compute_only"
    assert result["preparation_fraction_of_M1"] == pytest.approx(0.05)


def test_slowdown_is_reported_and_tiny_calls_do_not_confirm_gain():
    raw = measurement()
    raw["samples_us"]["M1"] = [x*2 for x in raw["samples_us"]["U1"]]
    assert summarize_measurement(raw)["comparisons"]["mvv_one_accumulator"]["gain_status"] == "confirmed_slowdown"
    raw["samples_us"]["M1"] = [0.1]*15
    assert summarize_measurement(raw)["comparisons"]["mvv_one_accumulator"]["gain_status"] == "clock_limited"


def test_incomplete_samples_are_rejected_and_noise_is_preserved():
    raw = measurement()
    raw["samples_us"]["M1"] = list(range(1,16))
    assert summarize_measurement(raw)["comparisons"]["mvv_one_accumulator"]["gain_status"] == "unstable"
    raw["samples_us"].pop("N4")
    with pytest.raises(ValueError, match="incomplete"):
        summarize_measurement(raw)


def test_markdown_summary_preserves_unfavorable_geometries():
    raw = measurement()
    raw["samples_us"]["M1"] = [x*2 for x in raw["samples_us"]["U1"]]
    m = {"compiler": "GCC", **summarize_measurement(raw)}
    report = {"source_sha256": "a"*64, "toolchain": {"GCC": {}}, "measurements": [m],
              "verification": [{"compiler": "GCC", "optimized": {"cases": 10, "controlled_pair_checks": 20, "production_checks": 10, "reused_checks": 8}}]}
    summary = summarize_report(report)
    assert "confirmed_slowdown" in summary
    assert "U1/M1" in summary and "N1/M1" in summary
    assert "256" in summary and "0.500" in summary


def test_zero_clock_ticks_are_preserved_without_inventing_speedups():
    raw = measurement()
    raw["samples_us"]["M1"][2] = 0
    result = summarize_measurement(raw)
    p = result["comparisons"]["mvv_one_accumulator"]
    assert p["gain_status"] == "timer_resolution" and p["valid"] is False
    assert p["speedup"] is None and p["invalid_sample_count"] == 1
    assert result["samples_us"]["M1"][2] == 0
    report = {"source_sha256": "a"*64, "toolchain": {"GCC": {}}, "verification": [],
              "measurements": [{"compiler": "GCC", **result}]}
    assert "timer_resolution" in summarize_report(report)


@pytest.mark.parametrize("duration", [-1, float("nan"), float("inf")])
def test_invalid_durations_are_not_used_for_performance_claims(duration):
    raw = measurement()
    raw["samples_us"]["M1"][2] = duration
    with pytest.raises(ValueError, match="durations"):
        summarize_measurement(raw)
