import copy
import json
from pathlib import Path

import pytest

from eval.tsvc151.matrix_model_actions import (
    ActionRejectedError,
    build_messages,
    parse_action,
    parse_response,
    prepare_context,
)
from eval.tsvc151.matrix_schedule_search_v2 import propose
from eval.tsvc151.repair_patch_native import describe_source

SOURCE = Path(__file__).resolve().parents[1] / "eval/tsvc151/sources/s231.cpp"
BUDGET = {
    "calls_remaining": 2,
    "tokens_remaining": 4096,
    "checks_remaining": 1,
    "total_tools_remaining": 1,
}


@pytest.fixture
def context():
    source = SOURCE.read_text(encoding="utf-8")
    description = describe_source(source)
    return prepare_context(source, description, propose(source, description))


def checked(context):
    proposal = context["proposals"][0]
    return [
        {
            "proposal_id": proposal["proposal_id"],
            "source_sha256": context["source_sha256"],
            "candidate_sha256": proposal["candidate_sha256"],
            "receipt_validated": True,
            "requested_in_this_run": True,
            "public_passed": True,
            "closed_passed": True,
            "useful_simd": True,
            "manual_review_accepted": True,
            "speed": {"status": "confirmed"},
            "timings": {"sentinel": "visible only after check"},
        }
    ]


def test_initial_packet_contains_source_and_unverified_plan_not_measurements(context):
    messages = build_messages(context, [], BUDGET)
    packet = json.loads(messages[-1]["content"])
    assert "float s231(" in packet["source_function"]
    assert packet["numerical_contract"]["mode"] == "strict"
    assert packet["source_conditions"]["alias_policy"]
    assert packet["checked_results"] == []
    assert packet["eligible_finish_choices"] == ["keep"]
    assert packet["eligible_checks"] == [context["proposals"][0]["proposal_id"]]
    assert "speed" not in packet["proposals"][0]


def test_check_then_feedback_then_exact_finish(context):
    proposal_id = context["proposals"][0]["proposal_id"]
    action = {"action": "check_candidate", "proposal_id": proposal_id}
    assert parse_action(json.dumps(action), context, [], BUDGET) == action
    # Last response remains valid when this model call has used the final slot.
    exhausted = {
        **BUDGET,
        "calls_remaining": 0,
        "checks_remaining": 0,
        "total_tools_remaining": 0,
    }
    finish = {"action": "finish", "choice": proposal_id, "reason": "Measured gain"}
    assert parse_action(json.dumps(finish), context, checked(context), exhausted) == finish
    messages = build_messages(context, checked(context), BUDGET)
    packet = json.loads(messages[-1]["content"])
    assert packet["eligible_checks"] == []
    assert packet["eligible_finish_choices"] == ["keep", proposal_id]
    assert packet["checked_results"][0]["timings"]["sentinel"]


@pytest.mark.parametrize(
    "text",
    [
        "",
        '{"action":"finish"',
        "[]",
        "null",
        "```json\n{}\n```",
        '{"action":"finish","action":"check_candidate"}',
        '{"action":"finish","choice":NaN,"reason":"x"}',
        '{"action":"finish","choice":"keep","reason":"x","accepted":true}',
        '{"action":"finish","choice":"keep","reason":""}',
        '{"action":"run_shell","command":"malicious"}',
        '{"action":"check_candidate","proposal_id":"unknown"}',
        '{"action":"check_candidate","proposal_id":[]}',
    ],
)
def test_malformed_and_self_certifying_responses_still_spend_call(context, text):
    before = copy.deepcopy(context)
    with pytest.raises(ActionRejectedError) as error:
        parse_action(text, context, [], BUDGET)
    assert error.value.model_call_spent is True
    assert context == before


