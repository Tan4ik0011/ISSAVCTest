"""Isolated, exact-float PolyBench trial of a fixed fifteen-kernel cohort."""

from __future__ import annotations

import argparse
import hashlib
import math
import os
import re
import shutil
import statistics
import struct
import subprocess
import time
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.benchmark_stats import summarize_paired_timings

CASES = (
    "gemm",
    "2mm",
    "3mm",
    "symm",
    "syrk",
    "syr2k",
    "trmm",
    "atax",
    "bicg",
    "mvt",
    "gemver",
    "gesummv",
    "jacobi-2d",
    "seidel-2d",
    "fdtd-2d",
)
FLAGS = (
    "-x",
    "c",
    "-std=c99",
    "-O3",
    "-mavx2",
    "-fno-fast-math",
    "-ffp-contract=off",
    "-fopenmp-simd",
    "-DDATA_TYPE_IS_FLOAT",
)
VALUE = re.compile(
    r"(?<![\w.])[-+]?(?:0x[0-9a-f]+(?:\.[0-9a-f]*)?p[-+]?\d+|inf|nan)(?![\w.])", re.I
)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def instrument(source):
    """Dump exact float values and retain the measured target as a separate function."""
    source, count = re.subn(
        r"\bvoid\s+(kernel_\w+)\s*\(", r"__attribute__((noinline)) void \1(", source
    )
    if count != 1 or "DATA_PRINTF_MODIFIER" not in source:
        raise ValueError("Expected one PolyBench kernel and complete live-out printer")
    source = source.replace("DATA_PRINTF_MODIFIER", '"%a "')
    arrays = array_shapes(source)
    if arrays:
        profile, dumps = array_instrumentation(arrays)
        if (
            source.count("polybench_start_instruments;") != 1
            or source.count("polybench_print_instruments;") != 1
        ):
            raise ValueError("Expected unique instrumentation boundaries")
        source = source.replace(
            "polybench_start_instruments;", profile + "\npolybench_start_instruments;"
        )
        source = source.replace(
            "polybench_print_instruments;", "polybench_print_instruments;\n" + dumps
        )
    return source


def array_shapes(source):
    arrays = []
    for dimensions, arguments in re.findall(
        r"POLYBENCH_([12])D_ARRAY_DECL\s*\(([^;]+?)\)\s*;", source
    ):
        parts = [p.strip() for p in arguments.split(",")]
        count = int(dimensions)
        if len(parts) != 2 + 2 * count or parts[1] != "DATA_TYPE":
            raise ValueError("Unsupported main array declaration")
        arrays.append((parts[0], parts[-count:]))
    return arrays


def array_instrumentation(arrays):
    profiles = ["#if ISAC_INPUT_PROFILE == 1 || ISAC_INPUT_PROFILE == 2"]
    dumps = ["#ifdef POLYBENCH_DUMP_ARRAYS", 'fprintf(stderr,"ISAC_ALL_BEGIN\\n");']
    for name, dimensions in arrays:
        indices = [f"isac_idx_{d}" for d in range(len(dimensions))]
        header = " ".join(
            f"for(int {i}=0;{i}<({size});++{i})"
            for i, size in zip(indices, dimensions, strict=True)
        )
        access = f"(POLYBENCH_ARRAY({name}))" + "".join(f"[{i}]" for i in indices)
        parity = " + ".join(indices)
        profiles.append(
            header
            + " {\n#if ISAC_INPUT_PROFILE == 1\n"
            + access
            + f" = (({parity}) % 2) ? -0.0f : 0.0f;\n#else\n"
            + access
            + f" = (({parity}) % 2 ? -1.0f : 1.0f) "
            + f"* (1 + (({parity}) % 17)) / 16.0f;\n#endif\n}}"
        )
        dumps.append(header + ' fprintf(stderr,"%a ",(double)(' + access + "));\n")
    profiles.append("#endif")
    dumps += ['fprintf(stderr,"\\nISAC_ALL_END\\n");', "#endif"]
    return "\n".join(profiles), "\n".join(dumps)


