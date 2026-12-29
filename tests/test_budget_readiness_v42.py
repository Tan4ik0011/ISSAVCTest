"""Pre-run allocations use registered lifetime history, including pending controls."""

import importlib
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from Backend import tsvc_dashboard as dashboard
from Backend.session_budget import case_budget, request_budget
from eval.contract_family_study import build_plan, evaluate_record
from tests.test_contract_family_study_v42 import HASH, outcome, plan_for


def registered_study(tmp_path, monkeypatch):
    monkeypatch.setenv("TSVC_STUDY_DIR", str(tmp_path))
    tolerance = tmp_path / "tolerance"
    tolerance.mkdir()
    primary = {
        "case": "s1113",
        "session_id": "strict",
        "carried_requests": 2,
        "search_request_limit": 100,
        "lifetime_request_limit": 100,
        "ablation_reserved_requests": 0,
    }
    pending = {**primary, "session_id": None, "carried_requests": 0}
    documents = {
        "strict": {
            "id": "strict",
            "status": "ready",
            "max_attempts": 100,
            "verification_profile": "tsvc151_v1",
            "attempts": [{}] * 28,
        }
    }
    for directory, rows in ((tmp_path, [primary]), (tolerance, [pending])):
        (directory / "run-state.json").write_text(json.dumps({"runs": rows}))
        (directory / "ablation-state.json").write_text(json.dumps({"runs": []}))
    (tolerance / "ablation-state.json").write_text(
        json.dumps({"runs": [{"case": "s1113", "session_id": None, "max_attempts": 18}]})
    )
    (tmp_path / "experiment-registry.json").write_text(
        json.dumps({"directories": ["tolerance"]})
    )
    case = {
        "id": "s1113",
        "source_sha256": "b" * 64,
        "groups": [],
        "compiler_stratum": "missed_both",
        "original_status": {},
        "original_loop_lines": [],
        "minimum_n": 40,
    }
    monkeypatch.setattr(dashboard, "catalog", lambda: {"cases": [case]})
    store = SimpleNamespace(get=lambda sid: documents[sid])
    return case, documents, store


def test_dashboard_exports_actual_reservations_for_unstarted_tolerance(
    tmp_path, monkeypatch
):
    case, documents, store = registered_study(tmp_path, monkeypatch)
    snapshot = dashboard.study_snapshot(SimpleNamespace(store=store), "tolerance")
    row = snapshot["cases"][0]
    assert row["lifetime_requests"] == 30
    assert row["reserved_for_controls"] == row["ablation_reserved_requests"] == 18
    assert row["budget_history_status"] == "available"
    assert row["remaining_requests"] == 52
    assert request_budget(documents["strict"], store)["reserved_for_controls"] == 18
    plan = build_plan(
        {"cases": [case]},
        {case["id"]: row["lifetime_requests"]},
        HASH,
        reserved_requests={case["id"]: row["reserved_for_controls"]},
        action_counts={case["id"]: {"strict": 6, "tolerance": 6}},
    )
    allocation = plan["allocations"][0]
    assert allocation["per_arm_requests"] == 26
    assert 30 + 18 + sum(unit["request_budget"] for unit in plan["units"]) == 100


def test_unregistered_tsvc_session_cannot_escape_lifetime_history(tmp_path, monkeypatch):
    _, _, store = registered_study(tmp_path, monkeypatch)
    document = {
        "id": "unregistered",
        "max_attempts": 100,
        "verification_profile": "tsvc151_v1",
        "attempts": [],
    }
    budget = request_budget(document, store)
    assert budget["remaining"] == 0
    assert budget["reason"] == "budget_history_unavailable"
    document["verification_profile"] = "standard"
    assert request_budget(document, store)["remaining"] == 100


def test_deleted_study_history_cannot_reset_registered_budget(tmp_path, monkeypatch):
    _, documents, store = registered_study(tmp_path, monkeypatch)
    (tmp_path / "run-state.json").unlink()
    budget = request_budget(documents["strict"], store)
    assert budget["remaining"] == 0
    assert budget["reason"] == "budget_history_unavailable"


def test_carried_requests_count_before_primary_session_creation(tmp_path, monkeypatch):
    _, documents, store = registered_study(tmp_path, monkeypatch)
    path = tmp_path / "tolerance" / "run-state.json"
    state = json.loads(path.read_text())
    state["runs"][0]["carried_requests"] = 3
    path.write_text(json.dumps(state))
    assert case_budget("s1113", store)["lifetime_spent"] == 33
    assert request_budget(documents["strict"], store)["other_primary_spent"] == 3


@pytest.mark.parametrize(
    "reason",
    [
        "awaiting_structural_review",
        "awaiting_qualification",
        "needs_confirmation",
        "paused",
        "stopped",
        None,
    ],
)
def test_finished_pending_control_retains_its_unused_reservation(
    tmp_path, monkeypatch, reason
):
    _, documents, store = registered_study(tmp_path, monkeypatch)
    documents["control"] = {"id": "control", "attempts": [{}, {}]}
    controls = [
        {
            "case": "s1113",
            "session_id": "control",
            "max_attempts": 3,
            "finished": True,
            "terminal_reason": reason,
            "qualification": {"passed": True, "code_review": "pending"},
        }
    ]
    path = tmp_path / "tolerance" / "ablation-state.json"
    path.write_text(json.dumps({"runs": controls}))
    budget = request_budget(documents["strict"], store)
    assert budget["lifetime_spent"] == 32
    assert budget["reserved_for_controls"] == 1
    assert budget["remaining"] == 67
    controls[0]["comparison_eligible"] = False
    path.write_text(json.dumps({"runs": controls}))
    assert request_budget(documents["strict"], store)["reserved_for_controls"] == 0


