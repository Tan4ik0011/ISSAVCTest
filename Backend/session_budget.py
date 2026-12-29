"""One model-request budget for registered TSVC search and control sessions."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .session_store import SessionConflict, SessionNotFound

HISTORY_ERRORS = (OSError, ValueError, KeyError, TypeError, SessionNotFound)
CLOSED_CONTROL_FAILURES = {
    "arm_budget_exhausted",
    "request_budget_exhausted",
    "shared_request_budget_exhausted",
    "heldout_qualification_failed",
    "source_or_system_failure",
    "infrastructure_failure",
    "qualification_infrastructure_failure",
    "protocol_superseded",
}


def _directory(directory=None):
    return Path(directory or os.getenv("TSVC_STUDY_DIR", "work/tsvc151-20261011"))


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _runs(path):
    rows = _read(path)["runs"]
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("Invalid registered session rows")
    return rows


def _study_rows(directory):
    primary = _runs(directory / "run-state.json")
    arms_path = directory / "ablation-state.json"
    arms = _runs(arms_path) if arms_path.exists() else []
    registry_path = directory / "experiment-registry.json"
    relatives = _read(registry_path)["directories"] if registry_path.exists() else []
    if not isinstance(relatives, list) or len(relatives) != len(set(relatives)):
        raise ValueError("Invalid registered experiment directories")
    for relative in relatives:
        target = (directory / relative).resolve()
        if target.parent != directory.resolve():
            raise ValueError("Invalid registered experiment directory")
        primary += _runs(target / "run-state.json")
        arms_path = target / "ablation-state.json"
        arms += _runs(arms_path) if arms_path.exists() else []
    # Saved control identities prevent loss of a file from erasing spent requests.
    known_arms = {row.get("session_id") for row in arms if row.get("session_id")}
    for row in primary:
        for saved in row.get("ablation_sessions", []):
            if saved.get("session_id") and saved["session_id"] not in known_arms:
                arms.append({"max_attempts": 4, **saved, "case": row["case"]})
                known_arms.add(saved["session_id"])
    return primary, arms, bool(relatives)


def _count(value):
    if type(value) is not int or value < 0:
        raise ValueError("Invalid carried request count")
    return value


def _attempt_count(document):
    attempts = document["attempts"]
    if not isinstance(attempts, list):
        raise ValueError("Invalid session history")
    return len(attempts)


def _control_closed(control, documents):
    """A traversal's finished marker does not close review or native confirmation."""
    if control.get("comparison_eligible") is False:
        return True
    if not control.get("finished"):
        return False
    reason = control.get("terminal_reason")
    if reason in CLOSED_CONTROL_FAILURES:
        return True
    if reason not in {
        "accepted_after_structural_review",
        "optimized_original_storage_confirmed",
    }:
        return False
    qualification = control.get("qualification") or {}
    if not isinstance(qualification, dict):
        raise ValueError("Invalid control qualification")
    if (
        qualification.get("passed") is not True
        or qualification.get("code_review") != "accepted"
    ):
        return False
    document = documents.get(control.get("session_id"), {})
    latest = (document.get("attempts") or [{}])[-1]
    if not isinstance(latest, dict):
        raise ValueError("Invalid control attempt")
    if document.get("active_job") or control.get("revalidate_latest_candidate"):
        return False
    objective = control.get("objective") or document.get("success_objective")
    if (
        reason == "accepted_after_structural_review"
        and objective in {"simd_transformation", "vectorized_transformation"}
        and document.get("status") == "completed"
    ):
        # This fixed control endpoint is correctness + SIMD. An optional speed
        # series does not reserve more model requests or establish acceleration.
        return True
    return not (
        document.get("status") in {"checking", "confirming", "needs_confirmation"}
        or latest.get("status") in {"awaiting_review", "needs_confirmation"}
        or (
            (latest.get("feedback") or {}).get("decision", {}).get("eligible")
            and not latest.get("confirmation")
        )
    )


