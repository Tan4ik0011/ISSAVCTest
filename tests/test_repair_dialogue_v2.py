import json

from Backend.atomic_json import write_json
from eval.tsvc151 import repair_dialogue_v2 as dialogue
from eval.tsvc151 import repair_pilot_v2 as pilot
from eval.tsvc151.model_call_ledger import CallLedger


def test_analysis_needs_no_hash_and_applies_to_source():
    action = dialogue.parse_action(
        '{"action":"analyze","reads":["a"],"writes":["b"],"index_updates":["i++"],"dependencies":["unknown"]}'
    )
    assert pilot.resolve_action(action, None, {"regions": []})["region_id"] == "SOURCE"


def test_aliases_resolve_to_exact_backend_bindings():
    current = {"patch_id": "a" * 64, "request": {"region_id": "b" * 24}}
    desc = {"regions": [{"region_id": "b" * 24}]}
    action = pilot.resolve_action(
        {"action": "hypothesis", "region_id": "R0"}, current, desc
    )
    assert action["region_id"] == "b" * 24
    assert (
        pilot.resolve_action({"action": "candidate", "patch_id": "current"}, current, desc)[
            "patch_id"
        ]
        == "a" * 64
    )
    assert current["patch_id"] == "a" * 64


def test_analysis_gate_feedback_does_not_request_a_premature_repair():
    context = {
        "source": "fixed",
        "source_regions": {
            "regions": [{"region_id": "b" * 24, "code": "loop", "kind": "FOR_STMT"}]
        },
    }
    history = [
        {
            "turn": 0,
            "action": {"action": "analyze"},
            "result": {"status": "invalid_tool_request", "error": "Unknown region"},
            "proposal": {
                "patch_id": "a" * 64,
                "request": {"region_id": "b" * 24, "replacement": "code"},
            },
            "remaining": {
                "allowed_actions": ["analyze", "finish"],
                "eligible_patch_ids": [],
                "current_patch_id": "a" * 64,
            },
        }
    ]
    messages = dialogue.build_messages("system", context, history)
    packet = json.loads(messages[-1]["content"])
    assert "FIRST analyze" in packet["repair_instruction"]
    assert "not yet allowed" in packet["repair_instruction"]
    assert packet["current_saved_proposal"]["patch_id"] == "current"
    assert packet["current_saved_proposal"]["request"]["region_id"] == "R0"
    assert "a" * 64 not in json.dumps(messages)
    assert context["source"] == "fixed"


def test_whole_controller_accepts_source_analysis_then_alias_patch(tmp_path, monkeypatch):
    folder = tmp_path / "s272"
    folder.mkdir()
    source = "trusted SOURCE"
    key = "a" * 64
    rid = "b" * 24
    p = {
        "case": "s272",
        "phase": "transfer",
        "seed": None,
        "context_tokens": 24576,
        "helpers": {},
        "implementation": "impl",
        "source_sha256": pilot.digest(source),
        "parameters": {"max_tokens": 6144},
        "system": "system",
        "tool_dispatch_limit": 12,
        **pilot.LIMITS,
    }
    (folder / "source.cpp").write_text(source, encoding="utf-8")
    write_json(folder / "protocol.json", p)
    write_json(folder / "state.json", {"status": "prepared"})
    for name in ("calls", "tools"):
        CallLedger(folder / (name + ".sqlite3"), binding=pilot.identity(p), limit=12)
    monkeypatch.setattr(pilot, "hashes", dict)
    monkeypatch.setattr(pilot, "implementation_hash", lambda: "impl")
    monkeypatch.setattr(
        pilot,
        "initialize",
        lambda *_: {
            "source": source,
            "source_regions": {
                "regions": [{"region_id": rid, "kind": "FOR_STMT", "code": "loop"}]
            },
        },
    )
    actions = [
        {
            "action": "analyze",
            "reads": ["a"],
            "writes": ["a"],
            "index_updates": ["i++"],
            "dependencies": ["unknown"],
        },
        {
            "action": "hypothesis",
            "region_id": "R0",
            "claim": "c",
            "replacement": "changed code",
        },
        {"action": "candidate", "patch_id": "current"},
    ]
    generated = []

    def request(messages, _protocol, ledger, stage, _tokens, _deadline):
        saved = ledger.success(stage, {"messages": messages})
        if saved:
            return saved
        ticket = ledger.reserve(stage, {"messages": messages})
        action = actions[len(generated)]
        generated.append(action)
        reply = {
            "choices": [
                {"finish_reason": "stop", "message": {"content": json.dumps(action)}}
            ],
            "usage": {"total_tokens": 7},
        }
        ledger.finish(ticket, status="success", response=reply)
        return reply

    monkeypatch.setattr(pilot, "request", request)

    class Tools:
        def get_patch(self, _id):
            return {
                "patch_id": key,
                "request": {"claim": "c", "region_id": rid, "replacement": "changed code"},
            }

    monkeypatch.setattr(pilot, "_tool", lambda *_: Tools())

    def dispatch(_folder, _source, _protocol, action, _current, _turn, _timeout):
        if action["action"] == "analyze":
            return {"status": "analysis_recorded"}
        if action["action"] == "hypothesis":
            assert action["region_id"] == rid
            return {
                "status": "no_counterexample",
                "compiled": True,
                "experiments_executed": 1,
                "executed": True,
                "compiler_work_performed": True,
                "patch_id": key,
            }
        assert action["patch_id"] == key
        return {
            "status": "pending_manual_review",
            "public_passed": True,
            "closed_passed": True,
            "speed": {"status": "confirmed"},
        }

    monkeypatch.setattr(pilot, "dispatch", dispatch)
    state = pilot.run_case(folder)
    assert state["model_calls"] == 3
    assert pilot.read(folder / "results.json")[1]["model_action"]["region_id"] == "R0"
    assert pilot.run_case(folder) == state and len(generated) == 3


def test_task_budget_carries_paid_calls_from_previous_v2(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "ROOT", tmp_path)
    folder = tmp_path / "work/prior/s272"
    folder.mkdir(parents=True)
    write_json(
        folder.parent / "repair-pilot.json",
        {"version": pilot.VERSION, "tasks": [{"case": "s272", "directory": "s272"}]},
    )
    write_json(
        folder / "state.json",
        {"status": "finished", "seconds": 3, "counters": {"compilation_requests": 1}},
    )
    ledger = CallLedger(folder / "calls.sqlite3", binding="binding", limit=3)
    ticket = ledger.reserve("turn0", {"messages": []})
    ledger.finish(ticket, status="success", response={"usage": {"total_tokens": 17}})
    tools = CallLedger(folder / "tools.sqlite3", binding="binding", limit=3)
    ticket = tools.reserve("probe", {"request": "bad compilation"})
    tools.finish(ticket, status="success", response={"status": "compile_error"})
    usage = pilot.carried_usage("s272")
    assert usage == {**dict.fromkeys(pilot.LIMITS, 0), "calls": 1, "tokens": 17,
                     "seconds": 3, "compilation_requests": 1}
