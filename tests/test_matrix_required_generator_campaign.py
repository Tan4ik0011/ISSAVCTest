import json

import pytest
import test_matrix33_repair_campaign as helpers
from test_matrix33_repair_campaign import prepared as prepared

from eval.tsvc151 import matrix_required_generator_campaign as campaign


@pytest.fixture(autouse=True)
def bind_required_campaign(monkeypatch):
    monkeypatch.setattr(helpers, "campaign", campaign)


def generated():
    return {"action": "check_generated", "proposal_id": "known"}


def own_code():
    return {
        "action": "generate",
        "region_id": helpers.REGION,
        "replacement": "void example() { repaired(); }",
        "claim": "repair the observed counterexample",
        "headers": [],
    }


def test_schema_requires_selected_proposal_before_own_code_or_finish():
    schema = campaign.action_schema(
        {"hypothesis": "unverified", "required_generator_check_performed": False},
        {"regions": []},
        {"known": {}},
        {"tools": 2, "checks": 2},
    )["schema"]
    assert schema["properties"]["action"] == {"const": "check_generated"}
    assert schema["properties"]["proposal_id"] == {"enum": ["known"]}
    assert schema["additionalProperties"] is False


@pytest.mark.parametrize(
    "forbidden",
    [own_code(), {"action": "finish", "category": "exhausted", "reason": "no idea"}],
)
def test_runtime_rejects_early_own_code_or_finish_and_charges_call(prepared, forbidden):
    folder, _ = prepared(3)
    state = helpers.execute(folder, [helpers.HYPOTHESIS, forbidden, generated()])
    assert state["status"] == "gain_pending_manual_review"
    assert state["model_calls"] == 3
    assert state["required_generator_check_performed"] is True
    assert state["required_generator_proposal_id"] == "known"
    assert len(helpers.Tools.early_calls) == 1
    assert helpers.Tools.full_calls == ["saved-exact-id"]
    packet = json.loads(
        campaign.read(folder / "turn-002/messages.json")["messages"][-1]["content"]
    )
    assert packet["feedback"]["stage"] == "request_rejected"
    assert "choose and check" in packet["feedback"]["error"]


def test_invalid_proposal_cannot_satisfy_required_check(prepared):
    folder, _ = prepared(3)
    state = helpers.execute(
        folder,
        [
            helpers.HYPOTHESIS,
            {"action": "check_generated", "proposal_id": "invented"},
            generated(),
        ],
    )
    assert state["model_calls"] == 3
    assert state["required_generator_proposal_id"] == "known"
    assert len(helpers.Tools.early_calls) == 1


def test_actual_failed_generated_check_allows_model_repair(prepared, monkeypatch):
    folder, _ = prepared(3)

    def early(self, patch):
        self.early_calls.append(patch)
        if len(self.early_calls) == 1:
            return {
                "status": "counterexample",
                "executed": True,
                "patch_id": "wrong-generated-id",
                "input_recipe": {"seed": 17},
            }
        return {
            "status": "no_counterexample",
            "executed": True,
            "patch_id": "saved-exact-id",
        }

    monkeypatch.setattr(helpers.Tools, "hypothesis", early)
    state = helpers.execute(folder, [helpers.HYPOTHESIS, generated(), own_code()])
    assert state["status"] == "gain_pending_manual_review"
    assert state["model_calls"] == 3
    assert state["early_checks"] == 2
    assert helpers.Tools.full_calls == ["saved-exact-id"]
    packet = json.loads(
        campaign.read(folder / "turn-002/messages.json")["messages"][-1]["content"]
    )
    assert packet["required_generator_check_performed"] is True
    assert packet["last_checked_feedback"]["input_recipe"] == {"seed": 17}


def test_no_proposals_explicitly_unsupported_without_model_or_fallback(prepared):
    folder, _ = prepared(4)
    state = campaign.run_case(
        folder,
        tools_factory=helpers.Tools,
        diagnostic_provider=lambda _f, source, _c: {
            "source_sha256": campaign.digest(source)
        },
        proposal_provider=lambda _s, _d: {"proposals": [], "unsupported_reason": "none"},
        model_request=lambda *_args: pytest.fail("No model request for unsupported case"),
        budget_provider=lambda: pytest.fail(
            "No model-budget dispatch for unsupported case"
        ),
    )
    assert state["status"] == "unsupported_no_generator_proposals"
    assert state["model_calls"] == 0
    assert state["early_checks"] == state["checks"] == 0
    assert not state["required_generator_check_performed"]


def test_protocol_explicitly_labels_required_generator_mode(prepared):
    folder, _ = prepared(4)
    protocol = campaign.read(folder / "protocol.json")
    assert protocol["mandatory_generator_check"] is True
    assert protocol["context_tokens"] == 24576
    assert protocol["historical_budget"]["spent"] == 94
    assert protocol["version"] == "matrix-required-generator-v1"
