from copy import deepcopy

import pytest

from Backend.generated_tsvc import TIMING_PROTOCOL
from Backend.numerical_contract import contract
from eval.contract_family_study import build_plan, evaluate_record, sha, summarize

HASH = "a" * 64
CATALOG = {
    "cases": [
        {"id": "one", "source_sha256": "b" * 64, "groups": ["g"]},
        {"id": "two", "source_sha256": "c" * 64},
        {"id": "unknown", "source_sha256": "d" * 64},
    ]
}


def plan_for(budgets, action_count=6):
    return build_plan(
        CATALOG,
        budgets,
        HASH,
        action_counts={
            case["id"]: dict.fromkeys(("strict", "tolerance"), action_count)
            for case in CATALOG["cases"]
        },
        reserved_requests={case["id"]: 0 for case in CATALOG["cases"]},
    )


def test_equal_arms_include_history_and_unknown_budget_is_excluded():
    plan = plan_for({"one": 7, "two": 90})
    assert plan["status"] == "preregistered_not_run"
    assert plan["catalog_coverage"] == 3 and plan["eligible_functions"] == 1
    assert len(plan["units"]) == 2
    assert all(
        unit["numerical_contract_sha256"]
        == plan["numerical_contracts"][unit["mode"]]["sha256"]
        for unit in plan["units"]
    )
    assert {unit["request_budget"] for unit in plan["units"]} == {46}
    assert plan["allocations"][0]["post_coverage_requests_minimum"] >= 4
    allocation = plan["allocations"][0]
    assert (
        allocation["carried_requests"]
        + allocation["reserved_requests"]
        + allocation["unallocated_requests"]
        == 100
    )
    assert {row["reason"] for row in plan["excluded_functions"]} == {
        "insufficient_equal_budget",
        "unknown_lifetime_budget",
    }
    assert plan == plan_for({"one": 7, "two": 90})
    assert "public_cost_ucb" in {unit["scheduler"] for unit in plan["units"]}


def outcome(unit):
    binding = {
        "source_sha256": unit["source_sha256"],
        "numerical_contract_sha256": unit["numerical_contract_sha256"],
        "candidate_sha256": "e" * 64,
    }
    report = {
        **binding,
        "success": True,
        "validation_passed": True,
        "measurement_protocol": {
            "benchmark_storage": "original_global_arrays",
            "timing_protocol": TIMING_PROTOCOL,
            "restore_outside_timer": True,
            "initial_sample_count": 15,
            "adaptive_max_sample_count": 31,
            "adaptive_cv_trigger": 0.10,
            "adaptive_rule": "robust_ratio_cv_above_trigger_or_median_in_closed_0.95_1.05",
            **{
                key: contract(unit["mode"])[key]
                for key in (
                    "reference_flags",
                    "candidate_flags",
                    "speed_baseline_flags",
                    "checker_flags",
                )
            },
        },
        "results": [
            {
                "config": name,
                "valid": True,
                "speedup": 1.2,
                "speedup_ci_low": 1.1,
                "speedup_ci_high": 1.3,
                "speedup_cv": 0.02,
                "sample_count": 31,
            }
            for name in ("GCC -O3", "Clang -O3")
        ],
    }
    result = {
        **binding,
        "unit_id": unit["unit_id"],
        "implementation_sha256": HASH,
        "requests_used": 5,
        "substantive_used_simd": True,
        "qualification": {
            **binding,
            "passed": True,
            "code_review": "accepted",
            "unique_scenarios": 256,
            "configurations": 4,
        },
        "discovery": {**deepcopy(report), "series_id": "discovery"},
        "confirmation": {**deepcopy(report), "series_id": "confirmation"},
    }
    result["generation_receipt"] = {
        "unit_id": unit["unit_id"],
        "candidate_sha256": binding["candidate_sha256"],
        "implementation_sha256": HASH,
        "prompt_sha256": HASH,
        "response_sha256": HASH,
        "session_id": "0" * 32,
        "scheduler": unit["scheduler"],
        "attempt_number": 1,
    }
    result["confirmation"]["results"][0]["speedup"] = 1.21
    for phase in ("discovery", "confirmation"):
        result[phase]["execution_receipt"] = {
            "job_id": phase,
            "implementation_sha256": HASH,
            "results_sha256": sha(result[phase]["results"]),
            "protocol_sha256": sha(result[phase]["measurement_protocol"]),
        }
    return result


