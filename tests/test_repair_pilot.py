import json

import pytest

from Backend.atomic_json import write_json
from eval.tsvc151 import repair_pilot as pilot
from eval.tsvc151.model_call_ledger import CallLedger


def test_compile_errors_do_not_exhaust_experiment_quota_and_plan_is_required():
    p = {**pilot.LIMITS, "context_tokens": 24576}
    counts = {"compilation_requests": 3, "experiments": 0, "candidates": 0, "lookups": 0}
    assert pilot.available(
        p,
        turn=0,
        tokens=0,
        counters=counts,
        analyzed=False,
        current=None,
        eligible=[],
        seconds=100,
    )["allowed_actions"] == ["analyze", "finish"]
    current = {"patch_id": "p"}
    value = pilot.available(
        p,
        turn=3,
        tokens=0,
        counters=counts,
        analyzed=True,
        current=current,
        eligible=[],
        seconds=100,
    )
    assert "revise" in value["allowed_actions"]
    assert "hypothesis" not in value["allowed_actions"]
    assert value["experiments"] == 4


def test_cached_context_cannot_drop_charged_seed_native_quota(tmp_path):
    write_json(tmp_path / "context.json", {"debug_failed_seed": {}})
    ledger = CallLedger(tmp_path / "tools.sqlite3", binding="b", limit=11)
    with pytest.raises(RuntimeError, match="Seed evidence missing"):
        pilot.initialize(tmp_path, "source", {"seed": {"request": {}}}, {}, ledger)


def fixture_case(tmp_path, monkeypatch, actions):
    folder = tmp_path / "s272"
    folder.mkdir()
    source = "trusted immutable source"
    p = {
        "version": pilot.VERSION,
        "case": "s272",
        "phase": "transfer",
        "seed": None,
        "helpers": {},
        "implementation": "impl",
        "context_tokens": 24576,
        "source_sha256": pilot.digest(source),
        "tool_dispatch_limit": 10,
        "parameters": {"max_tokens": 6144},
        **pilot.LIMITS,
    }
    (folder / "source.cpp").write_text(source, encoding="utf-8")
    write_json(folder / "protocol.json", p)
    write_json(folder / "state.json", {"status": "prepared"})
    for name in ("calls", "tools"):
        CallLedger(folder / (name + ".sqlite3"), binding=pilot.identity(p), limit=10)
    write_json(
        tmp_path / "repair-pilot.json",
        {"tasks": [{"case": "s272", "directory": "s272", "phase": "transfer"}]},
    )
    monkeypatch.setattr(pilot, "hashes", dict)
    monkeypatch.setattr(pilot, "implementation_hash", lambda: "impl")
    monkeypatch.setattr(pilot, "initialize", lambda *_: {"source": source})
    sent = []

    def http(url, payload=None, *, timeout):
        assert timeout > 0
        if url.endswith("/apply-template"):
            return {"prompt": "x"}
        if url.endswith("/tokenize"):
            return {"tokens": [1] * 100}
        if url.endswith("/props"):
            return {
                "model_alias": pilot.old.MODEL,
                "model_path": pilot.old.MODEL_PATH,
                "default_generation_settings": {"n_ctx": 24576},
            }
        if url.endswith("/slots"):
            return [{"is_processing": False}]
        assert url.endswith("/v1/chat/completions")
        action = actions[len(sent)]
        sent.append(payload)
        return {
            "choices": [
                {"finish_reason": "stop", "message": {"content": json.dumps(action)}}
            ],
            "usage": {"total_tokens": 7},
        }

    monkeypatch.setattr(pilot.old, "http_json", http)
    return folder, p, sent