def test_explicitly_closed_control_releases_reservation(tmp_path, monkeypatch):
    _, documents, store = registered_study(tmp_path, monkeypatch)
    documents["control"] = {"id": "control", "attempts": [{}, {}]}
    controls = [
        {
            "case": "s1113",
            "session_id": "control",
            "max_attempts": 3,
            "finished": True,
            "terminal_reason": "heldout_qualification_failed",
        }
    ]
    path = tmp_path / "tolerance" / "ablation-state.json"
    path.write_text(json.dumps({"runs": controls}))
    assert request_budget(documents["strict"], store)["reserved_for_controls"] == 0


@pytest.mark.parametrize(
    "pending", ["active_job", "needs_confirmation", "unconfirmed_gain"]
)
def test_accepted_control_with_pending_native_job_preserves_reservation(
    tmp_path, monkeypatch, pending
):
    _, documents, store = registered_study(tmp_path, monkeypatch)
    documents["control"] = {"id": "control", "attempts": [{}, {}], "status": "completed"}
    if pending == "active_job":
        documents["control"]["active_job"] = "confirmation-job"
    elif pending == "needs_confirmation":
        documents["control"]["attempts"][-1]["status"] = "needs_confirmation"
    else:
        documents["control"]["attempts"][-1]["feedback"] = {"decision": {"eligible": True}}
    controls = [
        {
            "case": "s1113",
            "session_id": "control",
            "max_attempts": 3,
            "finished": True,
            "terminal_reason": "accepted_after_structural_review",
            "qualification": {"passed": True, "code_review": "accepted"},
        }
    ]
    path = tmp_path / "tolerance" / "ablation-state.json"
    path.write_text(json.dumps({"runs": controls}))
    assert request_budget(documents["strict"], store)["reserved_for_controls"] == 1
    documents["control"]["active_job"] = None
    documents["control"]["attempts"][-1] = {
        "status": "checked",
        "confirmation": {"success": True},
    }
    assert request_budget(documents["strict"], store)["reserved_for_controls"] == 0


def test_closed_simd_control_releases_unused_cap_without_claiming_speed(
    tmp_path, monkeypatch
):
    _, documents, store = registered_study(tmp_path, monkeypatch)
    documents["control"] = {
        "id": "control",
        "status": "completed",
        "attempts": [
            {"status": "needs_confirmation", "feedback": {"decision": {"eligible": True}}}
        ],
    }
    controls = [
        {
            "case": "s1113",
            "session_id": "control",
            "max_attempts": 3,
            "objective": "simd_transformation",
            "finished": True,
            "terminal_reason": "accepted_after_structural_review",
            "qualification": {"passed": True, "code_review": "accepted"},
        }
    ]
    path = tmp_path / "tolerance" / "ablation-state.json"
    path.write_text(json.dumps({"runs": controls}))
    budget = request_budget(documents["strict"], store)
    assert budget["reserved_for_controls"] == 0
    assert budget["lifetime_spent"] == 31
    assert "confirmation" not in documents["control"]["attempts"][-1]
    assert "best" not in documents["control"]
    # A required acceleration endpoint or live job remains unresolved.
    controls[0]["objective"] = "confirmed_acceleration"
    path.write_text(json.dumps({"runs": controls}))
    assert request_budget(documents["strict"], store)["reserved_for_controls"] == 2
    controls[0]["objective"] = "simd_transformation"
    path.write_text(json.dumps({"runs": controls}))
    documents["control"]["active_job"] = "verification-job"
    assert request_budget(documents["strict"], store)["reserved_for_controls"] == 2


def test_dashboard_unknown_history_never_exports_zero_cost(tmp_path, monkeypatch):
    _, documents, store = registered_study(tmp_path, monkeypatch)
    del documents["strict"]
    row = dashboard.study_snapshot(SimpleNamespace(store=store), "tolerance")["cases"][0]
    assert row["budget_history_status"] == "unavailable"
    assert row["lifetime_requests"] is None
    assert row["reserved_for_controls"] is None
    assert row["remaining_requests"] == 0


def test_freeze_rejects_saved_zeros_and_unknown_live_history():
    freeze = importlib.import_module("work.tsvc151-20261011.upgrade-v42.freeze_upgrade")
    row = {
        "id": "s1113",
        "lifetime_requests": 30,
        "lifetime_request_limit": 100,
        "ablation_reserved_requests": 0,
        "reserved_for_controls": 18,
        "budget_history_status": "available",
        "budget_history_source": "registered_session_store",
    }
    assert freeze.budget_snapshot({"cases": [row]}) == ({"s1113": 30}, {"s1113": 18})
    legacy = deepcopy(row)
    del legacy["reserved_for_controls"]
    with pytest.raises(ValueError, match="budget history"):
        freeze.budget_snapshot({"cases": [legacy]})
    for key, value in (
        ("lifetime_requests", None),
        ("reserved_for_controls", True),
        ("budget_history_status", "unavailable"),
        ("reserved_for_controls", 71),
    ):
        with pytest.raises(ValueError, match="budget history"):
            freeze.budget_snapshot({"cases": [{**row, key: value}]})


@pytest.mark.parametrize("malformed", ["malformed", [], 1, True])
def test_malformed_measurement_protocol_is_invalid_evidence(malformed):
    unit = plan_for({"one": 7})["units"][0]
    record = outcome(unit)
    record["confirmation"]["measurement_protocol"] = malformed
    assert evaluate_record(unit, record, HASH) == (False, "frozen_measurement_mismatch")
