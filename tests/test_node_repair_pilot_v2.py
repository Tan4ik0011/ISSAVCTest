import json

from eval.tsvc151 import node_repair_pilot_v2 as feedback
from eval.tsvc151.model_call_ledger import CallLedger


def test_feedback_shows_selected_current_node_and_proposed_rejected_code(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(feedback, "ROOT", tmp_path)
    ledger = CallLedger(tmp_path / "calls.sqlite3", binding="x", limit=2)
    target_id = "S" + "a" * 24
    packet = {
        "catalog_binding": {"candidate_sha256": "same", "patch_id": "patch"},
        "editable_targets": [{"target_id": target_id, "code": "int count;"}],
    }
    action = {
        "action": "revise",
        "patch_id": "current",
        "reason": "attempt",
        "edits": [{"target_id": target_id, "code": "for(int i=0;i<n;i++){"}],
    }
    ticket = ledger.reserve("turn-0", {"messages": [{"content": json.dumps(packet)}]})
    ledger.finish(
        ticket,
        status="success",
        response={
            "choices": [
                {"finish_reason": "stop", "message": {"content": json.dumps(action)}}
            ]
        },
    )
    current = {
        "candidate_sha256": "same",
        "patch_id": "patch",
        "request": {"replacement": "int count;"},
    }
    result = feedback.previous_failed_edit(tmp_path, current)
    assert result["applied"] is False
    assert result["edits"] == [
        {
            "target_id": target_id,
            "selected_current_code": "int count;",
            "proposed_code": "for(int i=0;i<n;i++){",
        }
    ]
    assert (
        feedback.previous_failed_edit(tmp_path, {**current, "candidate_sha256": "other"})
        is None
    )
    assert feedback.previous_failed_edit(tmp_path, {**current, "patch_id": "other"}) is None
    context = {"execution_artifact_folder": str(tmp_path)}
    catalog = {
        **packet["catalog_binding"],
        "replacement_sha256": "replacement",
        "targets": packet["editable_targets"],
    }
    message = feedback.messages(
        context,
        current,
        catalog,
        {"status": "node_rejected", "reason": "invalid statement"},
        {},
    )
    shown = json.loads(message[-1]["content"])
    assert shown["previous_failed_edit"]["edits"] == result["edits"]
    assert "execution_artifact_folder" not in shown
    assert context["execution_artifact_folder"] == str(tmp_path)


def test_feedback_never_initializes_a_missing_ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(feedback, "ROOT", tmp_path)
    import pytest

    with pytest.raises(ValueError, match="Missing bound"):
        feedback.previous_failed_edit(tmp_path, {})
    assert not (tmp_path / "calls.sqlite3").exists()


def test_rejected_long_response_is_shown_whole_without_cutting_code(tmp_path, monkeypatch):
    monkeypatch.setattr(feedback, "ROOT", tmp_path)
    ledger = CallLedger(tmp_path / "calls.sqlite3", binding="x", limit=1)
    packet = {"catalog_binding": {"candidate_sha256": "same", "patch_id": "patch"}}
    content = json.dumps(
        {
            "action": "revise",
            "patch_id": "current",
            "reason": "r",
            "edits": [{"target_id": "S" + "a" * 24, "code": "x" * 3000}],
        }
    )
    ticket = ledger.reserve("turn-0", {"messages": [{"content": json.dumps(packet)}]})
    ledger.finish(
        ticket,
        status="success",
        response={
            "choices": [{"finish_reason": "length", "message": {"content": content}}]
        },
    )
    result = feedback.previous_failed_edit(
        tmp_path, {"candidate_sha256": "same", "patch_id": "patch"}
    )
    assert result["raw_response"] == content
    assert result["applied"] is False
