"""Prepare and verify the six pinned s1115 comparisons in the TSVC runner."""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import uuid
from functools import partial
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.benchmarker import CompilerConfig
from Backend.candidate_patch import validate_candidate
from Backend.evidence_study import implementation_hash
from Backend.generated_runner import FLAGS
from Backend.generated_tsvc import run_tsvc_job
from Backend.numerical_contract import contract as numerical_contract
from Backend.tsvc_context import ROOT, contract
from eval.tsvc151.baseline import _engine, runtime_identity
from eval.tsvc151.source_patch_tools import file_sha, identity

ARCHIVE = ROOT / "work/family17-search-20261115/s1115"
SOURCE_HASH = "355434684cde7221998dc32e56ad827ae9fef3aaf4ef50bab2c18aa7b640473a"
CANDIDATE_HASHES = (
    "d81351510541ecf462ae667d12977591f86445b7cb15fa240bc0549decaec0f0",
    "ba0e7972221058409ede09c7afedbd039406234c628b4b790918dd61a080dd46",
    "8edb447121d296fb66c0be00ee9d34e01da263b8450b2b4aa44625e7300496d9",
)
MODES = ("standard", "no-vectorization")
COMPILERS = {
    "GCC -O3": ("g++", ("-fno-tree-loop-vectorize", "-fno-tree-slp-vectorize")),
    "Clang -O3": ("clang++", ("-fno-vectorize", "-fno-slp-vectorize")),
}
SYMBOLS = {
    "reference": "_ZN9reference5s1115EiPv",
    "candidate": "_ZN9candidate5s1115EiPv",
    "call_reference": "_Z14call_referenceR5Stateii",
    "call_candidate": "_Z14call_candidateR5Stateii",
}
PACKED = re.compile(r"v?(?:add|sub|mul|div|min|max|sqrt|blend|cmp)\w*p[sd]$")
FMA = re.compile(r"v(?:fmadd|fmsub|fnmadd|fnmsub)\w*[ps][sd]$")
DEFAULT_ORDER = "?std::atoi(argv[6])%2:int(seed%2);"
VERIFIER_MODULE = "work.proof-before-code-20261110.verify_candidate"
HARNESS_FILES = (
    "eval/tsvc151/baseline.py",
    "work/proof-before-code-20261110/verify_candidate.py",
    "work/october-replay-20261110/replay.py",
    "work/tsvc151-20261011/public_special_gate.py",
)


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _configs(mode):
    return tuple(
        CompilerConfig(name, executable, (*FLAGS, *extra) if mode == MODES[1] else FLAGS)
        for name, (executable, extra) in COMPILERS.items()
    )


def _protocol():
    return {
        "case": "s1115",
        "source_sha256": SOURCE_HASH,
        "candidate_sha256": list(CANDIDATE_HASHES),
        "numerical_contract_sha256": numerical_contract("strict")["sha256"],
        "implementation_sha256": implementation_hash(),
        "script_sha256": file_sha(Path(__file__)),
        "harness_sha256": {name: file_sha(ROOT / name) for name in HARNESS_FILES},
        "flags": {
            mode: {config.name: list(config.flags) for config in _configs(mode)}
            for mode in MODES
        },
    }


def prepare(output):
    output.resolve().relative_to((ROOT / "work").resolve())
    if output.resolve() == (ROOT / "work").resolve():
        raise ValueError("Use a fresh child directory under work")
    protocol = _protocol()
    snapshots = {}
    for index, expected in enumerate(CANDIDATE_HASHES):
        folder = ARCHIVE / f"candidate-{index}/full"
        source, candidate = folder / "source.cpp", folder / "candidate.cpp"
        if file_sha(source) != SOURCE_HASH or file_sha(candidate) != expected:
            raise ValueError(f"Archived s1115 candidate {index} has changed")
        snapshots["source.cpp"] = source.read_bytes()
        snapshots[f"candidate-{index}.cpp"] = candidate.read_bytes()
    output.mkdir(exist_ok=False)
    for name, content in snapshots.items():
        (output / name).write_bytes(content)
    write_json(output / "protocol.json", protocol)
    return protocol


