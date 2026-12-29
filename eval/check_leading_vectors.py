"""Compile/check/measure the N1/N4/MVV portfolio in the runner image.

Run: python -m eval.check_leading_vectors < source.cpp
The input is source data. It is accepted only by the checked AST template.
"""
from __future__ import annotations

import json
import os
import sys
import argparse
from pathlib import Path
from dataclasses import asdict

from Backend.benchmarker import BenchmarkEngine
from Backend.checked_leading_vectors import discover_leading_vectors_plans, build_leading_vectors_candidate
from Backend.leading_vectors_runner import run_leading_vectors_job


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--scalar-bindings',default='{}',help='JSON fixed values for additional scalar parameters')
    parser.add_argument('--source',help='Read a UTF-8 source file; otherwise read stdin')
    args=parser.parse_args()
    source = Path(args.source).read_text(encoding='utf-8') if args.source else sys.stdin.read()
    plan, = discover_leading_vectors_plans(source)
    candidate = build_leading_vectors_candidate(source,plan)
    engine = BenchmarkEngine(sandbox_uid=int(os.environ.get("BENCHMARK_SANDBOX_UID", "10002")),
                             sandbox_gid=int(os.environ.get("BENCHMARK_SANDBOX_GID", "10002")))
    result = run_leading_vectors_job(engine,source,candidate,asdict(plan),scalar_bindings=json.loads(args.scalar_bindings))
    # ASCII JSON survives Windows shell redirection without lost UTF-8 text.
    print(json.dumps(result,ensure_ascii=True,indent=2))


if __name__ == "__main__":
    main()
