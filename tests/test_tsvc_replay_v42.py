"""Public bounded TSVC inputs are recorded; closed qualification stays private."""

import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from Backend.benchmarker import BenchmarkEngine, BenchmarkStageError, CompilerConfig
from Backend.generated_runner import FLAGS
from Backend.generated_tsvc import build_wrapper, run_tsvc_job
from Backend.numerical_contract import contract
from Backend.tsvc_context import source_case

SOURCE = Path("eval/tsvc151/sources/va.cpp").read_text(encoding="utf8")
NATIVE = os.name == "posix" and shutil.which("g++") is not None


def test_replay_is_explicit_and_pre_execution_without_flattened_row_access():
    engine = BenchmarkEngine()
    private = build_wrapper(SOURCE, SOURCE, source_case(SOURCE), engine)
    public = build_wrapper(SOURCE, SOURCE, source_case(SOURCE), engine, public_replay=True)
    assert "__HPC_REPLAY__" not in private
    assert public.index("__HPC_REPLAY__") < public.index("Observation oa=call_reference")
    assert "if(argc>1){std::vector<float> replay_matrices" in public
    assert "initial.matrices[k].raw,shown*sizeof(float)" in public
    assert "std::min(count,std::size_t(32))" in public


@pytest.mark.parametrize("heldout_count", [None, 2])
def test_strict_run_enables_replay_only_for_public_cases(heldout_count):
    class Engine:
        performance_samples = 15
        warmup_samples = 3
        sanitizer_flags = [("ASan", ())]
        configs = [CompilerConfig("GCC", "g++", FLAGS)]

        def __init__(self):
            self.replay_flags = []

        def _compile_and_run(self, wrapper, _config, _compiler, **kwargs):
            self.replay_flags.append("__HPC_REPLAY__" in wrapper)
            ids = list(kwargs["run_case_ids"])
            if kwargs["measure_performance"]:
                ids += [None]
            return {
                "valid": True,
                "sample_count": 31 if kwargs["measure_performance"] else 0,
                "cases": [{"case_id": case_id, "valid": True} for case_id in ids],
            }

    engine = Engine()
    report = run_tsvc_job(engine, SOURCE, SOURCE, {}, heldout_count=heldout_count)
    assert report["validation_passed"]
    assert engine.replay_flags == [heldout_count is None] * 3
    assert report["measurement_protocol"]["actual_sample_counts"] == {"GCC": 31}


@pytest.mark.parametrize("heldout_count", [None, 2])
def test_tolerance_all_paths_keep_closed_inputs_out_of_replay(monkeypatch, heldout_count):
    import Backend.numerical_tsvc as numerical

    calls = []

    def execute(
        _engine, _original, _candidate, _case, _config, _contract, _args, ids, **kwargs
    ):
        calls.append(kwargs)
        return {
            "valid": True,
            "sample_count": 31 if kwargs.get("timing") else 0,
            "cases": [{"case_id": case_id, "valid": True} for case_id in ids],
        }

    monkeypatch.setattr(numerical, "execute", execute)
    engine = SimpleNamespace(
        performance_samples=15,
        sanitizer_flags=[("ASan", ()), ("UBSan", ())],
        configs=[CompilerConfig("GCC", "g++", FLAGS)],
    )
    report = numerical.run(
        engine, SOURCE, SOURCE, {}, contract("tolerance"), heldout_count=heldout_count
    )
    assert report["validation_passed"]
    assert calls and all(call["public_replay"] is (heldout_count is None) for call in calls)
    assert any(call.get("timing") for call in calls)
    assert any(call.get("globals") for call in calls)
    assert report["measurement_protocol"]["actual_sample_counts"] == {"GCC": 31}


@pytest.mark.skipif(not NATIVE, reason="requires isolated Linux compiler harness")
@pytest.mark.parametrize("mode", ["strict", "tolerance"])
def test_native_public_failure_records_exact_bounded_pre_execution_bytes(mode):
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002)
    candidate = SOURCE.replace("a[i] = b[i];", "a[i] = 0.0f;")
    wrapper = build_wrapper(
        SOURCE, candidate, source_case(SOURCE), engine, public_replay=True
    )
    config = CompilerConfig("GCC public replay", "g++", FLAGS)
    args, ids = [["40", "3", "17", "5", "2"]], ["public_special_input"]
    if mode == "tolerance":
        from Backend.numerical_tsvc import execute

        row = execute(
            engine,
            SOURCE,
            candidate,
            source_case(SOURCE),
            config,
            contract("tolerance"),
            args,
            ids,
            public_replay=True,
        )
    else:
        row = engine._compile_and_run(
            wrapper,
            config,
            shutil.which("g++"),
            run_arguments=args,
            run_case_ids=ids,
            measure_performance=False,
        )
    assert not row["valid"]
    replay = row["cases"][0]["replay"]
    assert replay["parameters"] == {
        "n": "40",
        "offset": "3",
        "seed": "17",
        "profile": "5",
        "index_pattern": "2",
    }
    assert len(replay["buffers"]) == 13
    for buffer in replay["buffers"].values():
        assert len(buffer["values"]) == len(buffer["object_bytes_hex"]) == 32
        assert buffer["truncated"] is True
    negative_zero = "00000080" if replay["byte_order"] == "little" else "80000000"
    assert replay["buffers"]["a"]["object_bytes_hex"][17] == negative_zero
    assert replay["buffers"]["aa"]["object_bytes_hex"][17] == negative_zero
    assert replay["pointers"]["aa"]["offset_elements"] == 3
    assert replay["pointers"]["arg_indices"]["offset_elements"] == 0


@pytest.mark.skipif(not NATIVE, reason="requires isolated Linux compiler harness")
def test_native_closed_failure_does_not_record_inputs():
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002)
    candidate = SOURCE.replace("a[i] = b[i];", "a[i] = 0.0f;")
    wrapper = build_wrapper(SOURCE, candidate, source_case(SOURCE), engine)
    row = engine._compile_and_run(
        wrapper,
        CompilerConfig("GCC private check", "g++", FLAGS),
        shutil.which("g++"),
        run_arguments=[["40", "3", "17", "5", "2"]],
        run_case_ids=["heldout"],
        measure_performance=False,
    )
    assert not row["valid"] and row["cases"][0]["replay"] is None


@pytest.mark.skipif(not NATIVE, reason="requires isolated Linux compiler harness")
def test_native_asan_crash_preserves_public_input_before_first_candidate_access():
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002)
    candidate = SOURCE.replace("a[i] = b[i];", "a[i] = b[i]; a[n] = b[n];")
    wrapper = build_wrapper(
        SOURCE, candidate, source_case(SOURCE), engine, public_replay=True
    )
    config = CompilerConfig("GCC ASan public replay", "g++", engine.sanitizer_flags[0][1])
    with pytest.raises(BenchmarkStageError) as failure:
        engine._compile_and_run(
            wrapper,
            config,
            shutil.which("g++"),
            run_arguments=[["40", "3", "17", "0", "2"]],
            run_case_ids=["public_overread"],
            measure_performance=False,
        )
    details = failure.value.details
    assert details["kind"] == "out_of_bounds"
    assert details["replay"]["parameters"]["n"] == "40"
    assert len(details["replay"]["buffers"]["a"]["object_bytes_hex"]) == 32
    assert "__HPC_REPLAY__" not in details["raw_log"]
