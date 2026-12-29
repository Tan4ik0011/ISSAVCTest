"""The exported split-TU adapter respects both immutable numerical contracts."""

import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from Backend.benchmarker import BenchmarkEngine, CompilerConfig
from Backend.generated_tsvc import TIMING_PROTOCOL
from Backend.numerical_contract import STRICT_FLAGS, contract
from Backend.numerical_tsvc import execute, run
from Backend.tsvc_context import source_case

SOURCE = Path("eval/tsvc151/sources/vpvtv.cpp").read_text(encoding="utf8")


@pytest.mark.parametrize("mode", ["strict", "tolerance"])
@pytest.mark.parametrize("speed_baseline", [False, True])
def test_execute_uses_validated_tu_flags_and_sanitizer_extras(
    monkeypatch, mode, speed_baseline
):
    import Backend.numerical_tsvc as numerical

    monkeypatch.setattr(
        numerical,
        "prepared_wrapper",
        lambda *_args, **_kwargs: (
            "checker",
            [{"code": "reference"}, {"code": "candidate"}],
        ),
    )
    captured = {}

    def compile_and_run(_wrapper, config, _compiler, **kwargs):
        captured.update(config=config, **kwargs)
        return {"valid": True, "sample_count": 0}

    engine = SimpleNamespace(performance_samples=15, _compile_and_run=compile_and_run)
    frozen = contract(mode)
    extra = ("-fsanitize=address", "-fno-omit-frame-pointer")
    row = execute(
        engine,
        SOURCE,
        SOURCE,
        source_case(SOURCE),
        CompilerConfig("GCC check", "g++", (*extra, "-ffast-math", "-mfma")),
        frozen,
        [["40", "1", "17", "0", "2"]],
        ["public"],
        relaxed_reference=speed_baseline,
    )
    reference_key = "speed_baseline_flags" if speed_baseline else "reference_flags"
    assert captured["translation_units"][0]["flags"] == (*frozen[reference_key], *extra)
    assert captured["translation_units"][1]["flags"] == (*frozen["candidate_flags"], *extra)
    assert captured["config"].flags == (*frozen["checker_flags"], *extra)
    assert row["compiler_flags"]["reference"] == list(
        captured["translation_units"][0]["flags"]
    )
    assert row["compiler_flags"]["candidate"] == list(
        captured["translation_units"][1]["flags"]
    )
    assert row["compiler_flags"]["checker"] == list(captured["config"].flags)


@pytest.mark.parametrize("mode", ["strict", "tolerance"])
def test_run_reports_frozen_flags_mode_and_shared_adaptive_protocol(monkeypatch, mode):
    import Backend.numerical_tsvc as numerical

    def measured(
        _engine, _source, _candidate, _case, _config, _contract, _args, ids, **kwargs
    ):
        return {
            "valid": True,
            "sample_count": 31 if kwargs.get("timing") else 0,
            "cases": [{"case_id": case_id, "valid": True} for case_id in ids],
        }

    monkeypatch.setattr(numerical, "execute", measured)
    frozen = contract(mode)
    engine = SimpleNamespace(
        performance_samples=15,
        sanitizer_flags=[("ASan", ()), ("UBSan", ())],
        configs=[CompilerConfig("GCC", "g++", STRICT_FLAGS)],
    )
    report = run(engine, SOURCE, SOURCE, {}, frozen)
    assert report["validation_passed"]
    matrix = report["verification_matrix"]
    assert matrix["numerical_mode"] == mode
    assert matrix["floating_point_policy"] == ("exact" if mode == "strict" else "tolerance")
    protocol = report["measurement_protocol"]
    for role in ("reference", "candidate", "checker", "speed_baseline"):
        assert protocol[role + "_flags"] == frozen[role + "_flags"]
    assert protocol["timing_protocol"] == TIMING_PROTOCOL
    assert report["results"][0]["timing_protocol"] == TIMING_PROTOCOL
    assert (
        protocol["numerical_baseline_protocol"] == "strict_oracle_same_contract_baseline_v1"
    )
    assert protocol["actual_sample_counts"] == {"GCC": 31}


@pytest.mark.skipif(os.name != "posix", reason="requires isolated Linux compiler harness")
@pytest.mark.parametrize("compiler", ["g++", "clang++"])
def test_native_identical_multiply_add_source_is_exact_in_strict_adapter(compiler):
    if shutil.which(compiler) is None:
        pytest.skip("requires " + compiler)
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002)
    row = execute(
        engine,
        SOURCE,
        SOURCE,
        source_case(SOURCE),
        CompilerConfig(compiler + " strict adapter", compiler, STRICT_FLAGS),
        contract("strict"),
        [["40", "1", "17", "0", "2"], ["40", "1", "17", "5", "2"]],
        ["finite", "special"],
    )
    assert row["valid"] and row["max_abs_diff"] == 0
    assert row["compiler_flags"]["candidate"] == list(STRICT_FLAGS)
    assert row["compiler_flags"]["reference"] == list(STRICT_FLAGS)
    assert row["compiler_flags"]["checker"] == list(STRICT_FLAGS)


@pytest.mark.skipif(os.name != "posix", reason="requires isolated Linux compiler harness")
def test_native_same_small_error_is_rejected_exactly_and_measured_in_tolerance():
    if shutil.which("g++") is None:
        pytest.skip("requires g++")
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002)
    changed = SOURCE.replace("a[i] += b[i] * c[i];", "a[i] += b[i] * c[i] + 0.000001f;")
    assert changed != SOURCE
    rows = [
        execute(
            engine,
            SOURCE,
            changed,
            source_case(SOURCE),
            CompilerConfig("GCC " + mode, "g++", STRICT_FLAGS),
            contract(mode),
            [["40", "0", "17", "0", "0"]],
            ["public_finite"],
        )
        for mode in ("strict", "tolerance")
    ]
    assert not rows[0]["valid"] and rows[0]["max_abs_diff"] > 0
    assert rows[1]["valid"] and rows[1]["max_abs_diff"] > 0
