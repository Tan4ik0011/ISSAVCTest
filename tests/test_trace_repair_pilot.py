import json
import time

import pytest

from Backend.atomic_json import write_json
from eval.tsvc151 import trace_repair_pilot as pilot
from eval.tsvc151.model_call_ledger import CallLedger


def test_budget_keeps_all_previous_costs_and_charges_diagnostic():
    prior = {
        "calls": 12,
        "tokens": 109765,
        "seconds": 2081,
        "compilation_requests": 7,
        "experiments": 2,
        "candidates": 0,
        "lookups": 0,
    }
    left = pilot.remaining_budget(prior)
    assert left["calls"] == 4 and left["tokens"] == 34235
    assert left["compilation_requests"] == 5 and left["experiments"] == 4
    assert (
        pilot.resources(
            left,
            calls=1,
            tokens=3000,
            counters={
                "compilation_requests": 1,
                "experiments": 1,
                "candidates": 0,
                "lookups": 0,
            },
            seconds=100,
        )["experiments"]
        == 3
    )


def test_updated_code_is_current_and_old_trace_is_historical():
    context = {
        "fixed_source": "SOURCE",
        "initial_patch_id": "old",
        "runtime_trace": {"candidate_values": [{"name": "v", "lane0": "bits"}]},
    }
    current = {"patch_id": "new", "request": {"replacement": "NEW CODE"}}
    messages = pilot.messages(context, current, [], {"model_calls": 2})
    packet = json.loads(messages[-1]["content"])
    assert packet["runtime_trace_applies_to_current"] is False
    assert packet["current_saved_proposal"]["replacement"] == "NEW CODE"
    assert packet["fixed_source"] == "SOURCE"
    assert "swap" not in pilot.SYSTEM.lower()


def test_failure_diagnostic_stops_before_model_dispatch():
    assert not pilot.trace_usable({"status": "traced", "fidelity_passed": False})
    assert not pilot.trace_usable({"status": "trace_failed", "fidelity_passed": True})
    assert pilot.trace_usable({"status": "traced", "fidelity_passed": True})


def controller(tmp_path, monkeypatch, *, fidelity=True, full_error=False):
    source = "PINNED SOURCE"
    p = {
        **pilot.CAPS,
        "calls": 4,
        "helpers": {},
        "implementation": "core",
        "source_sha256": pilot.previous.digest(source),
        "parameters": {},
        "case": "s124",
    }
    write_json(tmp_path / "protocol.json", p)
    write_json(tmp_path / "state.json", {"status": "prepared"})
    (tmp_path / "source.cpp").write_text(source, encoding="utf-8")
    for name, limit in (("calls", 4), ("tools", 10)):
        CallLedger(tmp_path / (name + ".sqlite3"), binding=pilot.identity(p), limit=limit)
    monkeypatch.setattr(pilot, "hashes", dict)
    monkeypatch.setattr(pilot, "implementation_hash", lambda: "core")
    parent = {"patch_id": "parent", "request": {"replacement": "old code"}}
    child = {
        "patch_id": "child",
        "candidate_sha256": "raw_model_hash",
        "request": {"replacement": "model code"},
    }
    monkeypatch.setattr(
        pilot,
        "initialize",
        lambda *_: (
            {"fixed_source": source, "initial_patch_id": "parent", "runtime_trace": {}},
            parent,
            {"status": "traced", "fidelity_passed": fidelity, "experiments_executed": 1},
        ),
    )
    work = {"model": 0, "full": 0, "early": 0}

    def generate(messages, _p, ledger, stage, _tokens, _deadline):
        payload = {"messages": messages}
        saved = ledger.success(stage, payload)
        if saved:
            return saved
        ticket = ledger.reserve(stage, payload)
        work["model"] += 1
        reply = {
            "usage": {"total_tokens": 7},
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "content": json.dumps(
                            {
                                "action": "revise",
                                "patch_id": "current",
                                "reason": "r",
                                "edits": [{"old": "old", "new": "model"}],
                            }
                        )
                    },
                }
            ],
        }
        ledger.finish(ticket, status="success", response=reply)
        return reply

    monkeypatch.setattr(pilot, "request", generate)

    def dispatch(_folder, actual_source, _p, action, current, _turn, _timeout):
        assert (
            actual_source == source
            and action["patch_id"] == current["patch_id"] == "parent"
        )
        work["early"] += 1
        return {
            "patch_id": "child",
            "status": "no_counterexample",
            "executed": True,
            "compiler_work_performed": True,
            "experiments_executed": 1,
        }

    monkeypatch.setattr(pilot.previous, "dispatch", dispatch)

    class Tools:
        def get_patch(self, patch_id):
            assert patch_id == "child"
            return child

        def promote(self, patch_id, _folder, _p, timeout):
            assert patch_id == "child" and child["request"]["replacement"] == "model code"
            assert timeout > 0
            work["full"] += 1
            if full_error:
                raise RuntimeError("unknown native outcome")
            return {
                "public_passed": True,
                "closed_passed": True,
                "substantive_simd": True,
                "speed": {"status": "confirmed"},
            }

    monkeypatch.setattr(pilot, "RepairPatchTools", lambda *_: Tools())
    return work


