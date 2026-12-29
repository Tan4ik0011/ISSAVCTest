"""The dedicated local planner requires a charged slot and returns metadata."""

import json
from types import SimpleNamespace

import pytest

from Backend.candidate_patch import digest
from eval.tsvc151 import plan_only

PLANS = [
    {
        "family": "split",
        "route": "source_refactor",
        "change": "Peel the wraparound output.",
        "proof": "Preserve predecessor value.",
    },
    {
        "family": "pack",
        "route": "direct_simd",
        "change": "Load old input lanes before stores.",
        "proof": "Keep all loads in bounds.",
    },
]


def response(plans):
    return {
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"content": json.dumps({"plans": plans})},
            }
        ]
    }


def test_plan_json_rejects_duplicate_schedule():
    with pytest.raises(ValueError, match="Repeated planning"):
        plan_only.parse_response(response([PLANS[0], PLANS[0]]))


def test_planning_verifies_budget_before_send(tmp_path, monkeypatch):
    source = "float f(int n, void* arg_info) { return 0.0f; }\n"
    (tmp_path / "source.cpp").write_text(source, encoding="utf-8")
    monkeypatch.setattr(plan_only, "ROOT", tmp_path)
    budget = {"role": "primary", "role_spent": 0, "role_limit": 3}
    doc = {"attempts": [], "query_budget": budget, "id": "test"}
    sent = []

    def request(endpoint, payload):
        sent.append((endpoint, payload))
        return response(PLANS)

    run = SimpleNamespace(
        output=tmp_path,
        doc=lambda _row: doc,
        model=SimpleNamespace(request=request),
        protocol={
            "planner_transport": "plan_json_v1",
            "model_alias": "local",
            "sha256": "protocol",
        },
    )
    row = {
        "case": "case",
        "source": "source.cpp",
        "source_sha256": digest(source),
        "carried_requests": 1,
        "archive_note": "past measurement",
        "goals": [{"instruction": "explain a schedule"}],
    }
    with pytest.raises(ValueError, match="not charged"):
        plan_only.run_plan(run, row)
    assert not sent
    budget["role_spent"] = 1
    assert plan_only.run_plan(run, row)["plans"] == PLANS
    assert len(sent) == 1
    with pytest.raises(ValueError, match="never dispatched again"):
        plan_only.run_plan(run, row)
    assert len(sent) == 1