def output_values(output):
    if "ISAC_ALL_BEGIN\n" in output:
        if "ISAC_ALL_END" not in output:
            raise ValueError("Incomplete all-array output")
        output = output.split("ISAC_ALL_BEGIN\n", 1)[1].split("ISAC_ALL_END", 1)[0]
    elif "==BEGIN DUMP_ARRAYS==" not in output or "==END   DUMP_ARRAYS==" not in output:
        raise ValueError("Missing full live-out dump markers")
    values = []
    for token in VALUE.findall(output):
        value = float.fromhex(token)
        values.append("nan" if math.isnan(value) else struct.pack("!f", value).hex())
    if not values:
        raise ValueError("No exact hexadecimal output values")
    return values


def compare_outputs(reference, candidate):
    left, right = output_values(reference), output_values(candidate)
    if len(left) != len(right):
        return {
            "passed": False,
            "reason": "output_count",
            "reference": len(left),
            "candidate": len(right),
        }
    for index, (a, b) in enumerate(zip(left, right, strict=True)):
        if a != b:
            return {
                "passed": False,
                "reason": "float_bits",
                "index": index,
                "reference_bits": a,
                "candidate_bits": b,
            }
    return {
        "passed": True,
        "values_compared": len(left),
        "comparison": "exact_float_bits_NaN_class",
    }


def discover(root, case):
    paths = list(root.rglob(case + ".c"))
    if len(paths) != 1:
        raise ValueError(f"Expected one upstream source for {case}, found {len(paths)}")
    return paths[0]


def _limits():
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (120, 120))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def process(args, log, timeout=120):
    if os.name != "posix" or not Path("/.dockerenv").is_file():
        raise RuntimeError("Native work must execute inside the existing isolated runner")
    completed = subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        env={**os.environ, "OMP_NUM_THREADS": "1"},
        preexec_fn=_limits,
    )
    write_json(
        log,
        {
            "args": args,
            "returncode": completed.returncode,
            "stdout": completed.stdout,
            "stderr": completed.stderr,
        },
    )
    if completed.returncode:
        raise RuntimeError(
            f"Native process failed ({completed.returncode}); see {log.name}"
        )
    return completed


def compile_source(
    compiler,
    source,
    executable,
    root,
    includes,
    folder,
    name,
    dataset="MINI",
    dump=False,
    timing=False,
    sanitizer=False,
    assembly=False,
    profile=0,
):
    utilities = folder.parent.parent / "utilities"
    if not utilities.is_dir():
        raise ValueError(f"Missing frozen utilities copied from {root}")
    args = [
        "clang++" if compiler == "clang" else compiler,
        *FLAGS,
        f"-D{dataset}_DATASET",
        "-I",
        str(utilities),
        "-I",
        str(includes),
        f"-DISAC_INPUT_PROFILE={profile}",
    ]
    if dump:
        args.append("-DPOLYBENCH_DUMP_ARRAYS")
    if timing:
        args.append("-DPOLYBENCH_TIME")
    if sanitizer:
        args += [
            "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
            "-fno-omit-frame-pointer",
            "-fno-pie",
            "-no-pie",
        ]
    if assembly:
        args += ["-S", str(source), "-o", str(executable)]
    else:
        args += [
            str(source),
            str(utilities / "polybench.c"),
            "-lm",
            "-o",
            str(executable),
        ]
    process(args, folder / (name + "-compile.json"))


def assembly_inventory(path):
    text = path.read_text()
    targets = re.findall(
        r"(?m)^(kernel_[\w.]+):[^\n]*\n(.*?)^\s*\.size\s+\1\s*,", text, re.S
    )
    body = "\n".join(t[1] for t in targets)
    ops = [
        line.strip()
        for line in body.splitlines()
        if re.search(
            r"\bv?(?:add|sub|mul|div|min|max|sqrt|blend|cmp)[a-z0-9_]*p[sd]\b", line
        )
        and re.search(r"%[xy]mm\d+", line)
    ]
    return {
        "target_symbols": [t[0] for t in targets],
        "packed_compute_count": len(ops),
        "examples": ops[:12],
        "scope": "target instructions only; runtime path requires review",
    }


