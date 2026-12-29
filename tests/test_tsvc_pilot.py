"""Bounded TSVC2 pilot: goals, accounting and private-feedback boundary."""

import copy

import pytest

from eval.tsvc151.pilot import (
    PROTOCOL,
    Pilot,
    choose_stage,
    freeze,
    select_cohort,
    task_note,
)


def test_selection_uses_current_baseline_and_budget_without_old_outcomes():
    inventory = {"cases": []}
    baseline = {"cases": []}
    budgets = {"cases": []}
    for tier, count in {"direct": 5, "boundary": 3, "ordered": 3,
                        "control": 3, "indexed": 2, "layout": 2}.items():
        for index in range(count):
            name = f"{tier}_{index}"
            inventory["cases"].append({
                "case_id": name, "tier": tier, "source": name + ".cpp",
                "source_sha256": name, "goals": [{"id": "goal"}],
            })
            baseline["cases"].append({"case_id": name, "status": "complete",
                                      "source_sha256": name,
                                      "current_adapted_stratum": "missed_both"})
            budgets["cases"].append({"id": name, "budget_history_status": "available",
                                     "remaining_requests": 3})
    cohort = select_cohort(inventory, baseline, budgets)
    assert len(cohort) == 12
    assert len({row["case"] for row in cohort}) == 12
    budgets["cases"][0]["qualification"] = {"private": "DO_NOT_READ"}
    assert select_cohort(inventory, baseline, budgets) == cohort
    for row in budgets["cases"]:
        row["remaining_requests"] = 0
    with pytest.raises(ValueError, match="budget|quota"):
        select_cohort(inventory, baseline, budgets)


def goals():
    return [{"id": "boundary_split", "instruction": "Find the actual boundary.",
             "requires_proof": ["Preserve all source ordered reads."]},
            {"id": "ordered_term_pack", "instruction": "Keep scalar order.",
             "requires_proof": ["Exact FP."]}]


def test_first_stage_and_bounded_repair_then_route_switch():
    row = {"goals": goals(), "stages": []}
    first = choose_stage(row, [])
    assert first["route"] == "source_refactor"
    row["stages"].append(first)
    bad = {"number": 1, "status": "checked", "revisions": [{"code": "body"}],
           "feedback": {"validation_passed": False, "failure_stage": "correctness"}}
    repair = choose_stage(row, [bad])
    assert repair["goal"] == first["goal"] and repair["repair_depth"] == 1
    row["stages"].append(repair)
    third = choose_stage(row, [bad, {**bad, "number": 2}])
    assert third["route"] == "direct_simd"
    assert third["repair_depth"] == 0


def test_duplicate_changes_route_and_note_carries_one_goal_all_obligations():
    row = {"goals": goals(), "stages": []}
    first = choose_stage(row, [])
    row["stages"].append(first)
    second = choose_stage(row, [{"status": "duplicate"}])
    assert second["route"] == "direct_simd"
    note = task_note(row, second)
    assert "boundary_split" in note
    assert "ordered_term_pack" not in note  # Extra proof obligations, not another task.
    assert "Exact FP" in note and len(note) <= 2000


def test_no_closed_outcome_can_enter_model_note():
    row = {"goals": goals(), "stages": [],
           "qualification": {"secret": "PRIVATE_HELDOUT_INPUT"}}
    before = copy.deepcopy(row)
    note = task_note(row, choose_stage(row, []))
    assert "PRIVATE" not in note and row == before
    assert PROTOCOL.startswith("tsvc2-staged-")


def test_lost_final_post_reuses_key_despite_exhausted_budget(monkeypatch):
    pilot = object.__new__(Pilot)
    row = {"case": "s", "session_id": "session"}
    pilot.state = {"runs": [row], "model_request_ledger": [
        {"case": "s", "key": "one", "target_attempt": 1},
        {"case": "s", "key": "two", "target_attempt": 2},
        {"case": "s", "key": "three", "target_attempt": 3},
    ]}
    doc = {"query_budget": {"remaining": 0}, "attempts": [{}, {}, {}]}
    monkeypatch.setattr(pilot, "doc", lambda _row: doc)
    snapshots = []
    monkeypatch.setattr(pilot, "save", lambda: snapshots.append(copy.deepcopy(row)))

    class LostReply:
        calls = []

        def request(self, endpoint, payload):
            self.calls.append((endpoint, payload))
            if len(self.calls) == 1:
                raise TimeoutError("POST accepted but reply lost")
            return doc

    pilot.api = LostReply()
    payload = {"request_key": "three", "note": "same frozen task"}
    with pytest.raises(TimeoutError):
        pilot.post(row, "/api/sessions/session/attempts", payload)
    assert row["pending_action"]["payload"] == payload
    assert snapshots[0]["pending_action"]["payload"] == payload
    pilot.post(row, "/api/sessions/session/attempts", payload)
    assert pilot.api.calls[0] == pilot.api.calls[1]
    assert len(pilot.state["model_request_ledger"]) == 3
    assert "pending_action" not in row


