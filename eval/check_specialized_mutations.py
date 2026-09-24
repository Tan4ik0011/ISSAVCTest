"""Opt-in AoS/constant-stride mutation checks in the isolated runner.

Windows CMD:
  docker compose exec -T web python - < eval\check_specialized_mutations.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Backend.candidate_verifier import CandidateVerifier
from Backend.llm_engine import LLMEngine
from Backend.llm_eval import _evidence_for_case, load_eval_corpus
from Backend.llm_plan import trusted_strategies
from Backend.mutation_testing import verify_specialized_mutations


STRATEGIES = {
    "aos": "trusted.avx2.aos_fields",
    "constant_stride": "trusted.avx2.constant_stride",
}


def main() -> int:
    client = LLMEngine._benchmark_client_from_env()
    if client is None:
        raise RuntimeError("isolated benchmark runner required")
    verifier = CandidateVerifier(client)
    rows: list[dict[str, object]] = []
    cases = {case.case_id: case for case in load_eval_corpus()}
    for case_id, strategy_id in STRATEGIES.items():
        case = cases[case_id]
        original, evidence = _evidence_for_case(case)
        strategy = trusted_strategies(original, evidence, case.level)[strategy_id]
        for result in verify_specialized_mutations(original, strategy, verifier):
            rows.append({
                "case": case_id,
                "mutation": result.mutation.value,
                "rejected": result.rejected,
                "stage": result.stage,
                "detail": result.detail,
            })
    passed = bool(rows) and all(bool(row["rejected"]) for row in rows)
    print(json.dumps({"checks": rows, "passed": passed}, ensure_ascii=False, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