def test_endpoint_requires_independent_bound_gcc_and_clang_original_storage():
    unit = plan_for({"one": 7})["units"][0]
    record = outcome(unit)
    assert evaluate_record(unit, record, HASH) == (True, "confirmed_original_storage_gain")
    wrong = deepcopy(record)
    wrong["confirmation"]["candidate_sha256"] = "f" * 64
    assert evaluate_record(unit, wrong, HASH) == (False, "measurement_not_bound")
    wrong = deepcopy(record)
    wrong["confirmation"]["series_id"] = "discovery"
    assert evaluate_record(unit, wrong, HASH) == (False, "independent_confirmation_missing")
    wrong = deepcopy(record)
    wrong["confirmation"]["results"][1]["speedup_ci_low"] = 0.99
    assert not evaluate_record(unit, wrong, HASH)[0]
    wrong = deepcopy(record)
    wrong["qualification"]["code_review"] = "needs_review"
    assert evaluate_record(unit, wrong, HASH) == (False, "qualification_incomplete")
    wrong = deepcopy(record)
    wrong["requests_used"] = 0
    assert evaluate_record(unit, wrong, HASH) == (False, "invalid_request_accounting")
    wrong = deepcopy(record)
    wrong["confirmation"]["results"] = deepcopy(wrong["discovery"]["results"])
    wrong["confirmation"]["execution_receipt"]["results_sha256"] = sha(
        wrong["confirmation"]["results"]
    )
    assert evaluate_record(unit, wrong, HASH) == (False, "relabelled_measurement")
    wrong = deepcopy(record)
    wrong["confirmation"]["measurement_protocol"]["speed_baseline_flags"] = ["-O0"]
    assert evaluate_record(unit, wrong, HASH) == (False, "frozen_measurement_mismatch")


def test_missing_and_historical_units_cannot_become_new_successes():
    plan = plan_for({"one": 7})
    result = summarize(plan, [outcome(plan["units"][0])])
    assert result["asserted_eligible_successes"] == 1 and result["reasons"]["not_run"] == 1
    historical = outcome(plan["units"][0])
    historical["implementation_sha256"] = "f" * 64
    assert summarize(plan, [historical])["asserted_eligible_successes"] == 0
    with pytest.raises(ValueError, match="Duplicate"):
        summarize(plan, [historical, historical])
    changed = deepcopy(plan)
    changed["seed"] = 1
    with pytest.raises(ValueError, match="Plan changed"):
        summarize(changed, [])
    assert plan["plan_sha256"] == sha(
        {key: value for key, value in plan.items() if key != "plan_sha256"}
    )


@pytest.mark.parametrize("value", [True, -1, 101, None])
def test_invalid_lifetime_count_is_never_assumed_fresh(value):
    plan = plan_for({"one": value})
    assert plan["eligible_functions"] == 0


def test_arm_budget_must_allow_actual_adaptive_selection_after_worst_case_warmup():
    plan = plan_for({"one": 50}, action_count=12)
    assert plan["eligible_functions"] == 0
    assert (
        next(row for row in plan["excluded_functions"] if row["case"] == "one")["reason"]
        == "insufficient_equal_budget"
    )
    assert build_plan(CATALOG, {"one": 7}, HASH)["eligible_functions"] == 0


def test_existing_unused_control_reservations_are_preserved():
    plan = build_plan(
        CATALOG,
        {"one": 7},
        HASH,
        action_counts={"one": {"strict": 6, "tolerance": 6}},
        reserved_requests={"one": 50},
    )
    allocation = plan["allocations"][0]
    assert allocation["per_arm_requests"] == 21
    assert (
        sum(
            allocation[key]
            for key in (
                "carried_requests",
                "previous_reserved_requests",
                "reserved_requests",
                "unallocated_requests",
            )
        )
        == 100
    )