def test_new_post_with_empty_budget_and_paused_retry_are_blocked(monkeypatch):
    pilot = object.__new__(Pilot)
    row = {"case": "s", "session_id": "session"}
    pilot.state = {"runs": [row], "model_request_ledger": []}
    doc = {"query_budget": {"remaining": 0}, "attempts": []}
    monkeypatch.setattr(pilot, "doc", lambda _row: doc)
    with pytest.raises(RuntimeError, match="budget"):
        pilot.post(row, "/api/sessions/session/attempts", {"request_key": "new"})
    doc["pause_requested"] = True
    with pytest.raises(RuntimeError, match="paused"):
        pilot.post(row, "/api/sessions/session/review", {"request_key": "review"})


def test_last_candidate_is_verified_after_model_budget_is_exhausted(monkeypatch):
    from Backend.candidate_patch import digest

    pilot = object.__new__(Pilot)
    row = {"case": "s", "session_id": "session", "goals": goals(), "stages": []}
    revision = {"number": 1, "sha256": digest("candidate"), "code": "candidate"}
    latest = {"number": 3, "status": "awaiting_review", "revisions": [revision]}
    doc = {"status": "awaiting_review", "baseline": {"validation_passed": True},
           "attempts": [{}, {}, latest], "query_budget": {"remaining": 0}}
    monkeypatch.setattr(pilot, "wait_idle", lambda _row: doc)
    monkeypatch.setattr(pilot, "doc", lambda _row: doc)
    posts = []

    def post(_row, endpoint, payload):
        posts.append((endpoint, payload))
        latest.update(checked_revision=1, status="checked",
                      feedback={"validation_passed": False, "failure_stage": "correctness"})

    monkeypatch.setattr(pilot, "post", post)
    pilot.visit(row)
    assert posts[0][1]["action"] == "verify"
    assert row["finished"] and row["terminal_reason"] == "request_budget_exhausted"


def test_freeze_and_guard_bind_controller_state_and_goals(tmp_path, monkeypatch):
    import eval.tsvc151.pilot as module

    rows = [{"case": str(index), "source": str(index) + ".cpp",
             "source_sha256": str(index), "tier": "direct",
             "current_adapted_stratum": "missed_both", "goals": goals(), "stages": []}
            for index in range(12)]
    monkeypatch.setattr(module, "select_cohort", lambda *_args: rows)
    monkeypatch.setattr(module, "implementation_hash", lambda: "implementation")
    freeze(tmp_path, {}, {"identity_sha256": "baseline"}, {})

    class LocalAPI:
        def request(self, route):
            if route == "/api/health":
                return {"llm_available": True}
            return {"model_alias": "autoveccoder-8b-q4", "total_slots": 1,
                    "default_generation_settings": {"n_ctx": 16384}}

    pilot = Pilot(tmp_path, api=LocalAPI(), model=LocalAPI())
    pilot.guard()  # Exercises byte-file hashing too.
    pilot.state["runs"][0]["goals"][0]["id"] = "changed"
    with pytest.raises(ValueError, match="goal changed"):
        pilot.guard()


@pytest.mark.parametrize("public_passed", [True, False])
def test_closed_failure_stops_without_feedback_public_failure_can_reject(
    monkeypatch, public_passed
):
    from pathlib import Path

    pilot = object.__new__(Pilot)
    row = {"case": "s", "session_id": "session"}
    calls = []

    def gate(_row, _revision, kind):
        calls.append(kind)
        return {"passed": public_passed if kind == "public" else False}, Path(kind)

    posts = []
    monkeypatch.setattr(pilot, "gate", gate)
    monkeypatch.setattr(pilot, "post", lambda *_args: posts.append(_args))
    terminal = pilot.qualify(row, {}, {"number": 3}, {"number": 1, "sha256": "sha"})
    if public_passed:
        assert terminal and row["finished"] and not posts
        assert row["terminal_reason"] == "heldout_qualification_failed"
        assert calls == ["public", "closed"]
    else:
        assert not terminal and len(posts) == 1 and calls == ["public"]
        assert posts[0][2]["action"] == "reject_transformation"


