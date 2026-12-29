"""Verify and benchmark generated PolyBench SIMD candidates.

The runner deliberately works with complete PolyBench translation units.  It
compares dumped arrays on a MINI dataset, executes sanitizer builds, forces the
generated scalar fallback when an alias guard exists, and benchmarks only
candidates that passed every correctness gate.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Sequence

from Backend.benchmark_stats import strict_benchmark_decision, summarize_paired_timings


_NUMBER = re.compile(
    r"(?<![A-Za-z_])(?:[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?|[-+]?inf|nan)(?![A-Za-z_])",
    re.IGNORECASE,
)


class PolyBenchEvalError(RuntimeError):
    pass


def _march(target_isa: str) -> str:
    return {"native": "-march=native", "avx2": "-march=x86-64-v3"}[target_isa]


def _compiler_path(name: str) -> str | None:
    return shutil.which(name)


def _compile(
    compiler: str,
    source: Path,
    executable: Path,
    *,
    root: Path,
    dataset: str,
    dump_arrays: bool = False,
    timing: bool = False,
    sanitizers: bool = False,
    force_fallback: bool = False,
    source_include_dir: Path | None = None,
    target_isa: str = "native",
) -> dict[str, Any]:
    command = [
        compiler, "-x", "c", "-std=c99", "-O3", _march(target_isa),
        "-fopenmp-simd", f"-D{dataset}_DATASET",
        "-I", str(root / "utilities"), "-I", str(source_include_dir or source.parent),
    ]
    if dump_arrays:
        command.append("-DPOLYBENCH_DUMP_ARRAYS")
    if timing:
        command.append("-DPOLYBENCH_TIME")
    if force_fallback:
        command.append("-DISSAVCT_FORCE_ALIAS_FALLBACK")
    if sanitizers:
        command.extend((
            "-O1", "-fno-omit-frame-pointer",
            "-fsanitize=address,undefined", "-fno-pie", "-no-pie",
        ))
    command.extend((
        str(source), str(root / "utilities" / "polybench.c"),
        "-lm", "-o", str(executable),
    ))
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "diagnostic": f"compile_timeout:{exc.timeout}",
            "command": command,
        }
    return {
        "ok": completed.returncode == 0,
        "diagnostic": (completed.stderr + completed.stdout)[-2000:],
        "command": command,
    }


def _run(executable: Path, *, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            [str(executable)], capture_output=True, text=True, timeout=timeout,
            env={**os.environ, "OMP_NUM_THREADS": "1"},
        )
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(
            [str(executable)], 124,
            stdout=exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""),
            stderr=(
                exc.stderr.decode(errors="replace")
                if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            ) + f"\nexecution_timeout:{timeout}",
        )


def _numbers(output: str) -> list[float]:
    return [float(item) for item in _NUMBER.findall(output)]


def compare_polybench_output(
    original: str,
    candidate: str,
    *,
    relative_tolerance: float,
) -> tuple[bool, str]:
    """Compare PolyBench dumps, including NaN/Inf semantics."""
    left = _numbers(original)
    right = _numbers(candidate)
    if len(left) != len(right):
        return False, f"value_count:{len(left)}!={len(right)}"
    for index, (expected, actual) in enumerate(zip(left, right)):
        if math.isnan(expected) or math.isnan(actual):
            if math.isnan(expected) and math.isnan(actual):
                continue
            return False, f"nan_mismatch:{index}"
        if math.isinf(expected) or math.isinf(actual):
            if expected == actual:
                continue
            return False, f"inf_mismatch:{index}"
        tolerance = relative_tolerance * max(1.0, abs(expected), abs(actual))
        if abs(expected - actual) > tolerance:
            return False, f"numeric_mismatch:{index}:{expected}:{actual}"
    return True, "equivalent"


def _timing(executable: Path) -> float:
    completed = _run(executable, timeout=300)
    if completed.returncode != 0:
        raise PolyBenchEvalError((completed.stderr + completed.stdout)[-1000:])
    matches = _NUMBER.findall(completed.stdout)
    if not matches:
        raise PolyBenchEvalError("PolyBench timing output is missing")
    value = float(matches[-1]) * 1_000_000.0
    if not math.isfinite(value) or value <= 0:
        raise PolyBenchEvalError("PolyBench timing is not positive")
    return value


def _sanitizer_status(compiled: dict[str, Any],
                      run: subprocess.CompletedProcess[str] | None) -> str:
    if not compiled["ok"]:
        diagnostic = str(compiled.get("diagnostic", "")).lower()
        if "libclang_rt.asan" in diagnostic or "cannot find -lasan" in diagnostic:
            return "infrastructure_failed"
        if "compile_timeout:" in diagnostic:
            return "timeout"
        return "candidate_failed"
    if run is None:
        return "infrastructure_failed"
    if run.returncode == 0:
        return "passed"
    if run.returncode == 124 and "execution_timeout:" in run.stderr:
        return "timeout"
    diagnostic = run.stderr + run.stdout
    if "ERROR: AddressSanitizer:" in diagnostic or "runtime error:" in diagnostic:
        return "candidate_failed"
    # A bare DEADLYSIGNAL carries no stack trace or location.  It is not
    # enough evidence to attribute the failure to code or infrastructure.
    return "unresolved_runtime_failure"


def _correctness_for_compiler(
    compiler: str,
    original: Path,
    candidate: Path,
    *,
    root: Path,
    alias_guarded: bool,
    relative_tolerance: float,
    work: Path,
    target_isa: str,
    dataset: str,
) -> dict[str, Any]:
    modes = [("fast", False)]
    if alias_guarded:
        modes.append(("forced_fallback", True))
    original_exe = work / "original-dump"
    compiled = _compile(
        compiler, original, original_exe, root=root, dataset=dataset, dump_arrays=True,
        source_include_dir=original.parent, target_isa=target_isa,
    )
    if not compiled["ok"]:
        return {"compiler": compiler, "passed": False, "stage": "compile_original", **compiled}
    reference = _run(original_exe)
    if reference.returncode != 0:
        return {"compiler": compiler, "passed": False, "stage": "run_original"}

    mode_rows: list[dict[str, Any]] = []
    for mode, force_fallback in modes:
        candidate_exe = work / f"candidate-{mode}"
        candidate_compile = _compile(
            compiler, candidate, candidate_exe, root=root, dataset=dataset,
            dump_arrays=True, force_fallback=force_fallback,
            source_include_dir=original.parent, target_isa=target_isa,
        )
        if not candidate_compile["ok"]:
            mode_rows.append({"mode": mode, "passed": False, "stage": "compile", **candidate_compile})
            continue
        actual = _run(candidate_exe)
        equivalent, reason = compare_polybench_output(
            reference.stderr, actual.stderr, relative_tolerance=relative_tolerance,
        ) if actual.returncode == 0 else (False, "nonzero_exit")
        mode_rows.append({
            "mode": mode, "passed": equivalent, "stage": "compare", "reason": reason,
        })

    sanitizer_exe = work / "candidate-sanitized"
    sanitizer_compile = _compile(
        compiler, candidate, sanitizer_exe, root=root, dataset=dataset,
        sanitizers=True, source_include_dir=original.parent,
        target_isa=target_isa,
    )
    sanitizer_run = _run(sanitizer_exe, timeout=30) if sanitizer_compile["ok"] else None
    sanitizer_status = _sanitizer_status(sanitizer_compile, sanitizer_run)
    sanitizer_ok = sanitizer_status == "passed"
    modes_ok = all(item["passed"] for item in mode_rows)
    return {
        "compiler": compiler,
        "dataset": dataset,
        "passed": modes_ok,
        "modes": mode_rows,
        "sanitizers": {
            "compiled": sanitizer_compile["ok"],
            "passed": sanitizer_ok,
            "status": sanitizer_status,
            "returncode": sanitizer_run.returncode if sanitizer_run is not None else None,
            "diagnostic": (
                (sanitizer_run.stderr + sanitizer_run.stdout)[-2000:]
                if sanitizer_run is not None else sanitizer_compile["diagnostic"]
            ),
        },
    }


def _benchmark_compiler(
    compiler: str,
    original: Path,
    candidate: Path,
    *,
    root: Path,
    samples: int,
    dataset: str,
    work: Path,
    target_isa: str,
) -> dict[str, Any]:
    original_exe = work / "original-time"
    candidate_exe = work / "candidate-time"
    left = _compile(
        compiler, original, original_exe, root=root, dataset=dataset, timing=True,
        source_include_dir=original.parent, target_isa=target_isa,
    )
    right = _compile(
        compiler, candidate, candidate_exe, root=root, dataset=dataset, timing=True,
        source_include_dir=original.parent, target_isa=target_isa,
    )
    if not left["ok"] or not right["ok"]:
        return {
            "config": _compiler_label(compiler), "valid": False,
            "reason": "compile_failed", "diagnostic": left["diagnostic"] + right["diagnostic"],
        }
    _timing(original_exe)
    _timing(candidate_exe)
    original_samples: list[float] = []
    candidate_samples: list[float] = []
    for index in range(samples):
        # Alternate the order to reduce systematic thermal/frequency bias.
        if index % 2:
            candidate_value = _timing(candidate_exe)
            original_value = _timing(original_exe)
        else:
            original_value = _timing(original_exe)
            candidate_value = _timing(candidate_exe)
        original_samples.append(original_value)
        candidate_samples.append(candidate_value)
    return {
        "config": _compiler_label(compiler), "valid": True,
        **summarize_paired_timings(original_samples, candidate_samples),
    }


def _compiler_label(compiler: str) -> str:
    return "GCC -O3" if Path(compiler).name.startswith("gcc") else "Clang -O3"


def evaluate(
    *,
    root: Path,
    manifest_path: Path,
    candidate_dir: Path,
    samples: int,
    benchmark_dataset: str,
    min_speedup: float,
    max_cv: float,
    case_ids: tuple[str, ...] = (),
    target_isa: str = "native",
    correctness_dataset: str = "MINI",
) -> dict[str, Any]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    generation = json.loads((candidate_dir / "summary.json").read_text(encoding="utf-8"))
    cases = {item["id"]: item for item in manifest["cases"]}
    gcc = _compiler_path("gcc")
    clang = (
        _compiler_path("clang")
        or _compiler_path("clang-14")
        or _compiler_path("clang++")
    )
    compilers = [item for item in (gcc, clang) if item]
    rows: list[dict[str, Any]] = []
    for generated in generation["cases"]:
        if not generated.get("generated"):
            continue
        if case_ids and generated["id"] not in case_ids:
            continue
        case = cases[generated["id"]]
        print(f"[polybench-eval] {generated['id']}: verification", flush=True)
        original = root / case["source"]["file"]
        candidate = candidate_dir / generated["file"]
        family = case["memory_vector_plan"]["family"]
        tolerance = 1e-8 if family in {"reduction", "reverse_reduction"} else 0.0
        correctness: list[dict[str, Any]] = []
        benchmarks: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="issavct-polybench-") as directory:
            base = Path(directory)
            for compiler_index, compiler in enumerate(compilers):
                compiler_dir = base / str(compiler_index)
                compiler_dir.mkdir()
                correctness.append(_correctness_for_compiler(
                    compiler, original, candidate, root=root,
                    alias_guarded=bool(generated["alias_guarded"]),
                    relative_tolerance=tolerance, work=compiler_dir,
                    target_isa=target_isa, dataset=correctness_dataset,
                ))
            compiler_semantics_verified = (
                len(compilers) == 2 and all(item["passed"] for item in correctness)
            )
            sanitizer_verified = (
                len(compilers) == 2 and all(
                    item["sanitizers"]["passed"] for item in correctness
                )
            )
            verified = compiler_semantics_verified and sanitizer_verified
            if verified:
                print(f"[polybench-eval] {generated['id']}: benchmark", flush=True)
                for compiler_index, compiler in enumerate(compilers):
                    compiler_dir = base / f"bench-{compiler_index}"
                    compiler_dir.mkdir()
                    benchmarks.append(_benchmark_compiler(
                        compiler, original, candidate, root=root,
                        samples=samples, dataset=benchmark_dataset,
                        work=compiler_dir, target_isa=target_isa,
                    ))
        benchmark_result: dict[str, Any] = {
            "success": verified and all(item.get("valid") for item in benchmarks),
            "validation_passed": verified,
            "results": benchmarks,
            "verification_coverage": {
                "gcc_and_clang_semantics": compiler_semantics_verified,
                "asan_and_ubsan": sanitizer_verified,
                "sanitizer_compilers": [
                    item["compiler"] for item in correctness
                    if item["sanitizers"]["passed"]
                ],
            },
            "alias_guard": {
                "required": bool(generated["alias_guarded"]),
                "range_proof": bool(generated["alias_guarded"]),
                "fast_path_verified": verified,
                "fallback_path_verified": verified and bool(generated["alias_guarded"]),
                "method": "normal_input_plus_forced_fallback",
            },
        }
        selected, decision = strict_benchmark_decision(
            benchmark_result, min_speedup=min_speedup,
            max_cv=max_cv, min_samples=samples,
        )
        semantics_ok = all(item["passed"] for item in correctness)
        if selected:
            outcome = "selected"
        elif verified and decision.startswith("no_confident_gain"):
            outcome = "verified_no_gain"
        elif verified and decision.startswith("unstable_cv"):
            outcome = "benchmark_unstable"
        elif verified:
            outcome = "verified_not_selected"
        elif not semantics_ok:
            outcome = "correctness_failed"
        elif any(item["sanitizers"]["status"] == "candidate_failed"
                 for item in correctness):
            outcome = "sanitizer_candidate_failed"
        elif any(item["sanitizers"]["status"] == "timeout"
                 for item in correctness):
            outcome = "sanitizer_timeout"
        elif any(item["sanitizers"]["status"] == "unresolved_runtime_failure"
                 for item in correctness):
            outcome = "sanitizer_unresolved_runtime_failure"
        else:
            outcome = "sanitizer_infrastructure_failed"
        rows.append({
            "id": generated["id"], "family": family,
            "verified": verified, "correctness": correctness,
            "benchmark": benchmark_result, "selected": selected,
            "decision": decision,
            "outcome": outcome,
        })
        print(
            f"[polybench-eval] {generated['id']}: "
            f"verified={verified} decision={decision}",
            flush=True,
        )
    return {
        "schema_version": 1,
        "samples": samples,
        "benchmark_dataset": benchmark_dataset,
        "target_isa": target_isa,
        "correctness_dataset": correctness_dataset,
        "min_speedup": min_speedup,
        "max_cv": max_cv,
        "compiler_count": len(compilers),
        "total": len(rows),
        "verified": sum(item["verified"] for item in rows),
        "selected": sum(item["selected"] for item in rows),
        "outcomes": {
            outcome: sum(item["outcome"] == outcome for item in rows)
            for outcome in sorted({item["outcome"] for item in rows})
        },
        "cases": rows,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("examples/polybench"))
    parser.add_argument("--manifest", type=Path, default=Path("eval/polybench/manifest.json"))
    parser.add_argument("--candidate-dir", type=Path, default=Path("work/polybench-candidates"))
    parser.add_argument("--output", type=Path, default=Path("work/polybench-eval.json"))
    parser.add_argument("--samples", type=int, default=15)
    parser.add_argument(
        "--benchmark-dataset", choices=("MINI", "SMALL", "MEDIUM", "LARGE"),
        default="MEDIUM",
    )
    parser.add_argument("--min-speedup", type=float, default=1.02)
    parser.add_argument("--max-cv", type=float, default=0.10)
    parser.add_argument("--target-isa", choices=("native", "avx2"), default="native")
    parser.add_argument(
        "--correctness-dataset", choices=("MINI", "SMALL", "MEDIUM", "LARGE"),
        default="MINI",
    )
    parser.add_argument(
        "--case", action="append", dest="case_ids", default=[],
        help="evaluate only the named generated case (repeatable)",
    )
    args = parser.parse_args(argv)
    if args.samples < 3:
        parser.error("--samples must be at least 3")
    result = evaluate(
        root=args.root.resolve(), manifest_path=args.manifest.resolve(),
        candidate_dir=args.candidate_dir.resolve(), samples=args.samples,
        benchmark_dataset=args.benchmark_dataset,
        min_speedup=args.min_speedup, max_cv=args.max_cv,
        case_ids=tuple(dict.fromkeys(args.case_ids)), target_isa=args.target_isa,
        correctness_dataset=args.correctness_dataset,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("total", "verified", "selected")}, indent=2))
    return 0 if result["compiler_count"] == 2 else 2


if __name__ == "__main__":
    raise SystemExit(main())