def test_incremental_flow_counts_compile_vs_experiment_and_same_candidate(
    tmp_path, monkeypatch
):
    first = "a" * 64
    second = "b" * 64
    actions = [
        {
            "action": "analyze",
            "region_id": "r",
            "reads": ["a"],
            "writes": ["a"],
            "index_updates": ["i++"],
            "dependencies": ["unknown"],
        },
        {
            "action": "hypothesis",
            "claim": "test",
            "region_id": "r",
            "replacement": "int temp=0;\na[0]=temp;",
        },
        {
            "action": "revise",
            "patch_id": first,
            "reason": "remove duplicate",
            "edits": [{"old": "int temp=0;\n", "new": ""}],
        },
        {"action": "candidate", "patch_id": second},
    ]
    folder, p, sent = fixture_case(tmp_path, monkeypatch, actions)
    current = {}

    class Tools:
        def get_patch(self, key):
            return current[key]

    monkeypatch.setattr(pilot, "_tool", lambda *_: Tools())

    def dispatch(_folder, _source, _protocol, action, _current, _turn, _timeout):
        if action["action"] == "analyze":
            return {"status": "analysis_recorded"}
        if action["action"] == "candidate":
            assert action["patch_id"] == second
            return {
                "status": "pending_manual_review",
                "full_candidate_dispatched": True,
                "public_passed": True,
                "closed_passed": True,
                "substantive_simd": True,
                "speed": {"status": "confirmed"},
                "binding": {"candidate_sha256": second},
            }
        key = first if action["action"] == "hypothesis" else second
        current[key] = {
            "patch_id": key,
            "request": {
                "claim": "test",
                "region_id": "r",
                "replacement": "int temp=0;\na[0]=temp;" if key == first else "a[0]=temp;",
            },
        }
        return {
            "patch_id": key,
            "status": "compile_failed" if key == first else "no_counterexample",
            "compiled": key == second,
            "compilation_attempted": True,
            "experiments_executed": int(key == second),
            "executed": key == second,
            "compiler_work_performed": True,
            "candidate_sha256": key,
            "diagnostics": ["duplicate temp"] if key == first else [],
        }

    monkeypatch.setattr(pilot, "dispatch", dispatch)
    state = pilot.run_case(folder)
    assert state["model_calls"] == 4
    assert state["counters"]["compilation_requests"] == 2
    assert state["counters"]["experiments"] == 1
    assert "duplicate temp" in json.dumps(sent[3])
    assert pilot.run_case(folder) == state and len(sent) == 4
    row = pilot.aggregate(tmp_path)["cases"][0]
    assert row["compiled_replacements"] == 1
    assert row["early_passed_replacements"] == 1
    assert row["full_correct_replacements"] == 1
    assert row["pending_review"] and not row["accepted_function"]


def test_uncertain_dispatch_is_not_reissued_and_report_keeps_calls(tmp_path, monkeypatch):
    action = {
        "action": "analyze",
        "region_id": "r",
        "reads": ["a"],
        "writes": ["a"],
        "index_updates": ["i++"],
        "dependencies": ["unknown"],
    }
    folder, _, sent = fixture_case(tmp_path, monkeypatch, [action])
    native = []

    def dispatch(*_args):
        native.append(True)
        raise RuntimeError("runner connection lost")

    monkeypatch.setattr(pilot, "dispatch", dispatch)
    with pytest.raises(RuntimeError):
        pilot.run_case(folder)
    with pytest.raises(ValueError, match="reserved or failed"):
        pilot.run_case(folder)
    assert len(sent) == len(native) == 1
    assert pilot.aggregate(tmp_path)["total_model_calls"] == 1


def test_seed_replay_does_not_become_a_new_model_compiled_replacement(
    tmp_path, monkeypatch
):
    folder, _, _ = fixture_case(tmp_path, monkeypatch, [])
    write_json(
        folder / "seed-result.json",
        {
            "result": {
                "compiled": True,
                "experiments_executed": 1,
                "compilation_attempted": True,
                "compiler_invocations": 8,
            }
        },
    )
    row = pilot.aggregate(tmp_path)["cases"][0]
    assert row["seed_compiled"] and row["seed_experiments_executed"] == 1
    assert row["compiled_replacements"] == 0
    assert row["compiler_invocations"] == 8


