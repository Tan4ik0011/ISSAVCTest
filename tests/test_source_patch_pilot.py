import json

import pytest

from Backend.atomic_json import write_json
from eval.tsvc151 import source_patch_pilot as pilot


def test_model_cannot_supply_its_own_original_or_regenerate_full_candidate():
    with pytest.raises(ValueError, match="original"):
        pilot.parse_action(
            json.dumps(
                {
                    "action": "hypothesis",
                    "claim": "same",
                    "region_id": "r",
                    "replacement": "x",
                    "original": "wrong",
                }
            )
        )
    with pytest.raises(ValueError, match="patch_id"):
        pilot.parse_action(json.dumps({"action": "candidate", "code": "new body"}))
    assert (
        pilot.parse_action('{"action":"candidate","patch_id":"saved-patch"}')["patch_id"]
        == "saved-patch"
    )


def test_candidate_dispatch_uses_saved_patch_without_model_code(tmp_path, monkeypatch):
    seen = []

    class Tools:
        def __init__(self, output, source, case_id, timeout):
            seen.append((output, source, case_id, timeout))

        def promote(self, patch_id, output, protocol, timeout):
            seen.append((patch_id, output, protocol, timeout))
            return {"status": "generated_compile_failure", "accepted": False}

    monkeypatch.setattr(pilot, "tool_class", lambda: Tools)
    result = pilot.dispatch(
        tmp_path,
        {"action": "candidate", "patch_id": "immutable"},
        {"case": "s124"},
        "SOURCE",
        42,
        9,
    )
    assert seen[-1][0] == "immutable"
    assert seen[-1][-1] == 9
    assert result["full_candidate_dispatched"] is True


def test_remaining_does_not_offer_tools_on_last_call_or_unchecked_candidate():
    protocol = {**pilot.LIMITS, "context_tokens": 24576}
    value = pilot.remaining(
        protocol, turn=4, tokens=100, experiments=0, candidates=0, eligible=[], seconds=100
    )
    assert value["allowed_actions"] == ["finish"]
    value = pilot.remaining(
        protocol,
        turn=4,
        tokens=100,
        experiments=0,
        candidates=0,
        eligible=["p"],
        seconds=100,
    )
    assert set(value["allowed_actions"]) == {"finish", "candidate"}
    assert value["eligible_patch_ids"] == ["p"]


def test_historical_source_pilot_calls_survive_new_prepare(tmp_path, monkeypatch):
    from eval.tsvc151.model_call_ledger import CallLedger

    monkeypatch.setattr(pilot, "ROOT", tmp_path)
    monkeypatch.setattr(
        pilot,
        "base_history",
        lambda: {"counts": {"s124": 7}, "calls": [{"key": "old", "case": "s124"}]},
    )
    folder = tmp_path / "previous"
    folder.mkdir()
    protocol = {"version": pilot.VERSION, "case": "s124"}
    write_json(folder / "protocol.json", protocol)
    ledger = CallLedger(folder / "calls.sqlite3", binding="b", limit=6)
    call_id = ledger.reserve("one", {})
    manifest = {
        "version": pilot.VERSION,
        "tasks": [
            {"case": "s124", "directory": ".", "protocol_sha256": pilot.identity(protocol)}
        ],
    }
    manifest["sha256"] = pilot.identity(manifest)
    write_json(folder / "source-pilot.json", manifest)
    write_json(
        tmp_path / "work/source-patch-history.json",
        {"runs": [{"path": str(folder), "manifest_sha256": pilot.identity(manifest)}]},
    )
    history = pilot.historical_counts()
    assert history["counts"]["s124"] == 8
    assert any(row["key"] == "call:" + call_id for row in history["calls"])
    (folder / "calls.sqlite3").unlink()
    with pytest.raises(ValueError, match="missing"):
        pilot.historical_counts()


