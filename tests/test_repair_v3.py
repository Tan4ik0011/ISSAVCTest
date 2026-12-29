import json

import pytest

from Backend.atomic_json import write_json
from eval.tsvc151 import repair_dialogue_v3 as dialogue
from eval.tsvc151 import repair_pilot_v3 as pilot
from eval.tsvc151.model_call_ledger import CallLedger


def test_no_search_after_full_candidate_quota_exhausted():
    result = pilot.available(
        {**pilot.LIMITS, "candidates": 0},
        turn=0,
        tokens=0,
        counters={
            "compilation_requests": 0,
            "experiments": 0,
            "candidates": 0,
            "lookups": 0,
        },
        analyzed=True,
        current={"patch_id": "p"},
        eligible=["p"],
        seconds=100,
    )
    assert result["allowed_actions"] == ["finish"]


def test_each_initialization_step_is_clamped_to_remaining_deadline(tmp_path, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(pilot.time, "time", lambda: now[0])
    seen = []

    def native(folder, *, baseline, timeout):
        assert folder == tmp_path and baseline is True
        seen.append(("baseline", timeout))
        now[0] += 12
        return {"passed": True, "source_sha256": pilot.digest("source")}

    monkeypatch.setattr(pilot.old, "native", native)
    monkeypatch.setattr(pilot, "build_brief", lambda *_a, **_kw: {"base": {}, "facts": {}})
    write_json(tmp_path / "source-measurement.json", {})
    write_json(tmp_path / "baseline/cases/s124.json", {})

    class Tools:
        def describe(self):
            seen.append(("describe", self.timeout))
            now[0] += 12
            return {"regions": []}

    def tool(*_args, timeout):
        value = Tools()
        value.timeout = timeout
        return value

    monkeypatch.setattr(pilot, "_tool", tool)
    protocol = {
        **pilot.LIMITS,
        "case": "s124",
        "seconds": 40,
        "context_tokens": 24576,
        "seed": {"request": {}},
    }
    ledger = CallLedger(tmp_path / "tools.sqlite3", binding="b", limit=3)
    with pytest.raises(pilot.InitializationBudgetExhaustedError):
        pilot.initialize(tmp_path, "source", protocol, {"started_at": 100}, ledger)
    assert seen == [("baseline", 40), ("describe", 28)]
    assert not ledger.rows()  # No reserved seed or uncharged retry.


def test_earlier_counterexample_is_not_presented_as_the_current_patch():
    rid, previous, current = "d" * 24, "a" * 64, "b" * 64
    context = {
        "source": "fixed SOURCE",
        "source_regions": {
            "regions": [{"region_id": rid, "code": "loop", "kind": "FOR_STMT"}]
        },
    }
    prior = {"patch_id": previous, "request": {"region_id": rid, "replacement": "old"}}
    latest = {"patch_id": current, "request": {"region_id": rid, "replacement": "new"}}
    history = [
        {
            "turn": 0,
            "action": {"action": "hypothesis"},
            "proposal": prior,
            "result": {"status": "counterexample", "counterexample": {"x": "80000000"}},
            "remaining": {},
        },
        {
            "turn": 1,
            "action": {"action": "revise", "patch_id": previous},
            "proposal": latest,
            "result": {
                "status": "no_counterexample",
                "revision": {"parent_patch_id": previous},
            },
            "remaining": {
                "allowed_actions": ["candidate", "finish"],
                "eligible_patch_ids": [current],
                "current_patch_id": current,
            },
        },
    ]
    messages = dialogue.build_messages("system", context, history)
    memory = json.loads(messages[2]["content"])
    feedback = json.loads(messages[-1]["content"])
    assert memory["preserved_counterexample"]["proposal"]["patch_id"] == "previous"
    assert feedback["current_saved_proposal"]["patch_id"] == "current"
    assert feedback["current_saved_proposal"]["request"]["replacement"] == "new"
    assert previous not in json.dumps(messages) and current not in json.dumps(messages)
    assert context["source"] == "fixed SOURCE"


def test_task_budget_carries_stopped_v2_and_v3_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "ROOT", tmp_path)
    for index, version in enumerate(("tsvc-minimal-repair-v2", pilot.VERSION)):
        folder = tmp_path / f"work/prior{index}/s124"
        folder.mkdir(parents=True)
        write_json(
            folder.parent / "repair-pilot.json",
            {"version": version, "tasks": [{"case": "s124", "directory": "s124"}]},
        )
        write_json(
            folder / "state.json",
            {"status": "finished", "seconds": 7, "counters": {"compilation_requests": 1}},
        )
        ledger = CallLedger(folder / "calls.sqlite3", binding="b", limit=3)
        ticket = ledger.reserve("turn0", {})
        ledger.finish(ticket, status="success", response={"usage": {"total_tokens": 17}})
        tools = CallLedger(folder / "tools.sqlite3", binding="b", limit=3)
        ticket = tools.reserve("probe", {})
        tools.finish(ticket, status="success", response={"status": "compile_error"})
    usage = pilot.carried_usage("s124")
    assert usage["calls"] == 2 and usage["tokens"] == 34 and usage["seconds"] == 14
    assert usage["compilation_requests"] == 2


def test_finished_initialization_budget_stop_is_not_reissued(tmp_path, monkeypatch):
    folder = tmp_path / "s272"
    folder.mkdir()
    source = "fixed SOURCE"
    protocol = {
        **pilot.LIMITS,
        "case": "s272",
        "phase": "transfer",
        "seed": None,
        "helpers": {},
        "implementation": "impl",
        "system": "system",
        "context_tokens": 24576,
        "source_sha256": pilot.digest(source),
        "tool_dispatch_limit": 12,
        "parameters": {"max_tokens": 6144},
    }
    write_json(folder / "protocol.json", protocol)
    write_json(folder / "state.json", {"status": "prepared"})
    (folder / "source.cpp").write_text(source, encoding="utf-8")
    for name in ("calls", "tools"):
        CallLedger(folder / (name + ".sqlite3"), binding=pilot.identity(protocol), limit=12)
    monkeypatch.setattr(pilot, "hashes", dict)
    monkeypatch.setattr(pilot, "implementation_hash", lambda: "impl")
    attempts = []

    def initialize(*_args):
        attempts.append(True)
        raise pilot.InitializationBudgetExhaustedError("Initialization time exhausted")

    monkeypatch.setattr(pilot, "initialize", initialize)
    state = pilot.run_case(folder)
    assert state["status"] == "finished" and state["model_calls"] == 0
    assert pilot.run_case(folder) == state and len(attempts) == 1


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