def _case_history(case, primary, arms, store, reserve_controls, current=None):
    searches = [row for row in primary if row["case"] == case]
    if not searches:
        raise ValueError("Unregistered TSVC source unit")
    controls = [row for row in arms if row["case"] == case]
    ids = [row["session_id"] for row in [*searches, *controls] if row.get("session_id")]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate session identity")
    documents = {
        sid: current if current is not None and sid == current["id"] else store.get(sid)
        for sid in ids
    }
    counts = {sid: _attempt_count(document) for sid, document in documents.items()}
    limits = [row.get("lifetime_request_limit", 20) for row in searches]
    if any(type(limit) is not int or not 1 <= limit <= 100 for limit in limits):
        raise ValueError("Invalid lifetime request limit")
    # Include carried history even when a later primary session has not been created.
    carried = sum(_count(row.get("carried_requests", 0)) for row in searches)
    total = carried + sum(counts.values())
    reserved = 0
    if reserve_controls:
        for control in controls:
            if _control_closed(control, documents):
                continue
            cap = control["max_attempts"]
            if type(cap) is not int or not 1 <= cap <= 100:
                raise ValueError("Invalid control request limit")
            used = counts[control["session_id"]] if control.get("session_id") else 0
            reserved += max(0, cap - used)
    lifetime = min(limits)
    return {
        "case": case,
        "lifetime_spent": total,
        "lifetime_limit": lifetime,
        "reserved_for_controls": reserved,
        "remaining": max(0, lifetime - total - reserved),
        "control_spent": sum(
            counts[row["session_id"]] for row in controls if row.get("session_id")
        ),
    }, counts


def case_budget(case, store, directory=None):
    """Authoritative case-level history, also for an unstarted registered primary."""
    try:
        primary, arms, reserve_controls = _study_rows(_directory(directory))
        budget, _ = _case_history(case, primary, arms, store, reserve_controls)
        return {
            **budget,
            "reason": "shared_request_budget_exhausted"
            if budget["remaining"] == 0
            else None,
        }
    except HISTORY_ERRORS:
        # Unknown is not zero: offline allocations must exclude this source unit.
        return {
            "case": case,
            "lifetime_spent": None,
            "lifetime_limit": None,
            "reserved_for_controls": None,
            "remaining": 0,
            "reason": "budget_history_unavailable",
        }


def request_budget(doc, store, directory=None):
    own = len(doc.get("attempts", []))
    limit = doc["max_attempts"]
    ordinary = {
        "role": "session",
        "role_spent": own,
        "role_limit": limit,
        "remaining": max(0, limit - own),
    }
    if doc.get("verification_profile", "standard") not in {"tsvc151_v1", "tsvc1d_v1"}:
        return ordinary
    directory = _directory(directory)
    try:
        if not (directory / "run-state.json").exists():
            raise ValueError("TSVC request history is unavailable")
        primary, arms, reserve_controls = _study_rows(directory)
        arm = next((row for row in arms if row.get("session_id") == doc["id"]), None)
        row = next((row for row in primary if row.get("session_id") == doc["id"]), None)
        if row is None and arm:
            row = next((row for row in primary if row["case"] == arm["case"]), None)
        if row is None:
            raise ValueError("TSVC model requests require registration before generation")
        budget, counts = _case_history(
            row["case"], primary, arms, store, reserve_controls, current=doc
        )
        carried = _count(row.get("carried_requests", 0))
        role_spent = own if arm else carried + own
        role_limit = (
            min(limit, arm["max_attempts"])
            if arm
            else min(limit + carried, row.get("search_request_limit", 20))
        )
        same_case = [
            other for other in primary if other["case"] == row["case"] and other is not row
        ]
        other_spent = sum(
            _count(other.get("carried_requests", 0))
            + (counts[other["session_id"]] if other.get("session_id") else 0)
            for other in same_case
        )
        # Controls spend their own reserved slice; primary generation cannot consume it.
        reserved = 0 if arm else budget["reserved_for_controls"]
        remaining = max(
            0,
            min(
                limit - own,
                role_limit - role_spent,
                budget["lifetime_limit"] - budget["lifetime_spent"] - reserved,
            ),
        )
        return {
            **budget,
            "role": "control" if arm else "primary",
            "role_spent": role_spent,
            "role_limit": role_limit,
            "other_primary_spent": other_spent,
            "reserved_for_controls": reserved,
            "remaining": remaining,
            "reason": "shared_request_budget_exhausted" if remaining == 0 else None,
        }
    except HISTORY_ERRORS:
        # Unknown history cannot authorize a further model request.
        return {**ordinary, "remaining": 0, "reason": "budget_history_unavailable"}


def require_request_budget(doc, store):
    budget = request_budget(doc, store)
    if budget["remaining"] <= 0:
        raise SessionConflict(
            "Нет доступных запросов модели: общий бюджет поиска и контроля исчерпан "
            "или история недоступна."
        )
    return budget
