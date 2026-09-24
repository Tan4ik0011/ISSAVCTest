"""Run one deterministic corpus strategy inside the isolated runner image.

This entry point is intended for manual/live evaluation.  It performs no LLM
request: the selected trusted plan is lowered deterministically and passed to
the same BenchmarkEngine used by the queue-backed CandidateVerifier.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Sequence

from Backend.benchmark_stats import strict_benchmark_decision
from Backend.benchmarker import BenchmarkEngine
from Backend.llm_eval import _evidence_for_case, load_eval_corpus
from Backend.llm_plan import trusted_strategies
from Backend.vector_verification_matrix import verification_matrix_for_plan


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def verify_case(
    case_id: str,
    *,
    samples: int = 15,
    min_speedup: float = 1.02,
    max_cv: float = 0.10,
) -> dict[str, object]:
    cases = {item.case_id: item for item in load_eval_corpus()}
    if case_id not in cases:
        raise ValueError(f"unknown eval case: {case_id}")
    case = cases[case_id]
    source, evidence = _evidence_for_case(case)
    strategies = trusted_strategies(source, evidence, case.level)
    allowed = [item for item in case.allowed_strategies if item in strategies]
    if not allowed:
        raise ValueError(f"case {case_id} exposes no allowed trusted strategy")
    strategy_id = allowed[0]
    strategy = strategies[strategy_id]
    if strategy.plan is None:
        raise ValueError(f"strategy {strategy_id} has no MemoryVectorPlan")

    engine = BenchmarkEngine(
        sandbox_uid=int(os.getenv("BENCHMARK_SANDBOX_UID", "10002")),
        sandbox_gid=int(os.getenv("BENCHMARK_SANDBOX_GID", "10002")),
        performance_samples=samples,
        adaptive_max_samples=max(31, samples),
        adaptive_cv_trigger=float(
            os.getenv("BENCHMARK_ADAPTIVE_CV_TRIGGER", "0.10")
        ),
        adaptive_iteration_multiplier=int(
            os.getenv("BENCHMARK_ADAPTIVE_ITERATION_MULTIPLIER", "3")
        ),
        warmup_samples=int(os.getenv("BENCHMARK_WARMUP_SAMPLES", "3")),
        benchmark_iterations=int(os.getenv("BENCHMARK_ITERATIONS", "8")),
    )
    result = engine.run(
        source,
        strategy.code,
        verification_matrix=verification_matrix_for_plan(strategy.plan),
    )
    selected, decision = strict_benchmark_decision(
        result,
        min_speedup=min_speedup,
        max_cv=max_cv,
        min_samples=samples,
    )
    return {
        "schema_version": 1,
        "case_id": case_id,
        "strategy": strategy_id,
        "family": strategy.plan.family,
        "source_sha256": _sha(source),
        "candidate_sha256": _sha(strategy.code),
        "samples": samples,
        "min_speedup": min_speedup,
        "max_cv": max_cv,
        "verified": bool(result.get("validation_passed")),
        "selected": selected,
        "decision": decision,
        "benchmark": result,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=15)
    parser.add_argument("--min-speedup", type=float, default=1.02)
    parser.add_argument("--max-cv", type=float, default=0.10)
    args = parser.parse_args(argv)
    if args.samples < 9 or args.samples > 51 or args.samples % 2 == 0:
        parser.error("--samples must be an odd number from 9 to 51")
    result = verify_case(
        args.case,
        samples=args.samples,
        min_speedup=args.min_speedup,
        max_cv=args.max_cv,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({
        key: result[key]
        for key in ("case_id", "strategy", "verified", "selected", "decision")
    }, indent=2))
    return 0 if result["verified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