def _timed_wrapper(code, phase):
    # The harness passes argv[6] on the correctness invocation; the timed
    # invocation has no arguments. Pin its trusted wrapper default here.
    if phase not in (0, 1) or code.count(DEFAULT_ORDER) != 1:
        raise ValueError("Timing wrapper's default order does not match the protocol")
    return code.replace(DEFAULT_ORDER, f"?std::atoi(argv[6])%2:{phase};", 1)


def _disassembly(proc, binary, symbol, cwd):
    result = proc(
        ["objdump", "--no-show-raw-insn", f"--disassemble={symbol}", binary],
        cwd=cwd,
        timeout=15,
        memory_limit=256 * 1024 * 1024,
        cpu_limit=10,
    )
    if result.returncode:
        raise RuntimeError(f"Disassembly failed for {symbol}: {result.stderr}")
    lines = result.stdout.splitlines()
    if not any(line.endswith(f"<{symbol}>:") for line in lines):
        return {"found": False, "packed_arithmetic": None, "fma": None}
    instructions = [
        (match[1], line.strip())
        for line in lines
        if (match := re.match(r"^\s*[0-9a-f]+:\s+([\w.]+)\b", line))
    ]
    if not instructions:
        raise ValueError(f"Empty disassembly for {symbol}")
    packed = [line for mnemonic, line in instructions if PACKED.fullmatch(mnemonic)]
    fma = [line for mnemonic, line in instructions if FMA.fullmatch(mnemonic)]
    return {
        "found": True,
        "instruction_count": len(instructions),
        "packed_arithmetic": len(packed),
        "packed_examples": packed[:24],
        "fma": len(fma),
        "target_calls": [
            line
            for mnemonic, line in instructions
            if mnemonic.startswith(("call", "jmp"))
            and any(f"<{target}" in line for target in SYMBOLS.values())
        ],
    }


def _instrument_timing(engine, phase):
    compile_and_run = engine._compile_and_run
    run_process = engine._run_process
    binaries = {}

    def observed_compile(code, config, compiler, **kwargs):
        if not kwargs.get("measure_performance"):
            return compile_and_run(code, config, compiler, **kwargs)
        code = _timed_wrapper(code, phase)
        expected_flags = list(config.flags)
        evidence = {"first_side": ("reference", "candidate")[phase]}

        def observed_process(command, *, cwd, **limits):
            path = cwd / "benchmark"
            is_compile = command[-2:] == ["-o", str(path)]
            if is_compile and (command[1:-3] != expected_flags or command[0] != compiler):
                raise ValueError(f"Timed compile flags changed for {config.name}")
            result = run_process(command, cwd=cwd, **limits)
            if is_compile and result.returncode == 0:
                evidence.update(
                    compiler=config.name,
                    flags=command[1:-3],
                    timed_wrapper_sha256=file_sha(Path(command[-3])),
                )
            if command == [str(path)] and result.returncode == 0:
                evidence["binary_sha256"] = file_sha(path)
                evidence["symbols"] = {
                    name: _disassembly(run_process, str(path), symbol, cwd)
                    for name, symbol in SYMBOLS.items()
                }
            return result

        engine._run_process = observed_process
        try:
            result = compile_and_run(code, config, compiler, **kwargs)
        finally:
            engine._run_process = run_process
        if not {"flags", "symbols"} <= evidence.keys():
            raise ValueError(f"No verified timed binary evidence for {config.name}")
        binaries[config.name] = evidence
        return result

    engine._compile_and_run = observed_compile
    return binaries


def _timing(engine, binding, source, candidate, phase):
    engine.measurement_order_phase = phase
    previous = engine._compile_and_run
    binaries = _instrument_timing(engine, phase)
    try:
        report = run_tsvc_job(engine, source, candidate, contract(source))
    finally:
        engine._compile_and_run = previous
    return {
        "execution_id": uuid.uuid4().hex,
        "phase": phase,
        "source_sha256": binding["source_sha256"],
        "candidate_sha256": binding["candidate_sha256"],
        "mode": "strict",
        "current_contract_sha256": numerical_contract("strict")["sha256"],
        "native_report": report,
        "timed_binaries": binaries,
    }


