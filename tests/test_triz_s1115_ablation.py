from types import SimpleNamespace

import pytest

from eval.triz_s1115_ablation import (
    DEFAULT_ORDER,
    MODES,
    SYMBOLS,
    _configs,
    _disassembly,
    _emission,
    _instrument_timing,
    _timed_wrapper,
)


def test_phase_is_pinned_in_no_argument_timing_wrapper():
    wrapper = f"int order_phase=argc>6{DEFAULT_ORDER}\n"
    assert _timed_wrapper(wrapper, 0) == "int order_phase=argc>6?std::atoi(argv[6])%2:0;\n"
    assert _timed_wrapper(wrapper, 1) == "int order_phase=argc>6?std::atoi(argv[6])%2:1;\n"
    with pytest.raises(ValueError, match="default order"):
        _timed_wrapper(wrapper + wrapper, 1)


def test_counts_only_packed_mnemonics_and_requires_target_symbol(tmp_path):
    output = """0000000000001010 <kernel>:
  1010: vmulps %ymm0,%ymm2,%ymm3
  1014: vaddss %xmm0,%xmm2,%xmm3
  1018: vfmadd132ss %xmm0,%xmm2,%xmm3
  101e: ret
"""

    def process(*_args, **_kwargs):
        return SimpleNamespace(stdout=output, stderr="", returncode=0)

    checked = _disassembly(process, "benchmark", "kernel", tmp_path)
    assert checked["packed_arithmetic"] == 1
    assert checked["fma"] == 1
    assert _disassembly(process, "benchmark", "other", tmp_path) == {
        "found": False,
        "packed_arithmetic": None,
        "fma": None,
    }


def test_instrumentation_checks_actual_compile_command_and_saved_elf(tmp_path):
    compiler = "/usr/bin/g++"
    config = _configs(MODES[1])[0]
    binary = tmp_path / "benchmark"
    source = tmp_path / "benchmark.cpp"
    events = []
    engine = SimpleNamespace()

    def execute(command, *, cwd, **_limits):
        assert cwd == tmp_path
        events.append(command)
        if command[0] == compiler:
            binary.write_bytes(b"verified timing binary")
        if command[0] == "objdump":
            symbol = command[2].split("=", 1)[1]
            output = f"0000000000001010 <{symbol}>:\n  1010: ret\n"
        else:
            output = ""
        return SimpleNamespace(stdout=output, stderr="", returncode=0)

    def compile_and_run(code, selected, selected_compiler, *, measure_performance):
        assert measure_performance
        source.write_text(code, encoding="utf-8")
        command = [selected_compiler, *selected.flags, str(source), "-o", str(binary)]
        engine._run_process(command, cwd=tmp_path)
        engine._run_process([str(binary)], cwd=tmp_path)
        return {"valid": True}

    engine._compile_and_run = compile_and_run
    engine._run_process = execute
    binaries = _instrument_timing(engine, 0)
    source_cpp = f"int order_phase=argc>6{DEFAULT_ORDER}"
    assert engine._compile_and_run(source_cpp, config, compiler, measure_performance=True)
    emitted = binaries[config.name]
    assert emitted["first_side"] == "reference"
    assert emitted["flags"][-2:] == ["-fno-tree-loop-vectorize", "-fno-tree-slp-vectorize"]
    assert len(events) == 2 + len(SYMBOLS)
    assert all(emitted["symbols"][side]["found"] for side in SYMBOLS)
    assert engine._run_process is execute


def test_missing_symbol_or_fma_cannot_confirm_ablation():
    symbols = {side: {"packed_arithmetic": 0, "fma": 0} for side in SYMBOLS}
    binaries = {config.name: {"symbols": symbols} for config in _configs(MODES[1])}
    phases = [{"phase": phase, "timed_binaries": binaries} for phase in (1, 0)]
    assert _emission(phases, MODES[1])["disabled_confirmed"]
    symbols["reference"]["fma"] = 1
    assert not _emission(phases, MODES[1])["disabled_confirmed"]
    symbols["reference"] = {"packed_arithmetic": None, "fma": None}
    assert not _emission(phases, MODES[1])["disabled_confirmed"]