def test_aggregate_does_not_count_rejected_patch_as_full_native_check(tmp_path):
    folder = tmp_path / "s124"
    folder.mkdir()
    write_json(
        tmp_path / "source-pilot.json", {"tasks": [{"case": "s124", "directory": "s124"}]}
    )
    write_json(folder / "state.json", {"status": "prepared"})
    write_json(
        folder / "results.json",
        [
            {
                "action": {"action": "candidate"},
                "result": {"status": "invalid_tool_request"},
                "dispatched": True,
            }
        ],
    )
    row = pilot.aggregate(tmp_path)["cases"][0]
    assert row["candidate_proposals"] == 1
    assert row["native_candidate_checks"] == 0
    assert row["correct"] is False


def test_uncertain_call_is_charged_in_report_without_terminal_state(tmp_path):
    from eval.tsvc151.model_call_ledger import CallLedger

    folder = tmp_path / "s124"
    folder.mkdir()
    write_json(
        tmp_path / "source-pilot.json", {"tasks": [{"case": "s124", "directory": "s124"}]}
    )
    write_json(folder / "state.json", {"status": "needs_attention"})
    ledger = CallLedger(folder / "calls.sqlite3", binding="b", limit=6)
    call_id = ledger.reserve("turn-000", {})
    ledger.finish(call_id, status="uncertain", error="connection lost")
    report = pilot.aggregate(tmp_path)
    assert report["total_model_calls"] == 1
    assert report["unknown_usage_calls"] == 1
    assert report["total_tokens"] == 0


def test_held_out_functions_have_budgets_without_resetting_old_cohort(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(pilot, "ROOT", tmp_path)
    monkeypatch.setattr(pilot, "base_history", lambda: {"counts": {"s271": 7}, "calls": []})
    history = pilot.historical_counts()
    assert history["counts"]["s271"] == 7
    assert history["counts"]["s124"] == 0
    assert history["counts"]["s128"] == 0


@pytest.mark.parametrize("registry_present", [False, True])
def test_discovered_source_run_preserves_cost_if_registry_lost(
    tmp_path, monkeypatch, registry_present
):
    from eval.tsvc151.model_call_ledger import CallLedger

    monkeypatch.setattr(pilot, "ROOT", tmp_path)
    monkeypatch.setattr(pilot, "base_history", lambda: {"counts": {"s124": 7}, "calls": []})
    folder = tmp_path / "work/previous"
    folder.mkdir(parents=True)
    protocol = {"version": pilot.VERSION, "case": "s124"}
    write_json(folder / "protocol.json", protocol)
    ledger = CallLedger(folder / "calls.sqlite3", binding="b", limit=6)
    ledger.reserve("one", {})
    manifest = {
        "version": pilot.VERSION,
        "tasks": [
            {"case": "s124", "directory": ".", "protocol_sha256": pilot.identity(protocol)}
        ],
    }
    manifest["sha256"] = pilot.identity(manifest)
    write_json(folder / "source-pilot.json", manifest)
    if registry_present:
        write_json(tmp_path / "work/source-patch-history.json", {"runs": []})
    assert pilot.historical_counts()["counts"]["s124"] == 8


def _mock_case(tmp_path, monkeypatch, actions):
    from eval.tsvc151.model_call_ledger import CallLedger

    folder = tmp_path / "s124"
    folder.mkdir()
    source = "trusted immutable source"
    protocol = {
        "version": pilot.VERSION,
        "case": "s124",
        "helpers": {},
        "implementation": "impl",
        "source_sha256": pilot.digest(source),
        "context_tokens": 24576,
        "system": "system",
        **pilot.LIMITS,
        "parameters": {"max_tokens": 6144},
    }
    (folder / "source.cpp").write_text(source, encoding="utf-8")
    write_json(folder / "protocol.json", protocol)
    write_json(folder / "state.json", {"status": "prepared"})
    for name in ("calls", "tools"):
        CallLedger(folder / (name + ".sqlite3"), binding=pilot.identity(protocol), limit=6)
    write_json(
        tmp_path / "source-pilot.json", {"tasks": [{"case": "s124", "directory": "s124"}]}
    )
    monkeypatch.setattr(pilot, "hashes", dict)
    monkeypatch.setattr(pilot, "implementation_hash", lambda: "impl")
    monkeypatch.setattr(pilot, "_context", lambda *_args: {"source": source})
    sent = []

    def http(url, payload=None, *, timeout):
        assert timeout > 0
        if url.endswith("/apply-template"):
            return {"prompt": "rendered"}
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
                {
                    "finish_reason": "stop",
                    "message": {
                        "content": json.dumps(action),
                        "reasoning_content": "not transported",
                    },
                }
            ],
            "usage": {"total_tokens": 7},
        }

    monkeypatch.setattr(pilot.old, "http_json", http)
    return folder, sent


