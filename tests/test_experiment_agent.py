import json

import pytest

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest
from eval.tsvc151 import experiment_agent as agent
from eval.tsvc151.model_call_ledger import CallLedger


@pytest.mark.parametrize(
    "value",
    [
        [],
        {},
        {"action": "lookup", "name": "x"},
        {"action": "candidate", "code": 5},
        {"action": "finish", "reason": "", "extra": ""},
    ],
)
def test_reject_invalid_actions(value):
    with pytest.raises(ValueError):
        agent.parse_action(json.dumps(value), "A")


def test_tool_actions_only_in_c():
    text = '{"action":"hypothesis","original":"x","proposed":"x+0.0f","dtype":"float"}'
    assert agent.parse_action(text, "C")["action"] == "hypothesis"
    with pytest.raises(ValueError):
        agent.parse_action(text, "B")


def test_reserved_model_call_is_never_replayed(tmp_path, monkeypatch):
    protocol = {"parameters": {"max_tokens": 100}, "tokens": 1000}
    ledger = CallLedger(tmp_path / "calls.db", binding="test")
    messages = [{"role": "user", "content": "hello"}]
    ledger.reserve(
        "turn-000", {"model": agent.MODEL, "messages": messages, **protocol["parameters"]}
    )
    monkeypatch.setattr(agent, "http_json", lambda *_a, **_kw: pytest.fail("HTTP repeated"))
    with pytest.raises(ValueError, match="audit before retry"):
        agent.model_reply(messages, protocol, ledger, "turn-000", 20, 0)


def test_missing_history_cannot_reset_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "ROOT", tmp_path)
    monkeypatch.setattr(agent, "hashes", lambda: {})
    monkeypatch.setattr(agent, "implementation_hash", lambda: "impl")
    (tmp_path / "source.cpp").write_text("source")
    write_json(
        tmp_path / "protocol.json",
        {"helpers": {}, "implementation": "impl", "source_sha256": digest("source")},
    )
    write_json(tmp_path / "state.json", {"status": "running", "started_at": 1})
    with pytest.raises(RuntimeError, match="history missing"):
        agent.run(tmp_path)


def test_terminal_receipt_detects_deleted_evidence(tmp_path):
    (tmp_path / "result.json").write_text("{}")
    agent.terminal_receipt(tmp_path)
    agent.terminal_receipt(tmp_path, verify=True)
    (tmp_path / "result.json").unlink()
    with pytest.raises(ValueError, match="missing or changed"):
        agent.terminal_receipt(tmp_path, verify=True)


def test_external_controller_logs_are_not_numerical_evidence(tmp_path):
    (tmp_path / "result.json").write_text("{}")
    (tmp_path / "controller.log").write_text("started")
    agent.terminal_receipt(tmp_path)
    (tmp_path / "controller.log").write_text("finished")
    agent.terminal_receipt(tmp_path, verify=True)


def test_invalid_model_answer_is_charged_and_next_action_can_finish(tmp_path, monkeypatch):
    from Backend import experiment_context

    monkeypatch.setattr(agent, "ROOT", tmp_path)
    monkeypatch.setattr(agent, "hashes", lambda: {})
    monkeypatch.setattr(agent, "implementation_hash", lambda: "impl")
    protocol = {
        "helpers": {},
        "implementation": "impl",
        "source_sha256": digest("source"),
        "calls": 2,
        "case": "s271",
        "seconds": 1800,
        "mode": "C",
        "experiments": 1,
        "candidates": 1,
        "tokens": 1000,
    }
    (tmp_path / "source.cpp").write_text("source")
    write_json(tmp_path / "protocol.json", protocol)
    write_json(tmp_path / "state.json", {"status": "prepared"})
    write_json(tmp_path / "baseline-result.json", {"passed": True})
    write_json(tmp_path / "source-measurement.json", {})
    for name in ("calls", "tools"):
        CallLedger(
            tmp_path / (name + ".sqlite3"), binding=agent.identity(protocol), limit=2
        )
    monkeypatch.setattr(
        experiment_context,
        "build_brief",
        lambda *_a, **_kw: {"base": {"source": "compact", "contract": {}}, "facts": {}},
    )

    def respond(_messages, _protocol, ledger, stage, _remaining, _used_tokens):
        saved = ledger.success(stage, {"stage": stage})
        if saved is not None:
            return saved
        content = (
            "broken JSON"
            if stage == "turn-000"
            else ('{"action":"finish","reason":"done"}')
        )
        result = {
            "usage": {"total_tokens": 50},
            "choices": [{"finish_reason": "stop", "message": {"content": content}}],
        }
        ticket = ledger.reserve(stage, {"stage": stage})
        ledger.finish(ticket, status="success", response=result)
        return result

    monkeypatch.setattr(agent, "model_reply", respond)
    result = agent.run(tmp_path)
    assert result["model_calls"] == 2
    assert result["tokens"] == 100
    assert agent.read(tmp_path / "results.json")[0]["result"]["status"] == "invalid_action"
    assert agent.run(tmp_path) == result
    # An expired resume must reconstruct paid calls rather than overwrite usage with zero.
    result["status"] = "needs_attention"
    result["started_at"] -= 1900
    write_json(tmp_path / "state.json", result)
    resumed = agent.run(tmp_path)
    assert resumed["model_calls"] == 2
    assert resumed["tokens"] == 100
