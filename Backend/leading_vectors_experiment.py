"""Checked, standalone factorial MVV experiment; not a production rewrite route."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sys
import tempfile
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from statistics import median

from .benchmark_stats import summarize_paired_timings
from .benchmarker import BenchmarkStageError, validate_benchmark_source
from .checked_compiler_feedback import _version
from .checked_leading_vectors import (
    ATOL, RTOL, analyze_leading_vectors, build_leading_vectors_candidate,
    discover_leading_vectors_plans,
)
from .leading_vectors_runner import FLAGS, _rename_kernel
from .checked_transformations import PlanRejected
from .row_scenario import build_row_scenario

VARIANTS = ("scalar", "U1", "U4", "M1", "M4", "N1", "N4")
PAIRS = {
    "mvv_one_accumulator": ("U1", "M1", "controlled"),
    "mvv_four_accumulators": ("U4", "M4", "controlled"),
    "accumulators_without_mvv": ("U1", "U4", "controlled"),
    "accumulators_with_mvv": ("M1", "M4", "controlled"),
    "practical_one_accumulator": ("N1", "M1", "practical"),
    "practical_four_accumulators": ("N4", "M4", "practical"),
    "reuse_one_accumulator": ("M1", "M1_reused", "reuse_compute_only"),
    "reuse_four_accumulators": ("M4", "M4_reused", "reuse_compute_only"),
    "natural_to_production_one": ("N1", "production", "production_practical"),
    "natural_to_production_four": ("N4", "production", "production_practical"),
    **{f"original_to_{v}": ("scalar", v, "total") for v in VARIANTS[1:]},
}


def build_experiment_source(source: str, *, samples: int = 15, quick: bool = False, reuse: bool = False) -> str:
    if type(samples) is not int or not 9 <= samples <= 51 or samples % 2 == 0:
        raise ValueError("samples must be odd and between 9 and 51")
    if type(quick) is not bool:
        raise ValueError("quick must be boolean")
    validate_benchmark_source(source)
    plan, = discover_leading_vectors_plans(source)
    shape = analyze_leading_vectors(source)
    if shape.scalar_type!="double" or shape.embedded:
        raise PlanRejected("experiment_shape","factorial experiment requires an isolated double kernel")
    if build_row_scenario(shape, plan.source_sha256)["explicit"]:
        raise PlanRejected("experiment_shape", "factorial experiment requires direct independent parameter bindings")
    candidate = build_leading_vectors_candidate(source, plan)

    def renamed(code, name):
        return _rename_kernel(code,source,shape,name)

    candidate = candidate.replace("/* ISAC_MVV_FAST_PATH */", "\n#ifdef EXP_VERIFY\n++production_fast;\n#endif\n")
    candidate = candidate.replace("/* ISAC_MVV_FALLBACK */", "\n#ifdef EXP_VERIFY\n++production_fallback;\n#endif\n")
    roles = dict(zip((shape.matrix, shape.vector, shape.rows, shape.lda, shape.start, shape.upper, shape.gamma),
                     ("a", "v", "rows", "lda", "start", "n", "gamma")))
    args = ", ".join(roles[name] for name in shape.parameter_order)
    template = (Path(__file__).resolve().parents[1] / "eval/leading_vectors_experiment.cpp").read_text(encoding="utf-8")
    if reuse:
        replacement = (Path(__file__).resolve().parents[1]/"eval/leading_vectors_reuse.cpp").read_text(encoding="utf-8")
        template = template[:template.index("static void bench() {")]+replacement+template[template.index("int main(int argc,char**)"):]
    replacements = {
        "// @@SOURCE_KERNELS@@": renamed(source, "exp_original_source") + "\n" + renamed(candidate, "exp_production_source"),
        "// @@SCALAR_CALL@@": f"exp_original_source({args});",
        "// @@PRODUCTION_CALL@@": f"exp_production_source({args});",
        "@@QUICK@@": "true" if quick else "false",
        "@@SAMPLES@@": str(samples),
    }
    # Single substitution pass: caller identifiers/comments are never placeholders.
    return re.sub("|".join(re.escape(k) for k in replacements),
                  lambda match: replacements[match.group()], template)


def summarize_measurement(measurement: dict) -> dict:
    samples = measurement["samples_us"]
    required = set(VARIANTS) | {"prepare", "M1_reused", "M4_reused", "production"}
    if set(samples) != required or any(len(v) != len(samples["scalar"]) for v in samples.values()):
        raise ValueError("incomplete factorial benchmark channels")
    if not samples["scalar"] or any(not math.isfinite(v) or v < 0 for values in samples.values() for v in values):
        raise ValueError("benchmark durations must be nonnegative finite numbers")
    medians = {name: median(values) for name, values in samples.items()}
    comparisons = {}
    for key, (reference, candidate, kind) in PAIRS.items():
        invalid_count = sum(a == 0 or b == 0 for a,b in zip(samples[reference], samples[candidate]))
        if invalid_count:
            comparisons[key] = {"reference": reference, "candidate": candidate, "kind": kind,
                                "gain_status": "timer_resolution", "valid": False,
                                "sample_count": len(samples[reference]), "invalid_sample_count": invalid_count,
                                "speedup": None, "speedup_ci_low": None, "speedup_ci_high": None}
            continue
        stats = summarize_paired_timings(samples[reference], samples[candidate])
        stats = {k: v for k, v in stats.items() if not k.endswith("_samples") and not k.endswith("_samples_us")}
        if min(medians[reference], medians[candidate]) < 1.0:
            status = "clock_limited"
        elif stats["speedup_cv"] > 0.10:
            status = "unstable"
        elif stats["speedup_ci_low"] > 1.0:
            status = "confirmed_gain"
        elif stats["speedup_ci_high"] < 1.0:
            status = "confirmed_slowdown"
        else:
            status = "no_confirmed_difference"
        comparisons[key] = {"reference": reference, "candidate": candidate, "kind": kind,
                            "gain_status": status, "valid": True, **stats}
    return {**measurement, "median_us": medians, "comparisons": comparisons,
            "preparation_fraction_of_M1": medians["prepare"] / medians["M1"] if medians["M1"] else None,
            "preparation_fraction_of_M4": medians["prepare"] / medians["M4"] if medians["M4"] else None}


def summarize_report(report: dict) -> str:
    lines = ["# Сравнение МВВ с SIMD", "", f"Исходник SHA-256: `{report['source_sha256']}`.", "",
             "Отношение времени reference/candidate; >1 означает ускорение candidate.",
             "U/M — контроль с согласованными блоками; N/M — практическое сравнение.",
             "M включает подготовку. Результаты относятся к этой среде и тестовым входам.", "",
             "| Компилятор | Сравнение | Геометрий | Выигрыш | Замедление | Нет различия | Шум | <1 мкс | Нули таймера | Диапазон стабильных speedup |",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|---|" ]
    for compiler in report["toolchain"]:
        rows = [m for m in report["measurements"] if m["compiler"] == compiler]
        for key in (*tuple(PAIRS)[:6], "natural_to_production_one", "natural_to_production_four"):
            values = [m["comparisons"][key] for m in rows]
            counts = Counter(v["gain_status"] for v in values)
            speedups = [v["speedup"] for v in values if v["gain_status"] in
                        {"confirmed_gain", "confirmed_slowdown", "no_confirmed_difference"}]
            speedup_range = f"{min(speedups):.3f}–{max(speedups):.3f}" if speedups else "не измерено"
            ref, cand, _ = PAIRS[key]
            lines.append(f"| {compiler} | {ref}/{cand} | {len(values)} | {counts['confirmed_gain']} | "
                         f"{counts['confirmed_slowdown']} | {counts['no_confirmed_difference']} | "
                         f"{counts['unstable']} | {counts['clock_limited']} | {counts['timer_resolution']} | {speedup_range} |")
        lines.extend(["", f"{compiler}: подготовка {min(m['median_us']['prepare'] for m in rows):.3f}–"
                      f"{max(m['median_us']['prepare'] for m in rows):.3f} мкс.", ""])
    lines.extend(["Проверки:", ""])
    for check in report["verification"]:
        v = check["optimized"]
        lines.append(f"- {check['compiler']}: {v['cases']} случаев в optimized и ASan/UBSan; "
                     f"{v['controlled_pair_checks']} сравнений U/M; {v['production_checks']} сравнений M1 с production; "
                     f"{v['reused_checks']} проверок готового workspace.")
    lines.extend(["", "## Все измерения", "",
                  "| Компилятор | rows | n | lda | start | offset A/u | U1/M1 | U4/M4 | N1/M1 | N4/M4 | Подготовка, мкс |",
                  "|---|---:|---:|---:|---:|---|---|---|---|---|---:|"])
    for m in report["measurements"]:
        cells = []
        for key in ("mvv_one_accumulator", "mvv_four_accumulators", "practical_one_accumulator", "practical_four_accumulators"):
            p = m["comparisons"][key]
            cells.append(f"{p['speedup']:.3f} [{p['speedup_ci_low']:.3f}, {p['speedup_ci_high']:.3f}] {p['gain_status']}"
                         if p["speedup"] is not None else "timer_resolution")
        lines.append(f"| {m['compiler']} | {m['rows']} | {m['n']} | {m['lda']} | {m['start']} | "
                     f"{m['matrix_offset']}/{m['vector_offset']} | " + " | ".join(cells) + f" | {m['median_us']['prepare']:.3f} |")
    return "\n".join(lines) + "\n"


def run_experiment(engine, source: str, *, samples: int = 15, quick: bool = False, artifacts: Path | None = None, reuse: bool = False) -> dict:
    suite = build_experiment_source(source, samples=samples, quick=quick,reuse=reuse)
    plan, = discover_leading_vectors_plans(source)
    compilers = (("GCC", "g++"), ("Clang", "clang++"))
    if any(shutil.which(binary) is None for _, binary in compilers):
        raise BenchmarkStageError("compile", "experiment requires GCC and Clang")
    if artifacts:
        artifacts.mkdir(parents=True, exist_ok=True)
        (artifacts / "experiment.cpp").write_text(suite, encoding="utf-8")
    environment = {"cpu_model": None, "affinity": None, "cpu_quota": None}
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.exists():
        match = re.search(r"^model name\s*:\s*(.+)$", cpuinfo.read_text(), re.M)
        if match:
            environment["cpu_model"] = match.group(1)
    if hasattr(os, "sched_getaffinity"):
        environment["affinity"] = sorted(os.sched_getaffinity(0))
    quota = Path("/sys/fs/cgroup/cpu.max")
    if quota.exists():
        environment["cpu_quota"] = quota.read_text().strip()
    result = {"schema_version": 1, "success": False, "source_sha256": plan.source_sha256,
              "original_source": source,
              "plan": asdict(plan), "experiment_source": suite,
              "experiment_source_sha256": hashlib.sha256(suite.encode()).hexdigest(),
              "numeric_policy": {"absolute_tolerance": ATOL, "relative_tolerance": RTOL},
              "environment": environment, "samples": samples, "quick": quick,
              "preparation_in_full_timing": True, "cache_policy": "warm, input restored outside timer",
              "controlled_matrix_addresses": "aligned; U reads original vector with loadu",
              "verification": [], "toolchain": {}, "simd_evidence": [], "measurements": []}
    result["experiment_kind"] = "reuse_batches" if reuse else "factorial"
    result["preparation_in_batch"] = reuse
    with tempfile.TemporaryDirectory(prefix="isac-mvv-comparison-") as directory:
        cwd = Path(directory)
        if os.name == "posix" and engine.sandbox_uid is not None:
            os.chown(cwd, engine.sandbox_uid, engine.sandbox_gid or engine.sandbox_uid)

        def run(command, *, stage="compile", timeout=120, memory=1024*1024*1024):
            completed = engine._run_process(command, cwd=cwd, timeout=timeout, memory_limit=memory, cpu_limit=timeout)
            if completed.returncode:
                raise BenchmarkStageError(stage, (completed.stderr or completed.stdout)[-4000:])
            return completed.stdout

        probe = cwd / "cpu.cpp"
        probe.write_text('int main(){return __builtin_cpu_supports("avx2")?0:1;}')
        run(["g++", str(probe), "-o", str(cwd / "cpu")])
        run([str(cwd / "cpu")], stage="cpu")
        wrapper = cwd / "experiment.cpp"
        wrapper.write_text(suite, encoding="utf-8")
        for name, binary in compilers:
            print(f"{name}: compiling and validating all variants", file=sys.stderr, flush=True)
            result["toolchain"][name] = {"version": _version(binary), "flags": list(FLAGS)}
            exe = cwd / name
            run([binary, *FLAGS, "-DEXP_VERIFY", str(wrapper), "-o", str(exe)])
            checked = json.loads(run([str(exe)], stage="correctness", timeout=180))
            sanitizer = cwd / f"{name}-sanitizer"
            run([binary, "-O1", "-mavx2", "-std=c++17", "-ffp-contract=off", "-DEXP_VERIFY",
                 "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-omit-frame-pointer",
                 "-fno-pie", "-no-pie", str(wrapper), "-o", str(sanitizer)])
            sanitized = json.loads(run([str(sanitizer)], stage="sanitizer", memory=None, timeout=180))
            for check in (checked, sanitized):
                if check.get("verified") is not True or not check.get("fast_cases") or not check.get("fallback_cases"):
                    raise BenchmarkStageError("correctness", "incomplete geometry/path verification")
                if check.get("controlled_pair_checks") != 2*check["cases"] or check.get("production_checks") != check["cases"]:
                    raise BenchmarkStageError("correctness", "missing matched-reduction/production checks")
                if check.get("reused_checks") != 2*check["fast_cases"]:
                    raise BenchmarkStageError("correctness", "missing prepared-workspace checks")
            result["verification"].append({"compiler": name, "optimized": checked, "asan_ubsan": sanitized})
            assembly = cwd / f"{name}.s"
            run([binary, *FLAGS, "-S", str(wrapper), "-o", str(assembly)])
            asm = assembly.read_text()
            evidence = {}
            for variant in VARIANTS[1:]:
                match = re.search(r"^exp_"+variant+r":.*?(?=^\s*\.size\s+exp_"+variant+r"[,\s])", asm, re.M | re.S)
                body = match.group() if match else ""
                operations = [op for op in ("vmulpd", "vaddpd", "vsubpd") if re.search(r"\b"+op+r"\b[^\n]*%ymm", body)]
                if len(operations) != 3:
                    raise BenchmarkStageError("simd", f"{name}/{variant}: missing AVX2 dot/update operations")
                if re.search(r"\bvfm\w+", body):
                    raise BenchmarkStageError("simd", f"{name}/{variant}: unexpected FMA")
                evidence[variant] = {"instructions": operations, "assembly_sha256": hashlib.sha256(body.encode()).hexdigest()}
            result["simd_evidence"].append({"compiler": name, "variants": evidence})
            if artifacts:
                shutil.copyfile(assembly, artifacts / f"{name}.s")
            print(f"{name}: timing full calls, preparation and reused workspaces", file=sys.stderr, flush=True)
            timed = cwd / f"{name}-timed"
            run([binary, *FLAGS, str(wrapper), "-o", str(timed)])
            measurements = json.loads(run([str(timed), "bench"], stage="benchmark", timeout=180))
            for m in measurements:
                if reuse:
                    from .leading_vectors_conditions import summarize_reuse_measurement
                    summary = summarize_reuse_measurement(m)
                else:
                    summary = summarize_measurement(m)
                result["measurements"].append({"compiler": name, **summary})
    result.update(success=True, validation_passed=True)
    return result