def test_lost_create_retains_identical_creation_key(monkeypatch):
    pilot = object.__new__(Pilot)
    pilot.state = {"runs": [], "model_request_ledger": []}
    row = {"case": "s"}
    monkeypatch.setattr(pilot, "save", lambda: None)

    class LostCreate:
        calls = []

        def request(self, endpoint, payload):
            self.calls.append((endpoint, payload))
            if len(self.calls) == 1:
                raise TimeoutError("created but response lost")
            return {"id": "same-created-session"}

    pilot.api = LostCreate()
    payload = {"request_key": "creation-key", "code": "source"}
    with pytest.raises(TimeoutError):
        pilot.post(row, "/api/sessions", payload)
    answer = pilot.post(row, "/api/sessions", payload)
    assert answer["id"] == "same-created-session"
    assert pilot.api.calls[0] == pilot.api.calls[1]


def test_registered_branch_rejects_other_protocol(tmp_path, monkeypatch):
    import eval.tsvc151.pilot as module
    from Backend.atomic_json import write_json

    monkeypatch.setattr(module, "STUDY", tmp_path / "study")
    pilot = object.__new__(Pilot)
    pilot.output = tmp_path / "output"
    pilot.protocol = {"sha256": "new"}
    pilot.state = {"runs": []}
    path = module.STUDY / module.BRANCH / "run-state.json"
    write_json(path, {"protocol_sha256": "other", "runs": []})
    with pytest.raises(ValueError, match="another protocol"):
        pilot.save()
    assert module.read_json(path)["protocol_sha256"] == "other"


def test_policy_rejected_revision_is_not_submitted_to_native_runner(monkeypatch):
    from Backend.candidate_patch import digest

    pilot = object.__new__(Pilot)
    row = {"case": "s", "session_id": "session", "goals": goals(),
           "stages": [{"goal": 0, "route": "direct_simd", "repair_depth": 0}]}
    revision = {"number": 1, "sha256": digest("policy-rejected"),
                "code": "policy-rejected"}
    doc = {"status": "ready", "baseline": {"validation_passed": True},
           "generation_strategy": "direct_simd", "query_budget": {"remaining": 2},
           "attempts": [{"number": 1, "status": "policy_rejected",
                         "revisions": [revision]}]}
    posts = []
    monkeypatch.setattr(pilot, "wait_idle", lambda _row: doc)
    monkeypatch.setattr(pilot, "doc", lambda _row: doc)
    monkeypatch.setattr(pilot, "guard", lambda: None)
    monkeypatch.setattr(pilot, "post", lambda _row, endpoint, payload:
                        posts.append((endpoint, payload)))
    pilot.visit(row)
    assert len(posts) == 1 and posts[0][0].endswith("/attempts")
    assert row["handled_revision"] == revision["sha256"]


def test_nonqualifying_confirmation_is_disposed_before_reserved_generation(monkeypatch):
    from Backend.candidate_patch import digest

    pilot = object.__new__(Pilot)
    revision = {"number": 1, "sha256": digest("candidate"), "code": "candidate"}
    stage = {"goal": 0, "route": "direct_simd", "repair_depth": 0}
    row = {"case": "s293", "session_id": "session", "goals": goals(),
           "stages": [stage, stage, stage], "handled_revision": revision["sha256"]}
    feedback = {"validation_passed": True, "decision": {"eligible": True},
                "simd_transformation_decision": {"eligible": False}}
    latest = {"number": 2, "status": "needs_confirmation", "checked_revision": 1,
              "revisions": [revision], "feedback": feedback}
    doc = {"status": "needs_confirmation", "baseline": {"validation_passed": True},
           "generation_strategy": "direct_simd", "query_budget": {"remaining": 1},
           "attempts": [{"number": 1}, latest]}
    key = pilot.key(row, "generate-3")
    pilot.state = {"runs": [row], "model_request_ledger": [
        {"case": "s293", "key": key, "target_attempt": 3},
    ]}
    monkeypatch.setattr(pilot, "wait_idle", lambda _row: doc)
    monkeypatch.setattr(pilot, "doc", lambda _row: doc)
    monkeypatch.setattr(pilot, "guard", lambda: None)
    monkeypatch.setattr(pilot, "save", lambda: None)

    class LostReviewReply:
        calls = []

        def request(self, endpoint, payload):
            self.calls.append((endpoint, payload))
            if endpoint.endswith("/review"):
                assert payload["action"] == "reject_transformation"
                latest["status"] = "rejected"
                doc["status"] = "ready"
                if len(self.calls) == 1:
                    raise TimeoutError("Review accepted but reply lost")
            else:
                assert latest["status"] == "rejected"
            return doc

    pilot.api = LostReviewReply()
    with pytest.raises(TimeoutError, match="reply lost"):
        pilot.visit(row)
    pending = row["pending_action"]
    pilot.post(row, pending["endpoint"], pending["payload"])
    pilot.visit(row)

    first, replay, generation = pilot.api.calls
    assert first == replay
    payload = first[1]
    assert (payload["attempt"], payload["revision"]) == (2, 1)
    assert payload["request_key"] == pilot.key(
        row, f"decline-confirmation-2:1:{revision['sha256']}",
    )
    assert "SIMD" in payload["note"]
    assert generation[0].endswith("/attempts") and generation[1]["request_key"] == key
    assert len(pilot.state["model_request_ledger"]) == 1
    assert latest["feedback"] is feedback


