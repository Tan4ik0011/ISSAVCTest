"""Predeclared TSVC adaptation; synthetic clocks test schedule, not speed gains."""

import os
import shutil
from pathlib import Path

import pytest

from Backend.benchmarker import BenchmarkEngine, CompilerConfig
from Backend.generated_runner import FLAGS
from Backend.generated_tsvc import build_wrapper, measurement_protocol, record_measurement
from Backend.tsvc_context import source_case
from Backend.tsvc_storage import wrapper_with_globals

SOURCE = Path("eval/tsvc151/sources/va.cpp").read_text(encoding="utf8")
NATIVE = os.name == "posix" and shutil.which("g++") is not None


def controlled_clock(wrapper, candidate_us):
    start = wrapper.index("    auto timed=[&]")
    end = wrapper.index("    double pilot_a=", start)
    # The initial native correctness call still runs both unchanged kernels.
    # Deterministic clock observations let us assert scheduling without relying
    # on the host speed or using a benchmark result as a correctness oracle.
    replacement = (
        "    auto timed=[&](bool candidate_side,int){return candidate_side?"
        f"{candidate_us}:100.0;}};\n"
    )
    return wrapper[:start] + replacement + wrapper[end:]


def test_original_storage_reset_stays_before_timer_and_metadata_is_not_actual_count():
    engine = BenchmarkEngine()
    wrapper = wrapper_with_globals(SOURCE, SOURCE, source_case(SOURCE), engine)
    reset = wrapper.index("s=initial;if(candidate_side)load_candidate")
    begin = wrapper.index("auto begin=std::chrono")
    assert reset < begin
    assert "av.clear();bv.clear();collect(31)" in wrapper
    assert "median>=0.95&&median<=1.05" in wrapper
    assert "(i+order_phase)%2" in wrapper
    assert "argc>6?std::atoi(argv[6])%2:int(seed%2)" in wrapper
    assert "count=std::min(512,count*3)" in wrapper
    metadata = measurement_protocol(engine)
    assert metadata["initial_sample_count"] == 15
    assert metadata["adaptive_max_sample_count"] == 31
    assert metadata["actual_sample_counts"] == {}
    row = record_measurement({"sample_count": 31}, engine)
    assert row["adaptive_sampling_used"] is True
    assert (
        record_measurement({"sample_count": 31}, engine, False)["adaptive_sampling_used"]
        is False
    )
    assert (
        record_measurement({"sample_count": 0}, engine)["timing_protocol"] == "not_measured"
    )
    assert (
        record_measurement({"sample_count": None}, engine)["timing_protocol"]
        == "not_measured"
    )


@pytest.mark.skipif(not NATIVE, reason="requires isolated Linux compiler harness")
@pytest.mark.parametrize(
    "candidate_us,samples,repetitions", [(100.0, 31, 90), (80.0, 15, 38), (125.0, 15, 30)]
)
def test_adaptation_discards_pilot_and_keeps_equal_repetitions(
    candidate_us, samples, repetitions
):
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002)
    wrapper = build_wrapper(SOURCE, SOURCE, source_case(SOURCE), engine)
    row = engine._compile_and_run(
        controlled_clock(wrapper, candidate_us),
        CompilerConfig("GCC controlled schedule", "g++", FLAGS),
        shutil.which("g++"),
        run_arguments=[["40", "0", "17", "0", "0"]],
        run_case_ids=["correctness"],
        measure_performance=True,
    )
    assert row["valid"]
    assert row["sample_count"] == samples
    assert (
        row["baseline_iterations_per_sample"]
        == row["optimized_iterations_per_sample"]
        == repetitions
    )
    assert len(row["original_samples_us"]) == len(row["optimized_samples_us"]) == samples


@pytest.mark.skipif(not NATIVE, reason="requires isolated Linux compiler harness")
def test_noisy_slow_candidate_also_extends_without_positive_speedup_bias():
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002)
    wrapper = build_wrapper(SOURCE, SOURCE, source_case(SOURCE), engine)
    start = wrapper.index("    auto timed=[&]")
    end = wrapper.index("    double pilot_a=", start)
    clock = """    int observations=0;
    auto timed=[&](bool candidate_side,int){
        if(!candidate_side)return 100.0;
        int phase=++observations%3;return phase==0?80.0:phase==1?125.0:200.0;};
"""
    wrapper = wrapper[:start] + clock + wrapper[end:]
    row = engine._compile_and_run(
        wrapper,
        CompilerConfig("GCC noisy schedule", "g++", FLAGS),
        shutil.which("g++"),
        run_arguments=[["40", "0", "17", "0", "0"]],
        run_case_ids=["correctness"],
        measure_performance=True,
    )
    assert row["valid"] and row["sample_count"] == 31
    assert (
        row["baseline_iterations_per_sample"]
        == row["optimized_iterations_per_sample"]
        == 90
    )
