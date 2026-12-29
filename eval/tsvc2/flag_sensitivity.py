"""Compare TSVC 2 vectorization remarks under pinned compiler flag sets.

This is a compiler-configuration experiment. A new vectorization remark under
relaxed floating-point flags is not a verified source transformation.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path

from Backend.compiler_report import CompilerReportEngine


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "work" / "tsvc2-source" / "src" / "tsvc.c"
SAMPLE = ROOT / "eval" / "tsvc2" / "reference_sample_v1.csv"
DEFAULT_OUTPUT = ROOT / "eval" / "tsvc2" / "flag_sensitivity_20260928.json"
CONFIGURATIONS = {
    "baseline": (),
    "no_math_errno": ("-fno-math-errno",),
    "fast_math": ("-ffast-math",),
}
DIAGNOSTIC_FLAGS = {
    "GCC": ("-fopt-info-vec-all",),
    "Clang": ("-Rpass=loop-vectorize", "-Rpass-missed=loop-vectorize",
              "-Rpass-analysis=loop-vectorize"),
}


def _status(remarks: list[dict]) -> str:
    kinds = {remark["kind"] for remark in remarks}
    if "vectorized" in kinds:
        return "vectorized"
    if "not_vectorized" in kinds:
        return "not_vectorized"
    return "no_scoped_remark"


def _cpu_model() -> str:
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        for line in cpuinfo.read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    return platform.processor() or platform.machine()


def build(source: Path = SOURCE, sample: Path = SAMPLE) -> dict:
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    with sample.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    if not rows or any(row["source_sha256"] != digest for row in rows):
        raise ValueError("TSVC 2 source does not match the pinned reference sample")

    parser = CompilerReportEngine()
    runs = []
    with tempfile.TemporaryDirectory(prefix="tsvc2-flags-") as directory:
        for compiler, executable in (("GCC", "gcc"), ("Clang", "clang")):
            binary = shutil.which(executable)
            if compiler == "Clang" and binary is None:
                binary = shutil.which("clang++")
            if binary is None:
                raise RuntimeError(f"{executable} is unavailable")
            version = subprocess.run([binary, "--version"], text=True,
                                     capture_output=True, check=True, timeout=10).stdout.splitlines()[0]
            for config, extra in CONFIGURATIONS.items():
                flags = ("-O3", "-march=native", "-std=c99", *extra,
                         *DIAGNOSTIC_FLAGS[compiler])
                command = [binary, "-x", "c", *flags, "-I", str(source.parent), "-c",
                           str(source), "-o", str(Path(directory) / f"{compiler}-{config}.o")]
                completed = subprocess.run(command, text=True, capture_output=True,
                                           timeout=120)
                if completed.returncode:
                    raise RuntimeError(f"{compiler} {config} failed: {completed.stderr[-1000:]}")
                parsed = parser._parse_remarks(completed.stderr + "\n" + completed.stdout,
                                               compiler)
                cases = []
                for row in rows:
                    line = int(row["line"])
                    scoped = [
                        {"kind": item.kind, "message": item.message,
                         "reason_code": item.reason_code,
                         "blocker_code": item.blocker_code}
                        for item in parsed
                        if item.line == line and item.kind in {"vectorized", "not_vectorized"}
                    ]
                    cases.append({"case_id": row["case_id"], "function": row["function"],
                                  "line": line, "status": _status(scoped), "remarks": scoped})
                runs.append({"compiler": compiler, "version": version,
                             "configuration": config, "flags": list(flags),
                             "cases": cases})

    baseline = {(run["compiler"], case["case_id"]): case["status"]
                for run in runs if run["configuration"] == "baseline"
                for case in run["cases"]}
    transitions = [
        {"compiler": run["compiler"], "configuration": run["configuration"],
         "case_id": case["case_id"],
         "baseline_status": baseline[(run["compiler"], case["case_id"])],
         "changed_status": case["status"]}
        for run in runs if run["configuration"] != "baseline"
        for case in run["cases"]
        if baseline[(run["compiler"], case["case_id"])] != case["status"]
    ]
    return {
        "schema_version": 1,
        "experiment": "compiler_flag_sensitivity_only",
        "source": source.relative_to(ROOT).as_posix(), "source_sha256": digest,
        "sample": sample.relative_to(ROOT).as_posix(), "cpu": _cpu_model(),
        "semantics": {
            "baseline": "reference optimization flags",
            "no_math_errno": "changes math library errno requirements",
            "fast_math": "relaxes floating-point semantics; requires separate correctness policy",
        },
        "runs": runs, "status_transitions": transitions,
    }


def main() -> int:
    options = argparse.ArgumentParser()
    options.add_argument("--source", type=Path, default=SOURCE)
    options.add_argument("--sample", type=Path, default=SAMPLE)
    options.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = options.parse_args()
    result = build(args.source.resolve(), args.sample.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(json.dumps(result["status_transitions"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
