import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from Backend.benchmarker import BenchmarkEngine, CompilerConfig
from Backend.generated_runner import FLAGS
from Backend.numerical_contract import contract
from Backend.numerical_tsvc import execute
from Backend.tsvc_context import source_case


@pytest.mark.parametrize("mode", ["strict", "tolerance"])
@pytest.mark.parametrize("speed_baseline", [False, True])
def test_numeric_split_tu_flags_come_from_same_frozen_contract(
    monkeypatch, mode, speed_baseline
):
    seen = {}
    monkeypatch.setattr(
        "Backend.numerical_tsvc.prepared_wrapper",
        lambda *_args, **_kwargs: ("wrapper", [{}, {}]),
    )

    def compile_job(_code, config, _compiler, **kwargs):
        seen["checker"] = list(config.flags)
        seen["units"] = kwargs["translation_units"]
        return {"valid": True, "sample_count": 0}

    engine = SimpleNamespace(
        performance_samples=15, adaptive_max_samples=31, _compile_and_run=compile_job
    )
    numeric = contract(mode)
    config = CompilerConfig("GCC", "g++", ("-ffast-math", "-O0", "-fsanitize=address"))
    report = execute(
        engine,
        "source",
        "candidate",
        {},
        config,
        numeric,
        [],
        [],
        relaxed_reference=speed_baseline,
    )
    reference = "speed_baseline_flags" if speed_baseline else "reference_flags"
    extra = ["-fsanitize=address"]
    assert list(seen["units"][0]["flags"]) == numeric[reference] + extra
    assert list(seen["units"][1]["flags"]) == numeric["candidate_flags"] + extra
    assert seen["checker"] == numeric["checker_flags"] + extra
    assert report["compiler_flags"]["candidate"] == numeric["candidate_flags"] + extra
    assert report["timing_protocol"] == "not_measured"


@pytest.mark.skipif(
    os.name != "posix" or not shutil.which("g++"),
    reason="requires isolated Linux compiler harness",
)
@pytest.mark.parametrize("mode", ["strict", "tolerance"])
def test_native_strict_and_tolerance_split_tu_use_their_actual_flag_contract(mode):
    source = Path("eval/tsvc151/sources/s000.cpp").read_text(encoding="utf-8")
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002)
    numeric = contract(mode)
    report = execute(
        engine,
        source,
        source,
        source_case(source),
        CompilerConfig("GCC", "g++", FLAGS),
        numeric,
        [["40", "0", "17", "0", "0"]],
        ["public"],
    )
    assert report["valid"]
    assert report["compiler_flags"]["candidate"] == numeric["candidate_flags"]
    assert report["compiler_flags"]["checker"] == numeric["checker_flags"]
