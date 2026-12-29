"""Reproducible MVV factorial experiment in the isolated runner image.

python -m eval.compare_leading_vectors [--quick] < source.cpp > report.json
python -m eval.compare_leading_vectors --summarize report.json > report.md
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from Backend.benchmarker import BenchmarkEngine
from Backend.leading_vectors_experiment import run_experiment, summarize_report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--reuse", action="store_true", help="direct preparation + K calls, K=1..32")
    parser.add_argument("--samples", type=int, default=15)
    parser.add_argument("--artifacts", type=Path)
    parser.add_argument("--summarize", type=Path)
    parser.add_argument("--no-pin", action="store_true", help="keep inherited CPU affinity")
    args = parser.parse_args()
    if args.summarize:
        report = json.loads(args.summarize.read_text(encoding="utf-8-sig"))
        print(summarize_report(report), end="")
        return
    if not args.no_pin and hasattr(os, "sched_getaffinity"):
        os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    engine = BenchmarkEngine(sandbox_uid=int(os.environ.get("BENCHMARK_SANDBOX_UID", "10002")),
                             sandbox_gid=int(os.environ.get("BENCHMARK_SANDBOX_GID", "10002")))
    result = run_experiment(engine, sys.stdin.read(), samples=args.samples,
                            quick=args.quick, artifacts=args.artifacts,reuse=args.reuse)
    print(json.dumps(result, ensure_ascii=True, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