def test_real_controller_flow_promotes_exact_id_and_finished_run_is_not_reissued(
    tmp_path, monkeypatch
):
    patch = "a" * 64
    hypothesis = {
        "action": "hypothesis",
        "claim": "chosen change",
        "region_id": "b" * 24,
        "replacement": "for(int i=0;i<n;++i)a[i]=b[i];",
    }
    folder, sent = _mock_case(
        tmp_path,
        monkeypatch,
        [
            hypothesis,
            {"action": "candidate", "patch_id": patch},
            {"action": "finish", "reason": "done"},
        ],
    )
    dispatched = []

    def dispatch(_folder, action, _protocol, _source, _turn, _timeout):
        dispatched.append(action)
        if action["action"] == "hypothesis":
            return {"status": "no_counterexample", "executed": True, "patch_id": patch}
        assert action == {"action": "candidate", "patch_id": patch}
        return {
            "status": "no_stable_speedup",
            "full_candidate_dispatched": True,
            "public_passed": True,
            "closed_passed": True,
            "accepted": False,
            "exact_probe_candidate_reused": True,
        }

    monkeypatch.setattr(pilot, "dispatch", dispatch)
    state = pilot.run_case(folder)
    assert state["model_calls"] == 3
    assert len(dispatched) == 2
    assert "not transported" not in json.dumps(sent[-1])
    assert pilot.run_case(folder) == state
    assert len(sent) == 3
    report = pilot.aggregate(tmp_path)
    assert report["total_model_calls"] == 3
    assert report["total_tokens"] == 21
    assert report["cases"][0]["native_candidate_checks"] == 1
    assert report["cases"][0]["correct"] is True
    assert report["cases"][0]["accepted"] is False


def test_uncertain_tool_dispatch_does_not_regenerate_model_or_repeat_experiment(
    tmp_path, monkeypatch
):
    from eval.tsvc151.model_call_ledger import CallLedger

    action = {
        "action": "hypothesis",
        "claim": "chosen change",
        "region_id": "b" * 24,
        "replacement": "a[0]=b[0];",
    }
    folder, sent = _mock_case(tmp_path, monkeypatch, [action])
    dispatched = []

    def dispatch(*_args):
        dispatched.append(True)
        raise RuntimeError("runner connection lost")

    monkeypatch.setattr(pilot, "dispatch", dispatch)
    with pytest.raises(RuntimeError, match="runner connection lost"):
        pilot.run_case(folder)
    assert pilot.read(folder / "state.json")["seconds"] > 0
    with pytest.raises(ValueError, match="reserved or failed"):
        pilot.run_case(folder)
    assert len(sent) == len(dispatched) == 1
    protocol = pilot.read(folder / "protocol.json")
    tools = CallLedger(folder / "tools.sqlite3", binding=pilot.identity(protocol), limit=6)
    assert tools.rows()[0]["status"] == "uncertain"
    assert pilot.aggregate(tmp_path)["total_model_calls"] == 1
