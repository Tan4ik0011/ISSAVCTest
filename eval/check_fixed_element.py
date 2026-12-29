"""Reproduce compile and correctness checks for the fixed-element template.

Run inside the project toolchain image.  Polly is reported separately and is
never silently treated as a failed baseline when the pass is unavailable.
"""

from __future__ import annotations

import json
import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

from Backend.checked_transformations import apply_checked_plan, discover_fixed_element_plans
from Backend.checked_compiler_feedback import _candidate_loop_lines
from Backend.compiler_report import CompilerReportEngine, compiler_evidence_for_loop


CASES = {
    "midpoint": """void kernel(float* a, const float* b, int n) {
    for (int i = 0; i < n; ++i) { a[i] = a[n/2] + b[i]; }
}
""",
    "first_element": """void kernel(float* a, int n) {
    for (int i = 0; i < n; ++i) { a[i] = a[0]; }
}
""",
}

HARNESS = r"""
#include <cstdio>
#include <cstring>
#include <vector>
int main() {
    for (int n : {0, 1, 2, 3, 15, 16, 17, 63, 64, 65, 1024}) {
        for (int mode = 0; mode < 5; ++mode) {
            std::vector<float> x(3*n+32), y(3*n+32);
            for (size_t j = 0; j < x.size(); ++j)
                x[j] = float(int(j*17%101)-50) / 8.0f;
            y = x;
            int a_at = n+4+mode;
            int b_at = mode == 0 ? 0 : mode == 1 ? a_at :
                       mode == 2 ? a_at+1 : mode == 3 ? a_at-1 : a_at+n/2;
            int old_fast = fast_hits, old_fallback = fallback_hits;
            CALL_ORIGINAL
            CALL_CANDIDATE
            if (std::memcmp(x.data(), y.data(), x.size()*sizeof(float))) {
                std::printf("mismatch n=%d mode=%d\n", n, mode);
                return 1;
            }
            ASSERT_PATH
        }
    }
    return 0;
}
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--benchmark", action="store_true",
                        help="run the checked benchmark engine after the compiler probes")
    parser.add_argument("--fast-math", action="store_true",
                        help="also compile comparison harnesses with -ffast-math")
    args = parser.parse_args()
    results = []
    with tempfile.TemporaryDirectory(prefix="isac-fixed-") as directory:
        folder = Path(directory)
        clang = shutil.which("clang++")
        polly_available = False
        if clang:
            probe = subprocess.run(
                [clang, "-O3", "-std=c++17", "-mllvm", "-polly", "-x", "c++",
                 "-c", "/dev/null", "-o", str(folder / "polly_probe.o")],
                capture_output=True, text=True, timeout=30,
            )
            polly_available = probe.returncode == 0
        for case_name, source in CASES.items():
            plan, = discover_fixed_element_plans(source)
            candidate = apply_checked_plan(source, plan).code
            original = source.replace("void kernel(", "void original(")
            transformed = candidate.replace("void kernel(", "void transformed(")
            transformed = transformed.replace("/* ISAC_FIXED_FAST_PATH */",
                                              "/* ISAC_FIXED_FAST_PATH */ ++fast_hits;")
            transformed = transformed.replace("/* ISAC_FIXED_FALLBACK */",
                                              "/* ISAC_FIXED_FALLBACK */ ++fallback_hits;")
            calls = (
                ("original(x.data()+a_at, x.data()+b_at, n);",
                 "transformed(y.data()+a_at, y.data()+b_at, n);")
                if case_name == "midpoint" else
                ("original(x.data()+a_at, n);", "transformed(y.data()+a_at, n);")
            )
            harness = HARNESS.replace("CALL_ORIGINAL", calls[0]).replace("CALL_CANDIDATE", calls[1])
            path_checks = (
                'if (n > 0 && mode == 0 && fast_hits != old_fast + 1) return 2;\n'
                '            if (mode == 4 && fallback_hits != old_fallback + 1) return 3;'
                if case_name == "midpoint" else ""
            )
            harness = harness.replace("ASSERT_PATH", path_checks)
            for compiler in ("g++", "clang++"):
                binary = shutil.which(compiler)
                if binary is None:
                    results.append({"case": case_name, "compiler": compiler, "status": "not_run"})
                    continue
                path = folder / f"{case_name}_{compiler.replace('+', 'p')}.cpp"
                output = folder / f"{case_name}_{compiler.replace('+', 'p')}"
                path.write_text(original + "int fast_hits = 0, fallback_hits = 0;\n"
                                + transformed + harness, encoding="utf-8")
                build = subprocess.run(
                    [binary, "-O3", "-march=x86-64-v3", "-std=c++17",
                     *(["-ffast-math"] if args.fast_math else []), str(path), "-o", str(output)],
                    capture_output=True, text=True, timeout=60,
                )
                if build.returncode:
                    results.append({"case": case_name, "compiler": compiler,
                                    "status": "compile_failed", "detail": build.stderr[-600:]})
                    continue
                run = subprocess.run([str(output)], capture_output=True, text=True, timeout=30)
                results.append({"case": case_name, "compiler": compiler,
                                "status": "passed" if run.returncode == 0 else "mismatch",
                                "checks": 55, "detail": (run.stdout + run.stderr)[-300:]})
            if args.benchmark:
                from Backend.benchmarker import BenchmarkEngine, CompilerConfig
                from Backend.vector_verification_matrix import (
                    FloatingPointPolicy, default_vector_verification_matrix,
                )
                engine = BenchmarkEngine(performance_samples=9, adaptive_max_samples=9,
                                         benchmark_iterations=3)
                checked = engine.run(
                    source, candidate, checked_plan=plan,
                    verification_matrix=default_vector_verification_matrix(
                        floating_point_policy=FloatingPointPolicy.EXACT, max_ulp=None,
                    ),
                )
                results.append({
                    "case": case_name, "compiler": "checked_benchmark",
                    "status": "passed" if checked.get("validation_passed") is True else "failed",
                    "failure_stage": checked.get("failure_stage"),
                    "error": checked.get("error"),
                    "performance": [
                        {key: row.get(key) for key in (
                            "config", "speedup", "speedup_ci_low", "speedup_cv", "valid",
                        )} for row in checked.get("results", [])
                    ],
                })
            if polly_available:
                polly_flags = (
                    "-O3", "-march=native", "-std=c++17", "-mllvm", "-polly",
                    "-mllvm", "-polly-vectorizer=stripmine", "-fopenmp=libgomp",
                )
                reporter = CompilerReportEngine()
                reporter.compilers = [("Clang", "clang++", (
                    *polly_flags, "-Rpass=loop-vectorize",
                    "-Rpass-missed=loop-vectorize", "-Rpass-analysis=loop-vectorize",
                ))]
                old, = reporter.analyze(source)
                new, = reporter.analyze(candidate)
                start, end = _candidate_loop_lines(source, plan)
                old_ev = compiler_evidence_for_loop([old], start_line=2, end_line=2)
                new_ev = compiler_evidence_for_loop([new], start_line=start, end_line=end)
                item = {"case": case_name, "compiler": "Clang+Polly",
                        "status": "compiled" if old.compile_ok and new.compile_ok else "compile_failed",
                        "baseline_vectorization": old_ev["compilers"][0]["status"],
                        "candidate_vectorization": new_ev["compilers"][0]["status"]}
                if args.benchmark and item["status"] == "compiled":
                    from Backend.benchmarker import BenchmarkEngine, CompilerConfig
                    engine = BenchmarkEngine(performance_samples=9, adaptive_max_samples=9,
                                             benchmark_iterations=3)
                    engine.configs = (CompilerConfig("Clang+Polly -O3", "clang++", polly_flags),)
                    checked = engine.run(
                        source, candidate, checked_plan=plan,
                    )
                    item["status"] = "passed" if checked.get("validation_passed") is True else "failed"
                    item["failure_stage"] = checked.get("failure_stage")
                    item["verification_matrix"] = checked.get("verification_matrix")
                    item["performance"] = [
                        {key: row.get(key) for key in (
                            "config", "speedup", "speedup_ci_low", "speedup_cv", "valid",
                        )} for row in checked.get("results", [])
                    ]
                    item["error"] = checked.get("error")
                results.append(item)
        results.append({"case": "polly_toolchain", "compiler": "clang++",
                        "status": "available" if polly_available else "not_run"})
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0 if all(
        item["status"] == "passed" or (
            not args.benchmark and item["compiler"] == "Clang+Polly"
            and item["status"] in {"compiled", "not_run"}
        )
        for item in results
        if item["case"] != "polly_toolchain"
        and item["compiler"] in {"g++", "clang++", "checked_benchmark", "Clang+Polly"}
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
