"""Probe intermittent ASan failures on original and generated PolyBench code."""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from collections import Counter
from pathlib import Path


def probe(source: Path, root: Path, repetitions: int,
          include_dir: Path | None) -> list[dict]:
    rows: list[dict] = []
    for pie in (True, False):
        with tempfile.TemporaryDirectory(prefix="issavct-asan-probe-") as directory:
            executable = Path(directory) / "sanitized"
            command = [
                "gcc", "-x", "c", "-std=c99", "-O1", "-g",
                "-fno-omit-frame-pointer", "-fsanitize=address,undefined",
                "-DMINI_DATASET", "-I", str(root / "utilities"),
                "-I", str(include_dir or source.parent),
                *([] if pie else ["-fno-pie", "-no-pie"]),
                str(source), str(root / "utilities" / "polybench.c"),
                "-lm", "-o", str(executable),
            ]
            compiled = subprocess.run(command, capture_output=True, text=True,
                                      timeout=120)
            counts: Counter[str] = Counter()
            failures: list[dict] = []
            if compiled.returncode == 0:
                for index in range(repetitions):
                    try:
                        run = subprocess.run([str(executable)], capture_output=True,
                                             text=True, timeout=15)
                        diagnostic = (run.stderr + run.stdout)[-800:]
                        state = "ok" if run.returncode == 0 else (
                            "asan_deadlysignal" if "AddressSanitizer:DEADLYSIGNAL" in diagnostic
                            else f"exit_{run.returncode}"
                        )
                    except subprocess.TimeoutExpired:
                        state, diagnostic = "timeout", ""
                    counts[state] += 1
                    if state != "ok" and len(failures) < 3:
                        failures.append({"run": index, "state": state,
                                         "diagnostic": diagnostic})
            rows.append({"source": str(source), "pie": pie,
                         "compile_ok": compiled.returncode == 0,
                         "compile_diagnostic": compiled.stderr[-600:],
                         "runs": repetitions, "states": dict(counts),
                         "sample_failures": failures})
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--source", type=Path, action="append", required=True)
    parser.add_argument("--include-dir", type=Path)
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    include_dir = args.include_dir.resolve() if args.include_dir else None
    results = [row for source in args.source
               for row in probe(source.resolve(), root, args.runs, include_dir)]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps([{key: row[key] for key in ("source", "pie", "states")}
                      for row in results], indent=2))


if __name__ == "__main__":
    main()
