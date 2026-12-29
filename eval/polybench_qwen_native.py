"""One source-bound Qwen candidate, executed only inside benchmark-runner."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.benchmark_stats import strict_benchmark_decision
from eval import polybench_matrix_trial as base


def run(root: Path, case: str, candidate: Path, output: Path):
    if case not in base.CASES or output.exists():
        raise ValueError("Require fixed cohort and fresh native output")
    output.mkdir(parents=True)
    shutil.copytree(root / "utilities", output / "utilities")
    timer = output / "utilities/polybench.c"
    timer.write_text(base.instrument_timer(timer.read_text()))
    candidates = output / "inputs"
    candidates.mkdir()
    shutil.copyfile(candidate, candidates / (case + ".c"))
    upstream = base.discover(root, case)
    write_json(
        output / "protocol.json",
        {
            "case": case,
            "mode": "strict",
            "flags": list(base.FLAGS),
            "source_sha256": base.sha(upstream),
            "candidate_sha256": base.sha(candidate),
            "harness_sha256": base.sha(__file__),
            "checker_sha256": base.sha(base.__file__),
            "correctness": "MINI default/signedzero/finite and SMALL default, all arrays",
            "sanitizers": "MINI default, original and candidate",
            "timing_dataset": "MEDIUM",
            "samples": 15,
            "phases": 2,
        },
    )
    compile_original = base.compile_source

    def compile_medium(*args, **kwargs):
        if kwargs.get("timing") or kwargs.get("assembly"):
            args = list(args)
            if len(args) > 7:
                args[7] = "MEDIUM"
            else:
                kwargs["dataset"] = "MEDIUM"
        return compile_original(*args, **kwargs)

    base.compile_source = compile_medium
    try:
        row = base.run_case(root, output, case, candidates)
    finally:
        base.compile_source = compile_original
    correct = row.get("correct_for_tested_inputs") is True
    # Match the timing size as well; earlier smaller-input success is insufficient.
    if correct:
        for compiler in row["compilers"]:
            work = output / case / compiler["compiler"]
            dumps = []
            try:
                for label in ("original", "candidate"):
                    source = output / case / (label + ".c")
                    binary = work / ("medium-check-" + label)
                    compile_original(
                        compiler["compiler"],
                        source,
                        binary,
                        root,
                        upstream.parent,
                        work,
                        "medium-check-" + label,
                        "MEDIUM",
                        dump=True,
                    )
                    dumps.append(
                        base.process(
                            [str(binary)], work / ("medium-check-" + label + "-run.json")
                        ).stderr
                    )
                comparison = base.compare_outputs(*dumps)
            except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                comparison = {
                    "passed": False,
                    "stage": "MEDIUM_correctness",
                    "origin": label,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            compiler["correctness"].append(
                {"dataset": "MEDIUM", "profile": 0, **comparison}
            )
            correct = correct and comparison["passed"]
    row["correct_for_tested_inputs"] = correct
    write_json(output / case / "result.json", row)
    decisions = []
    for phase in (0, 1):
        results = [
            dict(
                c["timings"][phase],
                valid=True,
                config="GCC -O3" if c["compiler"] == "gcc" else "Clang -O3",
            )
            for c in row["compilers"]
            if len(c.get("timings", [])) == 2
        ]
        decisions.append(
            strict_benchmark_decision(
                {"success": True, "validation_passed": correct, "results": results},
                min_speedup=1.0,
            )
        )
    useful = any(
        c.get("candidate_emission", {}).get("packed_compute_count", 0) > 0
        for c in row["compilers"]
    )
    diagnostics = []
    for path in sorted((output / case).rglob("*-compile.json")):
        result = json.loads(path.read_text())
        if result.get("returncode"):
            diagnostics.append(
                {
                    "file": path.relative_to(output).as_posix(),
                    "stderr": result.get("stderr", "")[-2500:],
                }
            )
    feedback = {
        "case": case,
        "status": row.get("status"),
        "stand_error": row.get("error"),
        "correctness_passed": correct,
        "speed_decisions": decisions,
        "simd_scope": "Target packed instructions present; path needs manual review",
        "compilers": [
            {
                k: c[k]
                for k in (
                    "compiler",
                    "correctness",
                    "error",
                    "sanitizers_passed",
                    "timings",
                    "candidate_emission",
                )
                if k in c
            }
            for c in row["compilers"]
        ],
        "compile_diagnostics": diagnostics[:4],
    }
    # Avoid filling the model context with all individual measurement samples.
    for compiler in feedback["compilers"]:
        compiler["timings"] = [
            {k: v for k, v in t.items() if "samples" not in k}
            for t in compiler.get("timings", [])
        ]
    result = {
        "correctness_passed": correct,
        "speed_confirmed": all(d[0] for d in decisions),
        "useful_simd_present": useful,
        "manual_review": "pending",
        "feedback": feedback,
        "raw_case_result": str(output / case / "result.json"),
    }
    write_json(output / "result.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--case", choices=base.CASES, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.root, args.case, args.candidate, args.output)))
