from collections import Counter
import json
from pathlib import Path

from eval.build_polybench_eval_manifest import (
    EXPECTED_COHORTS,
    SELECTIONS,
    validate_selections,
)


def test_polybench_selection_is_unique_and_has_expected_quotas() -> None:
    validate_selections()
    assert len(SELECTIONS) == 15
    assert len({item.case_id for item in SELECTIONS}) == 15
    assert Counter(item.cohort for item in SELECTIONS) == Counter(EXPECTED_COHORTS)


def test_negative_and_control_cases_never_claim_a_strategy() -> None:
    for item in SELECTIONS:
        if item.decision != "planned":
            assert item.strategy_id is None
            assert item.family is None


def test_generated_manifest_keeps_plans_separate_from_execution_results() -> None:
    manifest_path = Path(__file__).parents[1] / "eval" / "polybench" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["execution"]["performed"] is False
    assert len(manifest["cases"]) == 15
    assert sum(case["memory_vector_plan"] is not None for case in manifest["cases"]) == 10
    assert sum(
        bool((case["plan_readiness"] or {}).get("lowering_ready"))
        for case in manifest["cases"]
    ) == 5
    assert sum(
        "cost_rejected" in (case["memory_vector_plan"] or {}).get(
            "rejection_reasons", []
        )
        for case in manifest["cases"]
    ) == 5
    for case in manifest["cases"]:
        if case["memory_vector_plan"] is None:
            assert case["plan_readiness"] is None
        else:
            assert case["plan_readiness"]["structurally_valid"] is True
            assert case["memory_vector_plan"]["accesses"]
        region = case.get("transformation_region")
        if region is not None:
            assert region["structurally_valid"] is True
            assert region["lowering_mode"] in {"single_loop", "ordered_loop_sequence"}

    durbin = next(case for case in manifest["cases"] if case["id"] == "reduction_durbin")
    assert durbin["memory_vector_plan"]["family"] == "reverse_reduction"
    assert durbin["plan_readiness"]["lowering_ready"] is True
    reverse = next(
        access for access in durbin["memory_vector_plan"]["accesses"]
        if access["kind"] == "reverse"
    )
    assert reverse["index_ir"] == {
        "raw": "k-i-1",
        "induction_variable": "i",
        "coefficient": -1,
        "symbolic_base": "k - 1",
        "lower_bound": "0",
        "upper_bound": "k - 1",
        "range_proven": True,
        "proof": "affine_reverse_exclusive_bound",
        "affine": True,
    }