def timing(executable, folder, name):
    output = process([str(executable)], folder / (name + ".json")).stdout.strip()
    value = float(output.splitlines()[-1]) * 1e6
    if not math.isfinite(value) or value <= 0:
        raise ValueError("Insufficient timer resolution; no valid timing")
    return value


def run_case(root, output, case, candidate_dir):
    folder = output / case
    if folder.exists():
        raise ValueError("Existing dispatch is not automatically repeated")
    folder.mkdir()
    started = time.monotonic()
    row = {"case": case, "status": "started", "compilers": []}
    try:
        upstream = discover(root, case)
        original = upstream.read_text()
        supplied = candidate_dir / (case + ".c") if candidate_dir else None
        candidate = supplied.read_text() if supplied and supplied.is_file() else None
        if candidate is not None and array_shapes(candidate) != array_shapes(original):
            raise ValueError("Candidate changed observed array declarations")
        if candidate == original:
            candidate = None
        row.update(
            candidate_provided=candidate is not None,
            upstream_sha256=sha(upstream),
            header_sha256=sha(upstream.with_suffix(".h")),
            source_file=upstream.relative_to(root).as_posix(),
        )
        (folder / "upstream.c").write_text(original)
        if candidate is not None:
            (folder / "generated.c").write_text(candidate)
            row["generated_sha256"] = sha(folder / "generated.c")
        left = folder / "original.c"
        right = folder / "candidate.c"
        left.write_text(instrument(original))
        right.write_text(instrument(candidate if candidate is not None else original))
        row.update(
            instrumented_source_sha256=sha(left), instrumented_candidate_sha256=sha(right)
        )
        for compiler in ("gcc", "clang"):
            work = folder / compiler
            work.mkdir()
            current = {"compiler": compiler, "correctness": []}
            row["compilers"].append(current)
            try:
                for dataset, profile in (
                    ("MINI", 0),
                    ("MINI", 1),
                    ("MINI", 2),
                    ("SMALL", 0),
                ):
                    dumps = []
                    for label, source in (("original", left), ("candidate", right)):
                        name = dataset + f"-p{profile}-" + label
                        executable = work / name
                        compile_source(
                            compiler,
                            source,
                            executable,
                            root,
                            upstream.parent,
                            work,
                            name,
                            dataset,
                            dump=True,
                            profile=profile,
                        )
                        dumps.append(
                            process([str(executable)], work / (name + "-run.json")).stderr
                        )
                    comparison = compare_outputs(*dumps)
                    current["correctness"].append(
                        {"dataset": dataset, "profile": profile, **comparison}
                    )
                for label, source in (("original", left), ("candidate", right)):
                    if label == "candidate" and candidate is None:
                        continue
                    executable = work / ("san-" + label)
                    compile_source(
                        compiler,
                        source,
                        executable,
                        root,
                        upstream.parent,
                        work,
                        "san-" + label,
                        dump=True,
                        sanitizer=True,
                    )
                    process([str(executable)], work / ("san-" + label + "-run.json"))
                current["sanitizers_passed"] = True
                for label, source in (("original", left), ("candidate", right)):
                    if label == "candidate" and candidate is None:
                        continue
                    asm = work / (label + ".s")
                    compile_source(
                        compiler,
                        source,
                        asm,
                        root,
                        upstream.parent,
                        work,
                        label + "-asm",
                        "SMALL",
                        assembly=True,
                    )
                    current[label + "_emission"] = assembly_inventory(asm)
                current["full_correct_for_tested_inputs"] = all(
                    c["passed"] for c in current["correctness"]
                )
                if current["full_correct_for_tested_inputs"]:
                    binaries = {}
                    for label, source in (("original", left), ("candidate", right)):
                        if label == "candidate" and candidate is None:
                            continue
                        binary = work / ("time-" + label)
                        compile_source(
                            compiler,
                            source,
                            binary,
                            root,
                            upstream.parent,
                            work,
                            "time-" + label,
                            "SMALL",
                            timing=True,
                        )
                        binaries[label] = binary
                    if candidate is None:
                        values = [
                            timing(binaries["original"], work, f"baseline-{i}")
                            for i in range(5)
                        ]
                        current["baseline_us"] = statistics.median(values)
                        current["baseline_samples_us"] = values
                    else:
                        phases = []
                        for phase in (0, 1):
                            values = {"original": [], "candidate": []}
                            for i in range(15):
                                order = (
                                    ("original", "candidate")
                                    if (i + phase) % 2 == 0
                                    else ("candidate", "original")
                                )
                                for label in order:
                                    values[label].append(
                                        timing(
                                            binaries[label],
                                            work,
                                            f"phase{phase}-{i}-{label}",
                                        )
                                    )
                            stats = summarize_paired_timings(
                                values["original"], values["candidate"]
                            )
                            phases.append({"phase": phase, **stats})
                        current["timings"] = phases
            except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                current["error"] = f"{type(exc).__name__}: {exc}"
            write_json(folder / "progress.json", row)
        row["status"] = "finished"
        row["correct_for_tested_inputs"] = all(
            c.get("full_correct_for_tested_inputs") and not c.get("error")
            for c in row["compilers"]
        )
        row["outcome"] = (
            "candidate_evaluated"
            if candidate is not None
            else "unsupported_no_candidate_baseline_only"
        )
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        row.update(status="stand_error", error=f"{type(exc).__name__}: {exc}")
    row["wall_seconds"] = time.monotonic() - started
    write_json(folder / "result.json", row)
    return row