@pytest.mark.parametrize("eligible", [None, True])
def test_unresolved_confirmation_cannot_post_or_reject(monkeypatch, eligible):
    from Backend.candidate_patch import digest

    pilot = object.__new__(Pilot)
    revision = {"number": 1, "sha256": digest("candidate"), "code": "candidate"}
    row = {"case": "s", "session_id": "session", "goals": goals(), "stages": [],
           "handled_revision": revision["sha256"]}
    latest = {"number": 1, "status": "needs_confirmation", "checked_revision": 1,
              "revisions": [revision], "feedback": {"validation_passed": True,
                  "simd_transformation_decision": {"eligible": eligible}}}
    doc = {"status": "needs_confirmation", "baseline": {"validation_passed": True},
           "generation_strategy": "source_refactor", "query_budget": {"remaining": 2},
           "attempts": [latest]}
    monkeypatch.setattr(pilot, "wait_idle", lambda _row: doc)
    monkeypatch.setattr(pilot, "guard", lambda: None)
    monkeypatch.setattr(pilot, "post", lambda *_args: pytest.fail("Unexpected POST"))
    with pytest.raises(RuntimeError, match="awaits review"):
        pilot.visit(row)


def test_native_infrastructure_failure_stops_before_next_request(monkeypatch):
    from Backend.candidate_patch import digest

    pilot = object.__new__(Pilot)
    revision = {"number": 1, "sha256": digest("candidate"), "code": "candidate"}
    row = {"case": "s", "session_id": "session", "goals": goals(), "stages": [],
           "handled_revision": revision["sha256"]}
    latest = {"number": 1, "status": "awaiting_review", "revisions": [revision]}
    doc = {"status": "awaiting_review", "baseline": {"validation_passed": True},
           "generation_strategy": "source_refactor", "query_budget": {"remaining": 2},
           "attempts": [latest]}
    monkeypatch.setattr(pilot, "wait_idle", lambda _row: doc)
    monkeypatch.setattr(pilot, "doc", lambda _row: doc)
    monkeypatch.setattr(pilot, "guard", lambda: None)
    actions = []

    def post(_row, _endpoint, payload):
        actions.append(payload.get("action"))
        if payload.get("action") == "verify":
            latest.update(status="infrastructure_error", checked_revision=1)
            doc.update(status="infrastructure_error", error="Runner unavailable")

    monkeypatch.setattr(pilot, "post", post)
    pilot.visit(row)
    assert actions == ["verify"]
    assert row["finished"] and row["terminal_reason"] == "infrastructure_error"


def test_transient_audit_failure_keeps_closed_pass_resumable(tmp_path, monkeypatch):
    import eval.tsvc151.pilot as module

    pilot = object.__new__(Pilot)
    pilot.output = tmp_path
    monkeypatch.setattr(module, "ROOT", tmp_path)
    gate_dir = tmp_path / "gates" / "s"
    gate_dir.mkdir(parents=True)
    row = {"case": "s", "source": "source.cpp", "session_id": "session"}
    monkeypatch.setattr(pilot, "gate", lambda _row, _revision, kind:
                        ({"passed": True}, gate_dir / f"{kind}.json"))

    def fail_audit(*_args, **_kwargs):
        raise TimeoutError("Audit timed out")

    monkeypatch.setattr(module.subprocess, "run", fail_audit)
    with pytest.raises(TimeoutError, match="Audit timed out"):
        pilot.qualify(row, {}, {"number": 1}, {"number": 1, "sha256": "sha"})
    assert row["qualification"]["passed"]
    assert not row.get("finished") and "terminal_reason" not in row
