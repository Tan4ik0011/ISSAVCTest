"""Plans cannot certify themselves or weaken the pinned source contract."""

from copy import deepcopy
from pathlib import Path

import pytest

from Backend import semantic_plan
from Backend.candidate_patch import digest
from Backend.tsvc_context import split_context

SOURCE = Path("eval/tsvc151/sources/s271.cpp").read_text(encoding="utf-8")
EFFECT = {
    "output": "a",
    "predicate": ["gt", ["load", "b"], ["fp32", "00000000"]],
    "active": ["add", ["load", "a"], ["mul", ["load", "b"], ["load", "c"]]],
    "inactive": ["load", "a"],
}


@pytest.fixture
def plan():
    facts = semantic_plan.source_facts(SOURCE)
    assert facts["status"] == "supported"
    return {
        "version": semantic_plan.VERSION,
        "source_sha256": digest(SOURCE),
        "contract_sha256": facts["contract_sha256"],
        "lane_width": 8,
        "effect": deepcopy(EFFECT),
    }


def test_supported_plan_is_bound_to_source_and_contract(plan):
    result = semantic_plan.check_plan(SOURCE, plan)
    assert result["status"] == "verified"
    assert result["source_sha256"] == digest(SOURCE)
    assert result["plan_sha256"] == semantic_plan.plan_digest(plan)
    assert result["formal_proof"] is False


@pytest.mark.parametrize("field", ["source_sha256", "contract_sha256"])
def test_plan_from_another_binding_is_rejected(plan, field):
    plan[field] = "0" * 64
    assert semantic_plan.check_plan(SOURCE, plan)["status"] == "rejected"


@pytest.mark.parametrize("width", [True, False, 4, 8.0, "8", 16])
def test_width_is_an_exact_supported_integer(plan, width):
    plan["lane_width"] = width
    assert semantic_plan.check_plan(SOURCE, plan)["status"] == "rejected"


def test_unknown_memory_id_is_not_a_model_supplied_alias_proof(plan):
    plan["effect"]["active"][1] = ["load", "my_a"]
    assert semantic_plan.check_plan(SOURCE, plan)["status"] == "rejected"


def test_repeated_json_keys_are_rejected():
    with pytest.raises(semantic_plan.PlanError, match="Duplicate"):
        semantic_plan.parse_plan('{"lane_width":8,"lane_width":4}')


@pytest.mark.parametrize("raw", ['{"x":NaN}', '{"x":Infinity}', "[]", "```json\n{}\n```"])
def test_non_json_or_nonfinite_or_non_object_transport_is_rejected(raw):
    with pytest.raises(semantic_plan.PlanError):
        semantic_plan.parse_plan(raw)


def test_extra_self_approval_fields_are_rejected(plan):
    plan["verified"] = True
    assert semantic_plan.check_plan(SOURCE, plan)["status"] == "rejected"


def test_true_branch_and_false_branch_cannot_be_swapped(plan):
    effect = plan["effect"]
    effect["active"], effect["inactive"] = effect["inactive"], effect["active"]
    assert semantic_plan.check_plan(SOURCE, plan)["status"] != "verified"


def test_unsupported_arithmetic_identity_is_not_called_wrong(plan):
    # A different tree can still be equivalent; this checker does not prove
    # arbitrary algebraic identities or silently reorder floating arithmetic.
    plan["effect"]["active"] = ["add", EFFECT["active"][2], ["load", "a"]]
    assert semantic_plan.check_plan(SOURCE, plan)["status"] == "unsupported"


@pytest.mark.parametrize("node", [["fma", "a", "b", "c"], ["load", "a", "extra"]])
def test_unknown_or_malformed_operation_cannot_enter_a_plan(plan, node):
    plan["effect"]["active"] = node
    assert semantic_plan.check_plan(SOURCE, plan)["status"] == "rejected"


def test_oversize_response_and_nested_nodes_are_bounded(plan):
    with pytest.raises(semantic_plan.PlanError, match="size"):
        semantic_plan.parse_plan(" " * (semantic_plan.MAX_PLAN_BYTES + 1))
    for _ in range(40):
        plan["effect"]["active"] = ["add", ["load", "a"], plan["effect"]["active"]]
    assert semantic_plan.check_plan(SOURCE, plan)["status"] == "rejected"


def test_prompts_keep_source_once_and_do_not_include_a_filled_answer(plan):
    messages = semantic_plan.build_plan_messages(SOURCE)
    assert [m["role"] for m in messages] == ["system", "user"]
    environment, function = split_context(SOURCE)
    assert sum(m["content"].count(environment) for m in messages) == 1
    assert sum(m["content"].count(function) for m in messages) == 1
    assert "TARGET_FUNCTION (replace only this function):" in messages[-1]["content"]
    assert '"active": ["add", ["load", "a"]' not in str(messages)
    assert "NaN" in str(messages) and "FMA" in str(messages)
    code_messages = semantic_plan.build_code_messages(SOURCE, plan)
    assert sum(m["content"].count(environment) for m in code_messages) == 1
    assert sum(m["content"].count(function) for m in code_messages) == 1
    target = code_messages[-1]["content"].split("TARGET_FUNCTION", 1)[1]
    assert "void s151s" not in target
    assert "ONLY" in code_messages[-1]["content"]


def test_bad_plan_does_not_receive_a_code_generation_prompt(plan):
    plan["source_sha256"] = "0" * 64
    with pytest.raises(semantic_plan.PlanError):
        semantic_plan.build_code_messages(SOURCE, plan)


def test_observe_mode_accepts_bound_bad_effect_but_does_not_claim_approval(plan):
    plan["effect"]["active"], plan["effect"]["inactive"] = (
        plan["effect"]["inactive"], plan["effect"]["active"]
    )
    with pytest.raises(semantic_plan.PlanError):
        semantic_plan.build_code_messages(SOURCE, plan)
    messages = semantic_plan.build_code_messages(SOURCE, plan, require_verified=False)
    prompt = str(messages)
    assert "UNVERIFIED PROPOSAL" in prompt
    assert "CHECKED PLAN" not in prompt
    assert "SOURCE and the fixed contract take precedence" in prompt
    assert "The unverified proposal is not a required effect" in prompt
    assert "No FMA" in prompt


@pytest.mark.parametrize("field", ["source_sha256", "contract_sha256"])
def test_observe_mode_cannot_borrow_another_binding(plan, field):
    plan[field] = "0" * 64
    with pytest.raises(semantic_plan.PlanError):
        semantic_plan.build_code_messages(SOURCE, plan, require_verified=False)


def test_decoder_schema_binds_transport_but_does_not_supply_the_answer():
    transport = semantic_plan.plan_response_format(SOURCE)
    schema = transport["json_schema"]["schema"]
    assert transport["schema"] == schema
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == semantic_plan.KEYS
    assert schema["properties"]["source_sha256"]["const"] == digest(SOURCE)
    effect = schema["properties"]["effect"]
    assert set(effect["required"]) == semantic_plan.EFFECT_KEYS
    assert effect["properties"]["predicate"]["type"] == "array"
    assert "const" not in effect["properties"]["predicate"]
    assert "const" not in effect["properties"]["active"]


def test_decoder_disallows_prose_in_place_of_typed_operands():
    schema = semantic_plan.plan_response_format(SOURCE)["schema"]

    def visit(value):
        if isinstance(value, dict):
            if value.get("type") == "string":
                assert "enum" in value or "pattern" in value
            if value.get("type") == "array":
                assert isinstance(value["items"], list)
                assert value["minItems"] == value["maxItems"] == len(value["items"])
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(schema)