def test_rejects_untested_finish_and_repeat_dispatch(context):
    proposal_id = context["proposals"][0]["proposal_id"]
    with pytest.raises(ActionRejectedError):
        parse_action(
            json.dumps(
                {"action": "finish", "choice": proposal_id, "reason": "I certify it"}
            ),
            context,
            [],
            BUDGET,
        )
    with pytest.raises(ActionRejectedError):
        parse_action(
            json.dumps({"action": "check_candidate", "proposal_id": proposal_id}),
            context,
            checked(context),
            BUDGET,
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("public_passed", False),
        ("closed_passed", False),
        ("useful_simd", False),
        ("manual_review_accepted", False),
        ("speed", {"status": "not_confirmed"}),
    ],
)
def test_all_finish_gates_required(context, field, value):
    rows = checked(context)
    rows[0][field] = value
    with pytest.raises(ActionRejectedError):
        parse_action(
            json.dumps(
                {"action": "finish", "choice": rows[0]["proposal_id"], "reason": "x"}
            ),
            context,
            rows,
            BUDGET,
        )
    keep = {"action": "finish", "choice": "keep", "reason": "No accepted gain"}
    assert parse_action(json.dumps(keep), context, rows, BUDGET) == keep


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("proposal_id", "0" * 64),
        ("source_sha256", "0" * 64),
        ("candidate_sha256", "0" * 64),
        ("receipt_validated", False),
        ("requested_in_this_run", False),
        ("proposal_id", []),
    ],
)
def test_wrong_result_binding_or_unvalidated_receipt_rejected(context, field, value):
    rows = checked(context)
    rows[0][field] = value
    with pytest.raises(ValueError):
        build_messages(context, rows, BUDGET)


@pytest.mark.parametrize("field", ["checks_remaining", "total_tools_remaining"])
def test_exhausted_check_budget_rejects_tool_request(context, field):
    with pytest.raises(ActionRejectedError):
        parse_action(
            json.dumps(
                {
                    "action": "check_candidate",
                    "proposal_id": context["proposals"][0]["proposal_id"],
                }
            ),
            context,
            [],
            {**BUDGET, field: 0},
        )


def test_context_tampering_and_duplicate_results_rejected(context):
    broken = copy.deepcopy(context)
    broken["proposals"][0]["replacement"] = "malicious code"
    with pytest.raises(ValueError):
        build_messages(broken, [], BUDGET)
    with pytest.raises(ValueError):
        build_messages(context, checked(context) * 2, BUDGET)


def test_context_build_rejects_altered_proposal_id_and_candidate_metadata():
    source = SOURCE.read_text(encoding="utf-8")
    description = describe_source(source)
    registry = propose(source, description)
    broken = copy.deepcopy(registry)
    broken["proposals"][0]["proposal_id"] = "0" * 64
    with pytest.raises(ValueError):
        prepare_context(source, description, broken)
    broken = copy.deepcopy(registry)
    broken["proposals"][0]["metadata"]["source_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        prepare_context(source, description, broken)
    with pytest.raises(ValueError):
        prepare_context(source + "\n", description, registry)


@pytest.mark.parametrize("field", ["calls_remaining", "tokens_remaining"])
def test_no_hidden_model_call_when_dispatch_resource_exhausted(context, field):
    with pytest.raises(ValueError):
        build_messages(context, [], {**BUDGET, field: 0})
    with pytest.raises(ValueError):
        build_messages(context, [], {**BUDGET, field: True})


@pytest.mark.parametrize("finish_reason", ["length", "content_filter", "tool_calls", None])
def test_transport_rejects_truncation_even_when_json_is_balanced(context, finish_reason):
    reply = {
        "choices": [
            {
                "finish_reason": finish_reason,
                "message": {
                    "role": "assistant",
                    "content": json.dumps(
                        {"action": "finish", "choice": "keep", "reason": "x"}
                    ),
                },
            }
        ]
    }
    with pytest.raises(ActionRejectedError) as error:
        parse_response(reply, context, [], BUDGET)
    assert error.value.model_call_spent


def test_complete_transport_response_parses_one_action(context):
    action = {"action": "finish", "choice": "keep", "reason": "No check chosen"}
    reply = {
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": json.dumps(action)},
            }
        ]
    }
    assert parse_response(reply, context, [], BUDGET) == action


def test_rejects_measurement_metadata_in_initial_plan():
    source = SOURCE.read_text(encoding="utf-8")
    description = describe_source(source)
    registry = propose(source, description)
    registry["proposals"][0]["metadata"]["extra"] = {"speed": {"status": "confirmed"}}
    with pytest.raises(ValueError, match="measured results"):
        prepare_context(source, description, registry)
