import json

import pytest

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest
from eval.tsvc151 import early_agent as agent
from eval.tsvc151.model_call_ledger import CallLedger


def test_no_candidate_until_real_experiment_and_no_last_turn_tool_waste():
    protocol = {"calls": 6, "mode": "C", "candidates": 4, "experiments": 3}
    counts = {"candidates": 0, "experiments": 0}
    assert "candidate" not in agent.useful_actions(protocol, counts, False)
    assert agent.useful_actions(protocol, counts, False, 1) == ["finish"]
    assert agent.useful_actions(protocol, counts, True, 1) == ["finish", "candidate"]
    counts["candidates"] = 4
    assert agent.useful_actions(protocol, counts, True) == ["finish"]


@pytest.mark.parametrize(
    "value",
    [
        [],
        {},
        {"action": "candidate", "code": "x"},
        {"action": "candidate", "code": "x", "evidence": [], "revision": "r"},
    ],
)
def test_invalid_c_action_schema(value):
    with pytest.raises(ValueError):
        agent.parse_action(json.dumps(value), "C")


def test_a_b_c_do_not_share_tool_actions():
    text = '{"action":"lookup","name":"_mm256_add_ps"}'
    assert agent.parse_action(text, "C")["action"] == "lookup"
    for mode in "AB":
        with pytest.raises(ValueError):
            agent.parse_action(text, mode)


def test_rich_evidence_is_normalized_without_losing_model_explanation():
    result = agent.parse_action(
        json.dumps(
            {
                "action": "candidate",
                "code": "code",
                "revision": "Reject disproven idea",
                "evidence": [{"turn_number": 2, "impact": "signed zero mismatch"}],
            }
        ),
        "C",
    )
    assert result["evidence"] == [2]
    assert result["evidence_details"][0]["impact"] == "signed zero mismatch"


def setup_run(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "ROOT", tmp_path)
    monkeypatch.setattr(agent, "hashes", lambda: {})
    monkeypatch.setattr(agent, "implementation_hash", lambda: "impl")
    monkeypatch.setattr(
        agent,
        "build_brief",
        lambda *_a, **_kw: {"base": {"source": "source"}, "facts": {"measurements": {}}},
    )
    protocol = {
        "version": agent.VERSION,
        "helpers": {},
        "implementation": "impl",
        "source_sha256": digest("source"),
        "mode": "C",
        "case": "s271",
        "calls": 6,
        "candidates": 4,
        "experiments": 3,
        "seconds": 1800,
        "tokens": 60000,
        "calibration": None,
        "system": "test",
        "parameters": {"max_tokens": 6144},
    }
    (tmp_path / "source.cpp").write_text("source")
    write_json(tmp_path / "protocol.json", protocol)
    write_json(tmp_path / "state.json", {"status": "prepared"})
    write_json(tmp_path / "baseline-result.json", {"passed": True})
    write_json(tmp_path / "source-measurement.json", {})
    for kind in ("calls", "tools"):
        CallLedger(
            tmp_path / (kind + ".sqlite3"), binding=agent.identity(protocol), limit=6
        )
    return protocol


def test_gate_delivery_budgets_and_exact_replay(tmp_path, monkeypatch):
    setup_run(tmp_path, monkeypatch)
    hypothesis = {
        "action": "hypothesis",
        "target_excerpt": "source",
        "claim": "unsupported",
        "kind": "scalar",
        "dtype": "float",
        "original": "-x",
        "proposed": "0.0f-x",
    }
    actions = [
        {"action": "candidate", "code": "early", "evidence": [0], "revision": "premature"},
        {"action": "lookup", "name": "_mm256_add_ps"},
        hypothesis,
        {**hypothesis, "claim": "check signed zero"},
        {
            "action": "candidate",
            "code": "fixed",
            "evidence": [3],
            "revision": "Preserve -0 instead of subtracting from +0",
        },
    ]
    dispatched = []
    payloads = []

    def http(url, payload=None, **_kwargs):
        if url.endswith("/apply-template"):
            return {"prompt": "test"}
        if url.endswith("/tokenize"):
            return {"tokens": [1]}
        if url.endswith("/props"):
            return {
                "model_alias": agent.old.MODEL,
                "model_path": agent.old.MODEL_PATH,
                "default_generation_settings": {"n_ctx": 16384},
            }
        if url.endswith("/slots"):
            return []
        payloads.append(json.loads(json.dumps(payload)))
        return {
            "usage": {"total_tokens": 10},
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"content": json.dumps(actions.pop(0))},
                }
            ],
        }

    def dispatch(_output, action, _reply, _protocol, _source, _timeout):
        dispatched.append(action["action"])
        if action["action"] == "lookup":
            return {"status": "found", "availability": "available"}
        if action["action"] == "candidate":
            return {"status": "accepted", "accepted": True}
        if action["claim"] == "unsupported":
            return {"status": "unsupported_hypothesis", "executed": False}
        return {
            "status": "counterexample",
            "reports": [
                {"counterexample": {"expected_bits": "80000000", "actual_bits": "00000000"}}
            ],
        }

    monkeypatch.setattr(agent.old, "http_json", http)
    monkeypatch.setattr(agent, "dispatch", dispatch)
    state = agent.run(tmp_path)
    assert state["model_calls"] == 5 and state["tokens"] == 50
    assert state["candidates"] == 1 and state["experiments"] == 3
    assert dispatched == ["lookup", "hypothesis", "hypothesis", "candidate"]
    assert "80000000" in payloads[-1]["messages"][-1]["content"]
    state["status"] = "needs_attention"
    state["started_at"] -= 1900
    write_json(tmp_path / "state.json", state)
    monkeypatch.setattr(
        agent.old, "http_json", lambda *_a, **_kw: pytest.fail("Repeated HTTP")
    )
    resumed = agent.run(tmp_path)
    assert resumed["tokens"] == 50 and resumed["model_calls"] == 5
    assert len(dispatched) == 4


def test_missing_dispatch_history_stops(tmp_path, monkeypatch):
    setup_run(tmp_path, monkeypatch)
    (tmp_path / "calls.sqlite3").unlink()
    with pytest.raises(RuntimeError, match="history missing"):
        agent.run(tmp_path)
