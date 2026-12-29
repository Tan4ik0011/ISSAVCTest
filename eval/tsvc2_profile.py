"""Reproducible static and compiler-feedback profile of the pinned TSVC 2 source.

This script does not transform or benchmark loops. It records every test
function and its loop-scoped remarks, including cases with no useful remark.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

from Backend.analyzer import setup_clang
from Backend.ast.data_flow import DataFlowAnalyzer
from Backend.ast.extractor import LoopIRExtractor
from Backend.compiler_report import CompilerReportEngine
from eval.polybench_vectorization_profile import classify_static


def _compiler_runs(source: Path) -> list[dict]:
    parser = CompilerReportEngine()
    common = ["-O3", "-march=native", "-std=c99", "-I", str(source.parent),
              "-c", str(source)]
    specs = [
        ("GCC", "gcc", ["-fopt-info-vec-all"]),
        ("Clang", "clang", ["-Rpass=loop-vectorize",
                            "-Rpass-missed=loop-vectorize",
                            "-Rpass-analysis=loop-vectorize"]),
    ]
    results = []
    for name, binary, flags in specs:
        available = shutil.which(binary)
        if name == "Clang" and not available:
            available = shutil.which("clang++")
        if not available:
            results.append({"compiler": name, "compile_ok": False,
                            "error": "compiler_unavailable", "remarks": []})
            continue
        command = [available, "-x", "c", *flags, *common,
                   "-o", f"/tmp/issavct-tsvc2-{name.lower()}.o"]
        try:
            run = subprocess.run(command, text=True, capture_output=True, timeout=120)
            output = run.stderr + "\n" + run.stdout
            remarks = parser._parse_remarks(output, name)
            results.append({
                "compiler": name,
                "version": subprocess.run([available, "--version"], text=True,
                                          capture_output=True, timeout=10).stdout.splitlines()[0],
                "flags": flags + common[:3],
                "compile_ok": run.returncode == 0,
                "error": output[-1000:] if run.returncode else "",
            "remarks": [{"line": item.line, "kind": item.kind,
                             "reason_code": item.reason_code,
                             "blocker_code": item.blocker_code,
                             "message": item.message} for item in remarks],
            })
        except (OSError, subprocess.TimeoutExpired) as exc:
            results.append({"compiler": name, "compile_ok": False,
                            "error": str(exc), "remarks": []})
    return results


def profile(source: Path, revision: str) -> dict:
    setup_clang()
    parsed = LoopIRExtractor(source).extract()
    if parsed is None:
        raise RuntimeError("libclang could not parse TSVC 2")
    runs = _compiler_runs(source)
    remarks_by_line = defaultdict(list)
    for run in runs:
        for remark in run["remarks"]:
            if remark["kind"] in {"vectorized", "not_vectorized"}:
                remarks_by_line[remark["line"]].append({
                    "compiler": run["compiler"], **remark,
                })
    cases = []
    for name, function in parsed.functions.items():
        if not re.fullmatch(r"s\d+", name):
            continue
        dfg = DataFlowAnalyzer(function).analyze()
        loops = list(function.loop_map.values())
        for loop in loops:
            exact = remarks_by_line.get(loop.line, [])
            # A diagnostic on a nested body must not be attributed to its parent.
            labels = sorted(classify_static(function, loop, dfg))
            cases.append({
                "function": name,
                "loop_id": loop.id,
                "line": loop.line,
                "induction": loop.induction_var,
                "static_labels": labels,
                "compiler_remarks": exact,
                "vectorized_by": sorted({item["compiler"] for item in exact
                                         if item["kind"] == "vectorized"}),
                "compiler_blockers": sorted({item["reason_code"] for item in exact
                                              if item["kind"] == "not_vectorized"}),
                "normalized_blockers": sorted({item["blocker_code"] for item in exact
                                                if item["kind"] == "not_vectorized"
                                                and item["blocker_code"] != "unknown"}),
            })
    multi = Counter(label for case in cases for label in case["static_labels"])
    blockers = Counter(label for case in cases for label in case["compiler_blockers"])
    normalized = Counter(label for case in cases for label in case["normalized_blockers"])
    return {
        "schema_version": 1,
        "source": str(source),
        "revision": revision,
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "scope": "all s[0-9]+ test functions and their nested loops",
        "summary": {
            "test_functions": len({item["function"] for item in cases}),
            "loops": len(cases),
            "static_labels": dict(sorted(multi.items())),
            "compiler_blockers": dict(sorted(blockers.items())),
            "five_class_blockers": dict(sorted(normalized.items())),
            "vectorized_by_gcc": sum("GCC" in item["vectorized_by"] for item in cases),
            "vectorized_by_clang": sum("Clang" in item["vectorized_by"] for item in cases),
            "vectorized_by_both": sum(len(item["vectorized_by"]) == 2 for item in cases),
            "compile_failures": sum(not run["compile_ok"] for run in runs),
        },
        "compiler_runs": [{key: value for key, value in run.items()
                           if key != "remarks"} for run in runs],
        "cases": cases,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = profile(args.source.resolve(), args.revision)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result["summary"], indent=2))
    return 0 if result["summary"]["compile_failures"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
