"""Collect raw GCC/Clang vectorization reports for the pinned TSVC 2 source.

Baseline and the VecTrans-like -ffast-math configuration are separate runs.
Every remark is retained in a raw log; the JSON maps remarks to AST loops.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from Backend.analyzer import setup_clang
from Backend.ast.extractor import LoopIRExtractor
from Backend.compiler_report import CompilerReportEngine


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "work" / "tsvc2-source" / "src" / "tsvc.c"
PROFILE = ROOT / "work" / "tsvc2-profile-fiveclass-20260927.json"
GROUPED = ROOT / "eval" / "tsvc2" / "all_loops_grouped_v2.csv"
OUTPUT = ROOT / "eval" / "tsvc2" / "compiler_reports_v3.json"
LOG_DIR = ROOT / "eval" / "tsvc2" / "compiler_reports_v3"
CONFIGS = {"baseline": (), "paper_flags": ("-ffast-math",)}
REPORT_FLAGS = {
    "GCC": ("-fopt-info-vec-all",),
    "Clang": ("-Rpass=loop-vectorize", "-Rpass-missed=loop-vectorize",
              "-Rpass-analysis=loop-vectorize"),
}
RAW_REMARK = re.compile(
    r"^(.+?):(\d+):(\d+):\s*(note|optimized|missed|remark|analysis|optimization):\s*(.+)$"
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _status(remarks: list) -> str:
    kinds = {item.kind for item in remarks}
    if "vectorized" in kinds:
        return "vectorized"
    if "not_vectorized" in kinds:
        return "missed"
    return "no_scoped_remark"


def _raw_diagnostics(stderr: str) -> list[dict]:
    diagnostics = []
    for line in stderr.splitlines():
        match = RAW_REMARK.match(line.strip())
        if match and Path(match.group(1)).name == "tsvc.c":
            diagnostics.append({"line": int(match.group(2)), "column": int(match.group(3)),
                                "severity": match.group(4), "message": match.group(5)})
    return diagnostics


def _own_line_spans(loop) -> list[tuple[int, int]]:
    return [(child.line, child.line + child.source_text.count("\n"))
            for child in loop.nested]


def collect() -> dict:
    profile = json.loads(PROFILE.read_text(encoding="utf-8"))
    if profile["source_sha256"] != _sha(SOURCE) or len(profile["cases"]) != 300:
        raise ValueError("TSVC 2 source or pinned baseline profile changed")
    setup_clang()
    ir = LoopIRExtractor(SOURCE).extract()
    if ir is None:
        raise RuntimeError("cannot parse pinned TSVC 2 source")
    loops = {(name, loop.line): loop
             for name, function in ir.functions.items()
             if re.fullmatch(r"s\d+", name)
             for loop in function.loop_map.values()}
    if len(loops) != 300:
        raise ValueError("expected 300 distinct AST loop locations")
    parser = CompilerReportEngine()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    runs = []
    with tempfile.TemporaryDirectory(prefix="tsvc-reports-") as directory:
        for compiler, executable in (("GCC", "gcc"), ("Clang", "clang")):
            binary = shutil.which(executable) or (shutil.which("clang++") if compiler == "Clang" else None)
            if binary is None:
                raise RuntimeError(f"{compiler} compiler unavailable")
            version = subprocess.run([binary, "--version"], text=True, capture_output=True,
                                     check=True, timeout=10).stdout.splitlines()[0]
            for config, extra in CONFIGS.items():
                flags = ["-O3", "-march=native", "-std=c99", *extra,
                         *REPORT_FLAGS[compiler]]
                command = [binary, "-x", "c", *flags, "-I", str(SOURCE.parent),
                           "-c", str(SOURCE), "-o", str(Path(directory) / "tsvc.o")]
                completed = subprocess.run(command, text=True, capture_output=True,
                                           timeout=120)
                log = LOG_DIR / f"{compiler.lower()}_{config}.log"
                log.write_text(completed.stderr + "\n" + completed.stdout,
                               encoding="utf-8")
                if completed.returncode:
                    raise RuntimeError(f"{compiler} {config} compilation failed; see {log}")
                parsed = parser._parse_remarks(completed.stderr + "\n" + completed.stdout,
                                               compiler)
                by_line = {}
                for item in parsed:
                    by_line.setdefault(item.line, []).append(item)
                raw = _raw_diagnostics(completed.stderr)
                cases = []
                for case in profile["cases"]:
                    loop = loops[(case["function"], case["line"])]
                    header = by_line.get(loop.line, [])
                    start, end = loop.line, loop.line + loop.source_text.count("\n")
                    nested = _own_line_spans(loop)
                    body = [item for item in raw
                            if start <= item["line"] <= end
                            and not any(left <= item["line"] <= right
                                        for left, right in nested)]
                    cases.append({
                        "case_id": f"tsvc_{case['function']}_{case['line']}",
                        "function": case["function"], "line": case["line"],
                        "induction": case["induction"],
                        "status": _status(header),
                        "header_remarks": [
                            {"kind": item.kind, "message": item.message,
                             "blocker_code": item.blocker_code}
                            for item in header if item.kind in {"vectorized", "not_vectorized"}
                        ],
                        "own_scope_diagnostics": body,
                    })
                runs.append({
                    "compiler": compiler, "version": version,
                    "configuration": config, "flags": flags,
                    "compile_ok": True,
                    "raw_log": log.relative_to(ROOT).as_posix(), "raw_log_sha256": _sha(log),
                    "cases": cases,
                })
    return {
        "schema_version": 3,
        "source": SOURCE.relative_to(ROOT).as_posix(), "source_sha256": _sha(SOURCE),
        "source_revision": profile["revision"],
        "baseline_profile_sha256": _sha(PROFILE),
        "grouped_inventory_sha256": _sha(GROUPED),
        "scope": "all 300 AST loops; 138 nl driver loops retained but excluded from issue ranking",
        "modes": {"baseline": "-O3 -march=native -std=c99",
                  "paper_flags": "-O3 -march=native -std=c99 -ffast-math"},
        "runs": runs,
    }


def main() -> int:
    result = collect()
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    print(json.dumps([{"compiler": run["compiler"],
                       "configuration": run["configuration"],
                       "kernel_vectorized": sum(case["status"] == "vectorized"
                                                for case in run["cases"]
                                                if case["induction"] != "nl"),
                       "kernel_missed": sum(case["status"] == "missed"
                                            for case in run["cases"]
                                            if case["induction"] != "nl")}
                      for run in result["runs"]], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
