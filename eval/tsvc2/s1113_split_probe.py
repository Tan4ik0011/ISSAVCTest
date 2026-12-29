"""Reproduce the TSVC 2 s1113 loop-splitting example from VecTrans.

This is a manually specified research candidate, not a checked ISAC template.
It compiles a copy of the pinned TSVC source and records loop-scoped remarks.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from Backend.compiler_report import CompilerReportEngine


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "work" / "tsvc2-source" / "src" / "tsvc.c"
CANDIDATE = ROOT / "work" / "tsvc2-s1113-split-candidate.c"
OUTPUT = ROOT / "eval" / "tsvc2" / "s1113_split_probe_20260928.json"
SEMANTICS = ROOT / "eval" / "tsvc2" / "s1113_split_semantics.c"
EXPECTED_SHA = "65da5843203915198426573d9465b8f5a59661cdb47dc9480d62b27bf20c8aa7"

ORIGINAL = """        for (int i = 0; i < LEN_1D; i++) {
            a[i] = a[LEN_1D/2] + b[i];
        }"""
REPLACEMENT = """        const int mid = LEN_1D/2;
        real_t before = a[mid];
        for (int i = 0; i < mid; i++) {
            a[i] = before + b[i];
        }
        a[mid] = before + b[mid];
        real_t after = a[mid];
        for (int i = mid + 1; i < LEN_1D; i++) {
            a[i] = after + b[i];
        }"""


def _lines(text: str, start: str, end: str) -> list[int]:
    section_start = text.index(start)
    section_end = text.index(end, section_start)
    section = text[section_start:section_end]
    return [text.count("\n", 0, section_start + match.start()) + 1
            for match in re.finditer(r"for \(int i =", section)]


def main() -> int:
    raw = SOURCE.read_bytes()
    if hashlib.sha256(raw).hexdigest() != EXPECTED_SHA:
        raise ValueError("pinned TSVC 2 source changed")
    source = raw.decode("utf-8").replace("\r\n", "\n")
    start = source.index("real_t s1113(")
    end = source.index("real_t s114(", start)
    section = source[start:end]
    if section.count(ORIGINAL) != 1:
        raise ValueError("s1113 original loop is missing or ambiguous")
    candidate = source[:start] + section.replace(ORIGINAL, REPLACEMENT) + source[end:]
    CANDIDATE.write_text(candidate, encoding="utf-8")
    parser = CompilerReportEngine()
    loop_lines = {
        "original": _lines(source, "real_t s1113(", "real_t s114("),
        "candidate": _lines(candidate, "real_t s1113(", "real_t s114("),
    }
    runs = []
    with tempfile.TemporaryDirectory(prefix="tsvc-s1113-") as directory:
        for compiler, executable, report_flags in (
            ("GCC", "gcc", ("-fopt-info-vec-all",)),
            ("Clang", "clang", ("-Rpass=loop-vectorize", "-Rpass-missed=loop-vectorize",
                                "-Rpass-analysis=loop-vectorize")),
        ):
            binary = shutil.which(executable) or (shutil.which("clang++") if compiler == "Clang" else None)
            if not binary:
                raise RuntimeError(f"{compiler} unavailable")
            for math_mode, extra in (("default", ()), ("fast_math", ("-ffast-math",))):
                for variant, path in (("original", SOURCE), ("candidate", CANDIDATE)):
                    flags = ("-O3", "-march=native", "-std=c99", *extra, *report_flags)
                    command = [binary, "-x", "c", *flags, "-I", str(SOURCE.parent),
                               "-c", str(path), "-o", str(Path(directory) / "result.o")]
                    result = subprocess.run(command, capture_output=True, text=True, timeout=120)
                    if result.returncode:
                        raise RuntimeError(f"{compiler} {variant}: {result.stderr[-1000:]}")
                    remarks = parser._parse_remarks(result.stderr + "\n" + result.stdout, compiler)
                    lines = loop_lines[variant]
                    scoped = [{"line": item.line, "kind": item.kind, "message": item.message}
                              for item in remarks if item.line in lines
                              and item.kind in {"vectorized", "not_vectorized"}]
                    runs.append({"compiler": compiler, "math_mode": math_mode,
                                 "variant": variant, "flags": list(flags),
                                 "loop_lines": lines, "remarks": scoped,
                                 "vectorized_lines": sorted({item["line"] for item in scoped
                                                             if item["kind"] == "vectorized"})})
    checks = []
    with tempfile.TemporaryDirectory(prefix="s1113-check-", dir=ROOT / "work") as directory:
        for compiler, executable in (("GCC", "gcc"), ("Clang", "clang")):
            binary = shutil.which(executable) or (shutil.which("clang++") if compiler == "Clang" else None)
            target = Path(directory) / compiler.lower()
            compile_run = subprocess.run(
                [binary, "-x", "c", "-O3", "-march=native", "-std=c99",
                 "-fsanitize=undefined", str(SEMANTICS), "-o", str(target)],
                capture_output=True, text=True, timeout=30)
            if compile_run.returncode:
                raise RuntimeError(f"{compiler} semantics build failed: {compile_run.stderr[-1000:]}")
            execution = subprocess.run([str(target)], capture_output=True, text=True, timeout=30)
            checks.append({"compiler": compiler, "passed": execution.returncode == 0,
                           "result": (execution.stdout + execution.stderr).strip()[:300]})
    report = {"source_sha256": EXPECTED_SHA, "candidate_sha256": hashlib.sha256(
        CANDIDATE.read_bytes()).hexdigest(), "candidate": CANDIDATE.relative_to(ROOT).as_posix(),
              "experiment": "manual_paper_example_not_checked_template", "runs": runs,
              "representative_correctness_checks": checks}
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"vectorized_lines": [
        {k: run[k] for k in ("compiler", "math_mode", "variant", "vectorized_lines")}
        for run in runs], "representative_correctness_checks": checks}, indent=2))
    return 0 if all(check["passed"] for check in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
