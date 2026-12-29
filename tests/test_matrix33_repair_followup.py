"""Regressions for follow-up changes; no live model or native workloads."""

import json

import test_matrix33_repair_campaign as helpers
from test_matrix33_repair_campaign import prepared as prepared


def _generate():
    return {
        "action": "generate",
        "region_id": helpers.REGION,
        "replacement": "void example() { changed(); }",
        "claim": "test",
        "headers": [],
    }


def _packet(folder, turn):
    saved = helpers.campaign.read(folder / f"turn-{turn:03d}/messages.json")
    return json.loads(saved["messages"][-1]["content"])


def test_invalid_proposal_does_not_erase_checked_counterexample(prepared, monkeypatch):
    folder, _ = prepared(4)
    found = {
        "n": 40,
        "seed": 19,
        "profile": "signed_zero",
        "arrays": {"a": {"0": "-0"}},
    }
    result = {
        "status": "counterexample",
        "executed": True,
        "input_recipe": found,
        "error": "signed-zero output differs",
        "patch_id": "checked-wrong-id",
    }

    def early(self, patch):
        self.early_calls.append(patch)
        return result

    monkeypatch.setattr(helpers.Tools, "hypothesis", early)
    state = helpers.execute(
        folder,
        [
            helpers.HYPOTHESIS,
            _generate(),
            {"action": "check_generated", "proposal_id": "not-supplied"},
            {"action": "finish", "category": "no_next_action", "reason": "No idea"},
        ],
    )
    packet = _packet(folder, 3)
    assert packet["feedback"]["stage"] == "request_rejected"
    assert packet["last_checked_feedback"] == result
    assert packet["current_request"]["replacement"] == _generate()["replacement"]
    assert state["model_calls"] == 4
    assert len(helpers.Tools.early_calls) == 1
    assert helpers.Tools.full_calls == []


def test_expired_deadline_after_model_response_prevents_early_dispatch(
    prepared, monkeypatch
):
    folder, _ = prepared(2)
    clock = [100.0]
    monkeypatch.setattr(helpers.campaign.time, "time", lambda: clock[0])
    original_model = helpers.model

    def model(actions):
        dispatch = original_model(actions)
        count = 0

        def advance_after_response(*args):
            nonlocal count
            reply = dispatch(*args)
            count += 1
            if count == 2:
                clock[0] = 111.0
            return reply

        return advance_after_response

    monkeypatch.setattr(helpers, "model", model)
    state = helpers.execute(
        folder, [helpers.HYPOTHESIS, _generate()], campaign_deadline=110.0
    )
    assert state["status"] == "time_budget_exhausted"
    assert state["model_calls"] == 2
    assert state["early_checks"] == state["checks"] == 0
    assert helpers.Tools.early_calls == helpers.Tools.full_calls == []
    assert state["native_operations"] == 3  # description, diagnostics, generator list


def test_expired_deadline_during_early_check_prevents_full_promotion(
    prepared, monkeypatch
):
    folder, _ = prepared(2)
    clock = [100.0]
    monkeypatch.setattr(helpers.campaign.time, "time", lambda: clock[0])

    def early(self, patch):
        self.early_calls.append(patch)
        clock[0] = 111.0
        return {
            "status": "no_counterexample",
            "executed": True,
            "patch_id": "saved-exact-id",
        }

    monkeypatch.setattr(helpers.Tools, "hypothesis", early)
    state = helpers.execute(
        folder, [helpers.HYPOTHESIS, _generate()], campaign_deadline=110.0
    )
    assert state["status"] == "time_budget_exhausted"
    assert state["model_calls"] == 2
    assert state["early_checks"] == 1
    assert state["checks"] == 0
    assert helpers.Tools.full_calls == []
    assert state["native_operations"] == 4