def instrument_timer(text):
    replacement = """static double rtclock()
{
#if defined(POLYBENCH_TIME) || defined(POLYBENCH_GFLOPS)
  struct timespec tp;
  if (clock_gettime(CLOCK_MONOTONIC, &tp) != 0) abort();
  return tp.tv_sec + tp.tv_nsec * 1.0e-9;
#else
  return 0;
#endif
}"""
    text, count = re.subn(
        r"static\s+double rtclock\(\)\s*\{.*?^\}",
        lambda _: replacement,
        text,
        flags=re.S | re.M,
    )
    if count != 1:
        raise ValueError("Expected exactly one upstream clock function")
    return (
        ("#define _POSIX_C_SOURCE 200809L\n#include <time.h>\n" + text)
        .replace("%0.6lf", "%0.12lf")
        .replace("%0.6f", "%0.12f")
    )


def run(root, output, candidates=None):
    root, output = root.resolve(), output.resolve()
    if output.exists():
        raise ValueError("Use a fresh experiment folder")
    output.mkdir(parents=True)
    shutil.copytree(root / "utilities", output / "utilities")
    timer = output / "utilities/polybench.c"
    timer.write_text(instrument_timer(timer.read_text()))
    manifest = {
        "cases": list(CASES),
        "flags": list(FLAGS),
        "dtype": "float32",
        "root": str(root),
        "files": {c: sha(discover(root, c)) for c in CASES},
        "utilities_sha256": sha(root / "utilities/polybench.c"),
        "header_sha256": sha(root / "utilities/polybench.h"),
        "harness_sha256": sha(__file__),
        "model_calls": 0,
        "scope": "MINI default/zeros/finite profiles and SMALL default; all arrays exact",
        "instrumented_utilities_sha256": sha(timer),
        "instrumentation": "exact %a dumps, noinline kernel, CLOCK_MONOTONIC timer equally",
        "observations": "All main DATA_TYPE arrays, not only original live-out printer",
        "correctness_cases": [["MINI", 0], ["MINI", 1], ["MINI", 2], ["SMALL", 0]],
        "input_profiles": {
            "0": "upstream",
            "1": "alternating signed zero",
            "2": "alternating bounded finite values",
        },
    }
    write_json(output / "protocol.json", manifest)
    rows = []
    for case in CASES:
        print(case, "started", flush=True)
        rows.append(run_case(root, output, case, candidates))
        write_json(output / "summary.json", {"cases": rows, "denominator": len(CASES)})
        print(
            case,
            rows[-1]["outcome"] if "outcome" in rows[-1] else rows[-1]["status"],
            flush=True,
        )
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--candidates", type=Path)
    args = parser.parse_args()
    run(args.root, args.output, args.candidates)