def test_one_model_change_is_fully_checked_by_same_saved_id(tmp_path, monkeypatch):
    work = controller(tmp_path, monkeypatch)
    state = pilot.run(tmp_path)
    assert work == {"model": 1, "early": 1, "full": 1}
    assert state["counters"]["experiments"] == 2  # Diagnostic plus real early run.
    assert state["counters"]["candidates"] == 1
    assert pilot.run(tmp_path) == state
    assert work == {"model": 1, "early": 1, "full": 1}


def test_bad_trace_is_not_given_to_model(tmp_path, monkeypatch):
    work = controller(tmp_path, monkeypatch, fidelity=False)
    state = pilot.run(tmp_path)
    assert state["stop_reason"] == "runtime_trace_or_fidelity_failed"
    assert not any(work.values())


def test_uncertain_full_check_is_not_reissued_after_restart(tmp_path, monkeypatch):
    work = controller(tmp_path, monkeypatch, full_error=True)
    with pytest.raises(RuntimeError, match="unknown native"):
        pilot.run(tmp_path)
    # Replay remains possible after the absolute time limit, but cannot resend work.
    state = pilot.read(tmp_path / "state.json")
    state["started_at"] = time.time() - 4000
    write_json(tmp_path / "state.json", state)
    with pytest.raises(ValueError, match="reserved or failed"):
        pilot.run(tmp_path)
    assert work == {"model": 1, "early": 1, "full": 1}


def test_input_only_patch_does_not_benchmark_same_code_twice(tmp_path, monkeypatch):
    work = controller(tmp_path, monkeypatch)
    child = {"candidate_sha256": "same_raw_bytes", "request": {"replacement": "model code"}}
    generated = []

    def generate(messages, _p, ledger, stage, _tokens, _deadline):
        ticket = ledger.reserve(stage, {"messages": messages})
        action = (
            {
                "action": "revise",
                "patch_id": "current",
                "reason": "r",
                "edits": [{"old": "old", "new": "new"}],
            }
            if len(generated) < 2
            else {"action": "finish", "reason": "done"}
        )
        generated.append(action)
        reply = {
            "usage": {"total_tokens": 7},
            "choices": [
                {"finish_reason": "stop", "message": {"content": json.dumps(action)}}
            ],
        }
        ledger.finish(ticket, status="success", response=reply)
        return reply

    def dispatch(*_args):
        work["early"] += 1
        return {
            "patch_id": "input_variant" + str(work["early"]),
            "executed": True,
            "status": "no_counterexample",
            "compiler_work_performed": True,
            "experiments_executed": 1,
        }

    class Tools:
        def get_patch(self, patch_id):
            return {**child, "patch_id": patch_id}

        def promote(self, *_args, **_kwargs):
            work["full"] += 1
            return {
                "public_passed": True,
                "closed_passed": True,
                "substantive_simd": False,
                "speed": {"status": "not_confirmed"},
            }

    monkeypatch.setattr(pilot, "request", generate)
    monkeypatch.setattr(pilot.previous, "dispatch", dispatch)
    monkeypatch.setattr(pilot, "RepairPatchTools", lambda *_: Tools())
    state = pilot.run(tmp_path)
    assert len(generated) == 3 and work["early"] == 2
    assert work["full"] == state["counters"]["candidates"] == 1


def test_second_preparation_cannot_reuse_an_unspent_reservation(tmp_path, monkeypatch):
    folder = tmp_path / "first"
    folder.mkdir()
    protocol = {"version": pilot.VERSION}
    write_json(folder / "protocol.json", protocol)
    write_json(folder / "state.json", {"status": "prepared"})
    registry = tmp_path / "history.json"
    write_json(
        registry,
        {"runs": [{"path": str(folder), "protocol_sha256": pilot.identity(protocol)}]},
    )
    monkeypatch.setattr(pilot, "ROOT", tmp_path)
    monkeypatch.setattr(pilot, "REGISTRY", registry)
    monkeypatch.setattr(
        pilot.previous, "carried_usage", lambda _: dict.fromkeys(pilot.CAPS, 0)
    )
    monkeypatch.setattr(
        pilot.previous, "historical_counts", lambda: {"counts": {"s124": 0}, "calls": []}
    )
    with pytest.raises(ValueError, match="audit earlier"):
        pilot.historical_usage()
