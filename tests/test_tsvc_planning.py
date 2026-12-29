"""Source-only TSVC2 planning must preserve uncertainty and the pinned corpus."""

import json
from pathlib import Path

import pytest

from Backend.candidate_patch import function_contract
from Backend.tsvc_context import catalog
from Backend.tsvc_planning import _syntax_features, plan_source

ROOT = Path(__file__).resolve().parents[1]


def source(name):
    case = next(case for case in catalog()["cases"] if case["id"] == name)
    return (ROOT / case["source"]).read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["s1113", "s293"])
def test_fixed_element_dependency_gets_a_boundary_goal(name):
    plan = plan_source(source(name))
    assert plan["features"]["fixed_element_hazard"]
    assert plan["next_goal"]["id"] == "boundary_split"
    assert "source order" in " ".join(plan["next_goal"]["requires_proof"]).lower()
    assert plan["legality"].startswith("unknown")


def test_scalar_fp_recurrence_keeps_order_and_has_no_relaxed_goal():
    plan = plan_source(source("s311"))
    assert plan["features"]["scalar_fp_recurrence"]
    assert plan["next_goal"]["id"] == "ordered_term_pack"
    assert all(goal["arithmetic_mode"] == "strict" for goal in plan["goals"])
    assert "No reassociation or FMA" in plan["arithmetic_policy"]


def test_indirect_destinations_keep_duplicate_index_obligation():
    plan = plan_source(source("s491"))
    assert plan["features"]["indirect_write"]
    assert plan["next_goal"]["id"] == "indexed_lanes"
    assert any("duplicate" in proof for proof in plan["next_goal"]["requires_proof"])


def test_helper_only_kernel_is_retained_for_review():
    plan = plan_source(source("s151"))
    assert plan["features"]["loop_count"] == 0
    assert plan["features"]["helper_calls"]
    assert plan["tier"] == "review"
    assert plan["next_goal"]["id"] == "helper_review"
    assert "immutable" in plan["next_goal"]["instruction"]


def test_pointwise_goal_does_not_claim_independence_or_measured_gain():
    plan = plan_source(source("va"))
    assert plan["next_goal"]["id"] == "independent_pack"
    assert plan["checks"] == {
        "correctness": "not_run", "simd": "not_run", "speedup": "not_measured",
    }
    assert "unknown" in plan["legality"]


def test_matrix_and_alias_obligations_are_visible():
    assert plan_source(source("s231"))["features"]["nested_loops"]
    alias = plan_source(source("s1421"))
    assert alias["features"]["pointer_alias"]
    assert any("alias" in blocker for blocker in alias["blockers"])


def test_branch_and_recurrence_obligations_are_both_retained():
    plan = plan_source(source("s3113"))
    assert plan["features"]["scalar_fp_recurrence"]
    assert plan["features"]["control_flow"]
    ids = [goal["id"] for goal in plan["goals"]]
    assert "ordered_term_pack" in ids and "control_regions" in ids


def test_all_pinned_functions_are_retained_with_hashes_and_unknown_legality():
    plans = [plan_source(source(case["id"])) for case in catalog()["cases"]]
    assert len(plans) == len({plan["case_id"] for plan in plans}) == 151
    for case, plan in zip(catalog()["cases"], plans, strict=True):
        assert plan["source_sha256"] == case["source_sha256"]
        assert plan["harness_kind"] == "tsvc_context"
        assert plan["next_goal"] == plan["goals"][0]
        assert plan["legality"].startswith("unknown")
    assert "qualification" not in json.dumps(plans)


def test_planning_rejects_modified_or_non_tsvc_source():
    with pytest.raises(ValueError):
        plan_source("float f(int n) { return n; }")
    with pytest.raises(ValueError):
        plan_source(source("va").replace("a[i] = b[i]", "a[i] = b[i] + 1"))


def test_syntax_features_are_name_invariant_and_mutated_indices_are_not_invariant():
    code = "void f(float*a,float*b,int n){for(int i=0;i<n;++i)a[i]=a[n/2]+b[i];}"
    renamed = (
        "void g(float*out,float*in,int count){"
        "for(int j=0;j<count;++j)out[j]=out[count/2]+in[j];}"
    )
    features = _syntax_features(function_contract(code)[1])[0]
    assert features == _syntax_features(function_contract(renamed)[1])[0]
    varying = "void f(float*a,int n){int k=0;for(int i=0;i<n;++i){a[i]=a[k];++k;}}"
    assert not _syntax_features(function_contract(varying)[1])[0]["fixed_element_hazard"]


def test_matrix_row_address_is_not_a_separate_scalar_read():
    code = (
        "void f(float a[][4]){for(int i=0;i<4;++i)"
        "for(int j=0;j<4;++j)a[i][j]=a[i][j]+1.0f;}"
    )
    features = _syntax_features(function_contract(code)[1])[0]
    assert features["nested_loops"]
    assert not features["shifted_self_access"]
    assert not features["fixed_element_hazard"]


def test_predeclared_induction_still_exposes_fixed_element_boundary():
    code = "void f(float*a,int n){int i;for(i=0;i<n;++i)a[i]=a[n/2];}"
    features = _syntax_features(function_contract(code)[1])[0]
    assert features["fixed_element_hazard"]