def _emission(phases, mode):
    rows = []
    fused = []
    for phase in phases:
        binaries = phase["timed_binaries"]
        if set(binaries) != set(COMPILERS):
            raise ValueError("Incomplete timed binary evidence")
        for name, evidence in binaries.items():
            packed = {
                side: row["packed_arithmetic"] for side, row in evidence["symbols"].items()
            }
            rows.append({"phase": phase["phase"], "compiler": name, **packed})
            fused.extend(row["fma"] for row in evidence["symbols"].values())
    return {
        "rows": rows,
        "scope": "Static target and call-wrapper symbols in actual timed ELF files",
        "fma_detected": any(fused),
        "disabled_confirmed": mode == MODES[1]
        and all(row[side] == 0 for row in rows for side in SYMBOLS)
        and not any(fused),
    }


def run(output, index, mode):
    if os.name != "posix" or not Path("/.dockerenv").is_file():
        raise RuntimeError("Use the existing isolated Linux benchmark-runner service")
    protocol = _read(output / "protocol.json")
    if protocol != _protocol():
        raise ValueError("Prepared protocol or harness changed")
    source_path, candidate_path = output / "source.cpp", output / f"candidate-{index}.cpp"
    expected = CANDIDATE_HASHES[index]
    if file_sha(source_path) != SOURCE_HASH or file_sha(candidate_path) != expected:
        raise ValueError("Prepared source or candidate bytes changed")
    source = source_path.read_text(encoding="utf-8")
    candidate = candidate_path.read_text(encoding="utf-8")
    verifier = importlib.import_module(VERIFIER_MODULE)
    replay = verifier.REPLAY
    folder = output / f"candidate-{index}" / mode
    folder.mkdir(parents=True, exist_ok=False)
    binding = {
        "protocol_sha256": identity(protocol),
        "source_sha256": SOURCE_HASH,
        "candidate_sha256": expected,
        "candidate": index,
        "mode": "strict",
        "condition": mode,
        "flags": protocol["flags"][mode],
    }
    steps = verifier.Receipts(folder, binding)
    summary = {**binding, "public_passed": False, "closed_passed": False}
    stage = "policy"
    try:
        steps.step(stage, lambda: {"diagnostics": validate_candidate(source, candidate)})
        engine = _engine()
        engine.configs = _configs(mode)
        stage = "runtime"
        steps.step(
            stage,
            lambda: {
                **runtime_identity(engine),
                "comparison_flags": binding["flags"],
            },
        )
        stage = "public"
        public = steps.step(stage, lambda: replay.PUBLIC.audit(source, candidate))
        replay.validate_public(binding, public)
        summary["public_passed"] = public["passed"]
        if not public["passed"]:
            summary.update(status="public_failed", failure=verifier.public_failure(public))
        else:
            stage = "closed"
            closed = steps.step(
                stage, partial(replay.closed_check, engine, source, candidate, "strict")
            )
            summary["closed_passed"] = closed["passed"]
            if not closed["passed"]:
                summary.update(status="closed_failed")
            else:
                phases = []
                for phase in (1, 0):
                    stage = f"phase{phase}"
                    phases.append(
                        steps.step(
                            stage,
                            partial(_timing, engine, binding, source, candidate, phase),
                        )
                    )
                stage = "emission"
                summary["emission"] = steps.step(stage, lambda: _emission(phases, mode))
                summary["speed"] = replay.compare_timings(*phases)
                summary["timings"] = {
                    str(result["phase"]): verifier.timing_rows(result) for result in phases
                }
                summary["status"] = "finished"
    except Exception as error:
        summary.update(
            status="execution_error",
            failure_stage=stage,
            error={"type": type(error).__name__, "message": str(error)},
        )
    steps.step("summary", lambda: summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    preparation = commands.add_parser("prepare")
    preparation.add_argument("--output", required=True, type=Path)
    launch = commands.add_parser("run")
    launch.add_argument("--output", required=True, type=Path)
    launch.add_argument("--candidate", required=True, type=int, choices=range(3))
    launch.add_argument("--mode", required=True, choices=MODES)
    args = parser.parse_args()
    result = (
        prepare(args.output)
        if args.action == "prepare"
        else run(args.output.resolve(), args.candidate, args.mode)
    )
    print(json.dumps(result), flush=True)
    return 1 if result.get("status") == "execution_error" else 0


if __name__ == "__main__":
    raise SystemExit(main())