@pytest.mark.parametrize("registry_exists", [False, True])
def test_repair_history_keeps_charged_reservations_when_registry_lost(
    tmp_path, monkeypatch, registry_exists
):
    monkeypatch.setattr(pilot, "ROOT", tmp_path)
    monkeypatch.setattr(pilot, "base_history", lambda: {"counts": {"s124": 3}, "calls": []})
    folder = tmp_path / "work/previous"
    folder.mkdir(parents=True)
    p = {"case": "s124", "version": pilot.VERSION}
    write_json(folder / "protocol.json", p)
    ledger = CallLedger(folder / "calls.sqlite3", binding="b", limit=10)
    ledger.reserve("reserved", {})
    m = {
        "version": pilot.VERSION,
        "tasks": [{"case": "s124", "directory": ".", "protocol_sha256": pilot.identity(p)}],
    }
    m["sha256"] = pilot.identity(m)
    write_json(folder / "repair-pilot.json", m)
    if registry_exists:
        write_json(tmp_path / "work/repair-pilot-history.json", {"runs": []})
    assert pilot.historical_counts()["counts"]["s124"] == 4
    (folder / "calls.sqlite3").unlink()
    with pytest.raises(ValueError, match="missing"):
        pilot.historical_counts()


def test_native_dispatch_is_not_started_after_model_consumes_deadline(
    tmp_path, monkeypatch
):
    actions = [
        {
            "action": "analyze",
            "region_id": "r",
            "reads": ["a"],
            "writes": ["a"],
            "index_updates": ["i++"],
            "dependencies": ["unknown"],
        },
        {
            "action": "hypothesis",
            "region_id": "r",
            "claim": "test",
            "replacement": "a[0]=b[0];",
        },
    ]
    folder, p, sent = fixture_case(tmp_path, monkeypatch, actions)
    original_http = pilot.old.http_json
    original_time = pilot.time.time

    def http(url, payload=None, *, timeout):
        result = original_http(url, payload, timeout=timeout)
        if url.endswith("/v1/chat/completions") and len(sent) == 2:
            monkeypatch.setattr(
                pilot.time, "time", lambda: original_time() + p["seconds"] + 1
            )
        return result

    monkeypatch.setattr(pilot.old, "http_json", http)
    dispatched = []

    def dispatch(*args):
        dispatched.append(args[3]["action"])
        return {"status": "analysis_recorded"}

    monkeypatch.setattr(pilot, "dispatch", dispatch)
    pilot.run_case(folder)
    assert dispatched == ["analyze"]
    assert len(sent) == 2
    assert (
        pilot.read(folder / "results.json")[-1]["result"]["status"]
        == "insufficient_time_for_action"
    )


def test_revision_replays_parent_counterexample_without_editing_math_for_model(
    tmp_path, monkeypatch
):
    parent = {
        "patch_id": "p",
        "request": {
            "claim": "c",
            "region_id": "r",
            "replacement": "int temp=0;\na[0]=temp;",
            "inputs": [],
        },
    }
    recipe = {
        "n": 40,
        "offset": 0,
        "seed": 17,
        "profile": 0,
        "index_pattern": 0,
        "arrays": {"a": "80000000"},
    }
    seen = []

    class Tools:
        def get_result(self, patch_id):
            assert patch_id == "p"
            return {"status": "counterexample", "counterexample": {"input_recipe": recipe}}

        def hypothesis(self, patch):
            seen.append(patch)
            return {"patch_id": "q", "status": "no_counterexample"}

        def assess_input(self, patch_id, input_recipe):
            assert patch_id == "q" and input_recipe == recipe
            return {"passed_both": True}

    monkeypatch.setattr(pilot, "_tool", lambda *_: Tools())
    result = pilot.dispatch(
        tmp_path,
        "source",
        {},
        {
            "action": "revise",
            "patch_id": "p",
            "reason": "remove duplicate",
            "edits": [{"old": "int temp=0;\n", "new": ""}],
        },
        parent,
        1,
        60,
    )
    assert seen[0]["replacement"] == "a[0]=temp;"
    assert seen[0]["inputs"] == [recipe]
    assert result["revision"]["parent_input_check"]["passed_both"] is True
