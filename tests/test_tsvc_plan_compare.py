"""TSVC2 planning spends a request without executing the planning response."""

import json
from types import SimpleNamespace

import pytest

from Backend.candidate_patch import apply_response, digest
from eval.tsvc151 import plan_compare

SOURCE = "float f(float *a, int n) { return a[n - 1]; }\n"
PLANS = [
    {
        "family": "split",
        "route": "source_refactor",
        "change": "Split the loop.",
        "proof": "Keep exact bounds.",
    },
    {
        "family": "pack",
        "route": "direct_simd",
        "change": "Pack independent lanes.",
        "proof": "Preserve source order.",
    },
]


def response(plans=PLANS, code=SOURCE, headers=None):
    comments = "\n".join("// ISAC_PLAN " + json.dumps(plan) for plan in plans)
    function = code.replace("{", "{\n" + comments + "\n", 1).strip()
    headers = headers or []
    revision = apply_response(SOURCE, function, headers, validate=False)
    return {
        "number": 1,
        "status": "duplicate",
        "normalized_response": {
            "replacement_function": function,
            "required_headers": headers,
        },
        "revisions": [{"number": 1, "code": revision, "sha256": digest(revision)}],
    }


def test_plan_accepts_distinct_metadata_on_unchanged_tokens():
    reformatted = response(code=SOURCE.replace("n - 1", "n-1"))
    assert plan_compare.parse_plans(SOURCE, reformatted) == PLANS


@pytest.mark.parametrize(
    "attempt",
    [
        response(code=SOURCE.replace("n - 1", "n - 2")),
        response(plans=[PLANS[0], {**PLANS[1], "family": "Split"}]),
        response(plans=[PLANS[0], {**PLANS[1], "change": PLANS[0]["change"]}]),
        response(headers=["immintrin.h"]),
    ],
)
def test_plan_rejects_executable_edits_headers_or_equivalent_descriptions(attempt):
    with pytest.raises(ValueError):
        plan_compare.parse_plans(SOURCE, attempt)


def test_pending_verify_for_plan_is_blocked_without_io():
    run = object.__new__(plan_compare.PlanCompare)
    run.protocol = {"arm": "planned"}
    with pytest.raises(ValueError, match="planning"):
        run.post(
            {"session_id": "session"},
            "/api/sessions/session/review",
            {
                "action": "verify",
                "attempt": 1,
                "revision": 1,
            },
        )


def test_changed_planning_response_is_rejected_without_native_verification(
    monkeypatch,
    tmp_path,
):
    run = object.__new__(plan_compare.PlanCompare)
    run.output = tmp_path
    run.protocol = {"arm": "planned"}
    attempt = response(code=SOURCE.replace("n - 1", "n - 2"))
    attempt["status"] = "awaiting_review"
    doc = {"id": "session", "source": SOURCE, "attempts": [attempt]}
    row = {"case": "s001", "session_id": "session"}
    posted = []
    monkeypatch.setattr(run, "post", lambda *args: posted.append(args))
    run.record_plan(row, doc)
    assert row["terminal_reason"] == "planner_invalid"
    assert row["finished"] is True
    assert posted[0][-1]["action"] == "reject_transformation"


def test_external_plan_uses_one_authoritatively_charged_slot(monkeypatch, tmp_path):
    run = object.__new__(plan_compare.PlanCompare)
    run.output = tmp_path
    run.protocol = {"arm": "planned", "planner_transport": "plan_json_v1"}
    row = {"case": "s001", "carried_requests": 0}
    before = {"attempts": [], "query_budget": {"remaining": 3}}
    events = []
    plan = {"status": "valid", "plans": PLANS, "selected_index": 0}

    def check_budget(_row):
        assert events == [("saved", 1)]
        events.append(("acknowledged", 1))
        return {
            "attempts": [],
            "query_budget": {
                "role": "primary",
                "role_limit": 3,
                "role_spent": 1,
                "lifetime_spent": 5,
                "reserved_for_controls": 3,
                "lifetime_limit": 100,
            },
        }

    def plan_request(_run, _row):
        assert events[-1] == ("acknowledged", 1)
        events.append(("dispatched", 1))
        return plan

    monkeypatch.setattr(run, "guard", lambda: None)
    monkeypatch.setattr(
        run, "save", lambda: events.append(("saved", row["carried_requests"]))
    )
    monkeypatch.setattr(run, "doc", check_budget)
    monkeypatch.setattr(
        plan_compare,
        "import_module",
        lambda _name: SimpleNamespace(run_plan=plan_request),
    )
    run.record_external_plan(row, before)

    assert row["carried_requests"] == 1
    assert row["planner_result"] == plan
    assert events == [("saved", 1), ("acknowledged", 1), ("dispatched", 1), ("saved", 1)]


def test_uncertain_external_plan_reservation_is_never_dispatched_again(
    monkeypatch, tmp_path
):
    run = object.__new__(plan_compare.PlanCompare)
    run.output = tmp_path
    run.protocol = {"arm": "planned", "planner_transport": "plan_json_v1"}
    row = {"case": "s001", "carried_requests": 1}
    monkeypatch.setattr(run, "save", lambda: None)
    monkeypatch.setattr(
        plan_compare,
        "import_module",
        lambda _name: pytest.fail("No second planner request"),
    )
    run.record_external_plan(row, {"attempts": []})

    assert row["carried_requests"] == 1
    assert row["terminal_reason"] == "planner_interrupted"


@pytest.mark.parametrize("legacy_attempts", [0, 1])
def test_external_arm_checks_only_codegen_revisions(monkeypatch, legacy_attempts):
    run = object.__new__(plan_compare.PlanCompare)
    run.protocol = {"arm": "planned", "planner_transport": "plan_json_v1"}
    row = {"session_id": "session", "comment_plan_attempts": legacy_attempts}
    calls = []
    monkeypatch.setattr(plan_compare.FullRun, "post", lambda *args: calls.append(args))
    endpoint = "/api/sessions/session/review"
    payload = {"action": "verify", "attempt": 1}
    if legacy_attempts:
        with pytest.raises(ValueError, match="planning"):
            run.post(row, endpoint, payload)
        assert not calls
    else:
        run.post(row, endpoint, payload)
        assert calls == [(run, row, endpoint, payload)]


@pytest.mark.parametrize("legacy_attempts", [0, 1])
def test_first_codegen_uses_plan_zero_after_optional_legacy_plan(
    monkeypatch, legacy_attempts
):
    run = object.__new__(plan_compare.PlanCompare)
    run.protocol = {"arm": "planned", "planner_transport": "plan_json_v1"}
    row = {
        "case": "s001",
        "session_id": "session",
        "archive_note": "",
        "comment_plan_attempts": legacy_attempts,
        "carried_requests": 1,
        "goals": [{"id": "split", "instruction": "Split.", "requires_proof": []}],
        "stages": [{"goal": 0, "route": "source_refactor", "repair_depth": 0}]
        * legacy_attempts,
        "planner_result": {"plans": PLANS, "selected_index": 0},
    }
    doc = {
        "attempts": [{"status": "rejected", "number": 1}] * legacy_attempts,
        "generation_strategy": "source_refactor",
    }
    posted = []
    monkeypatch.setattr(run, "guard", lambda: None)
    monkeypatch.setattr(run, "post", lambda *args: posted.append(args))
    run.generate(row, doc)

    assert row["stages"][-1]["plan_index"] == 0
    assert posted[-1][1].endswith("/attempts")
    assert "Implement the selected LLM plan [split]" in posted[-1][-1]["note"]
