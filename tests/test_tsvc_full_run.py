"""Full TSVC2 traversal keeps the pilot verifier and shared request budget."""

import copy

import pytest

from Backend.tsvc_context import catalog
from eval.tsvc151 import full_run
from eval.tsvc151.pilot import Pilot, read_json


@pytest.fixture
def snapshots():
    canonical = catalog()["cases"]
    inventory = {"cases": [{
        "case_id": row["id"], "source": row["source"],
        "source_sha256": row["source_sha256"],
        "harness_status": "supported", "tier": "direct",
        "goals": [{"id": "independent_pack", "instruction": "Pack independent work.",
                   "requires_proof": ["Exact bounds"], "arithmetic_mode": "strict"}],
    } for row in canonical]}
    identity = {"flags": ["-ffp-contract=off"]}
    baseline = {"identity": identity, "identity_sha256": full_run.json_sha(identity),
                "cases": [{
                    "case_id": row["id"], "source": row["source"],
                    "source_sha256": row["source_sha256"], "status": "complete",
                    "current_adapted_stratum": "missed_both",
                } for row in canonical]}
    budgets = {"cases": [{
        "id": row["id"], "budget_history_status": "available", "remaining_requests": 4,
        "lifetime_requests": 96, "reserved_for_controls": 0, "lifetime_request_limit": 100,
    } for row in canonical]}
    return inventory, baseline, budgets


def test_freeze_preserves_full_catalog_and_allocates_only_available_requests(
    snapshots, tmp_path,
):
    inventory, baseline, budgets = snapshots
    budgets["cases"][0]["remaining_requests"] = 1
    budgets["cases"][1]["remaining_requests"] = 0
    budgets["cases"][2]["budget_history_status"] = "unavailable"
    hints = {"s254": "Check the original first element before packing."}

    full_run.freeze(tmp_path, inventory, baseline, budgets, hints)

    protocol = read_json(tmp_path / "protocol.json")
    state = read_json(tmp_path / "state.json")
    assert protocol["maximum_requests"] == 148 * 3 + 1
    assert len(protocol["cases"]) == len(state["runs"]) == 151
    assert state["runs"][0]["case"] == "s254"
    assert hints["s254"] in state["runs"][0]["goals"][0]["instruction"]
    rows = {row["case"]: row for row in state["runs"]}
    assert rows[budgets["cases"][0]["id"]]["search_request_limit"] == 1
    assert rows[budgets["cases"][1]["id"]]["terminal_reason"] == (
        "shared_request_budget_exhausted"
    )
    assert rows[budgets["cases"][2]["id"]]["terminal_reason"] == (
        "budget_history_unavailable"
    )
    assert read_json(tmp_path / "baseline/report.json") == baseline
    assert not state["model_request_ledger"]


def test_freeze_rejects_mismatched_catalog_source(snapshots, tmp_path):
    inventory, baseline, budgets = snapshots
    baseline["cases"][0]["source_sha256"] = "wrong"
    with pytest.raises(ValueError, match="identity"):
        full_run.freeze(tmp_path, inventory, baseline, budgets)


def test_prepare_registers_without_creating_sessions(snapshots, tmp_path, monkeypatch):
    from Backend.atomic_json import write_json

    study = tmp_path / "study"
    registry = study / "experiment-registry.json"
    write_json(registry, {"directories": ["previous"], "lifetime_limit": 100})
    monkeypatch.setattr(full_run, "STUDY", study)
    output = tmp_path / "output"
    full_run.freeze(output, *snapshots)

    class NoHTTP:
        def request(self, _route, _payload=None):
            pytest.fail("Preparing the registry must not create any sessions")

    run = full_run.FullRun(output, api=NoHTTP())
    run.prepare()
    run.prepare()
    assert read_json(registry)["directories"] == ["previous", full_run.BRANCH]
    branch = read_json(study / full_run.BRANCH / "run-state.json")
    assert len(branch["runs"]) == 151
    assert all(row["session_id"] is None for row in branch["runs"])


def test_visit_registers_one_session_before_inherited_verification(
    snapshots, tmp_path, monkeypatch,
):
    full_run.freeze(tmp_path, *snapshots)
    run = full_run.FullRun(tmp_path)
    row = run.state["runs"][0]
    operations = []

    def post(_row, endpoint, payload):
        operations.append((endpoint, payload))
        return {"id": "session", "attempts": []}

    def finish(_self, current):
        assert current["session_id"] == "session"
        current["finished"] = True

    monkeypatch.setattr(run, "post", post)
    monkeypatch.setattr(run, "save", lambda: operations.append("save"))
    monkeypatch.setattr(Pilot, "visit", finish)
    run.visit(row)

    assert operations[0][0] == "/api/sessions"
    assert operations[0][1]["generation_strategy"] == "source_refactor"
    assert operations[0][1]["numerical_mode"] == "strict"
    assert operations[0][1]["max_attempts"] == 3
    assert operations[1] == "save"
    assert sum(bool(item.get("session_id")) for item in run.state["runs"]) == 1


def test_guard_rejects_mutated_goal_and_new_reservation_past_shared_budget(
    snapshots, tmp_path,
):
    full_run.freeze(tmp_path, *snapshots)

    class LocalAPI:
        def request(self, route):
            if route == "/api/health":
                return {"llm_available": True}
            return {"model_alias": "qwen2.5-coder-7b", "total_slots": 1,
                    "default_generation_settings": {"n_ctx": 16384}}

    run = full_run.FullRun(tmp_path, api=LocalAPI(), model=LocalAPI())
    run.guard()
    original = copy.deepcopy(run.state)
    row = run.state["runs"][0]
    row["goals"][0]["instruction"] = "other goal"
    with pytest.raises(ValueError, match="goal"):
        run.guard()
    run.state = original
    row = run.state["runs"][0]
    run.state["model_request_ledger"].append(
        {"case": row["case"], "key": run.key(row, "generate-4"), "target_attempt": 4},
    )
    with pytest.raises(ValueError, match="allocation"):
        run.guard()


def test_manual_candidate_post_is_blocked(snapshots, tmp_path):
    full_run.freeze(tmp_path, *snapshots)
    run = full_run.FullRun(tmp_path)
    row = {**run.state["runs"][0], "session_id": "session"}
    with pytest.raises(ValueError, match="LLM"):
        run.post(row, "/api/sessions/session/review", {
            "action": "edit", "attempt": 1, "revision": 1,
            "request_key": "manual-edit", "code": "manually supplied body",
        })


def test_request_key_survives_a_sha_linked_protocol_amendment(snapshots, tmp_path):
    full_run.freeze(tmp_path, *snapshots)
    run = full_run.FullRun(tmp_path)
    row = run.state["runs"][0]
    key = run.key(row, "generate-1")
    run.protocol.update(revision=2, sha256="next-protocol-sha")
    assert run.key(row, "generate-1") == key
    assert run.key(row, "generate-2") != key
