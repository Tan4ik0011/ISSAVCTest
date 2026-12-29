import copy
import importlib
import subprocess
import sys
from types import SimpleNamespace

import pytest

from Backend.candidate_patch import digest
from eval.qwen_evidence_study import read, write

pipeline = importlib.import_module("work.tsvc151-20261011.pipeline")
run = importlib.import_module("work.tsvc151-20261011.run")
transition = importlib.import_module("work.tsvc151-20261011.launch_transition")
workflow = importlib.import_module("work.tsvc151-20261011.search_workflow")


def test_second_process_cannot_acquire_writer_and_death_releases_lock(tmp_path):
    script = (
        "import importlib,sys,time\n"
        "from pathlib import Path\n"
        "pipeline=importlib.import_module('work.tsvc151-20261011.pipeline')\n"
        "with pipeline.writer_lock(Path(sys.argv[1])):\n"
        " print('locked',flush=True)\n"
        " time.sleep(30)\n"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", script, str(tmp_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout.readline().strip() == "locked"
        with pytest.raises(RuntimeError, match="owns the writer lock"):
            with pipeline.writer_lock(tmp_path):
                pytest.fail("Second writer admitted")
    finally:
        child.kill()
        child.communicate(timeout=10)
    with pipeline.writer_lock(tmp_path):
        assert (tmp_path / "controller-writer.lock").exists()


@pytest.mark.parametrize(
    "control",
    [
        {"active_mode": "strict", "paused": True},
        {"active_mode": "tolerance", "paused": False},
    ],
)
def test_round_one_observes_pause_and_mode_before_strict_visit(
    tmp_path, monkeypatch, control
):
    commands = importlib.import_module("work.tsvc151-20261011.experiment_control")
    write(tmp_path / "experiment-control.json", control)
    write(tmp_path / "plan.json", {"api_root": "unused"})
    write(
        tmp_path / "run-state.json", {"cursor": {"round": 1}, "runs": [{"finished": False}]}
    )
    calls = []
    modules = {
        "run": SimpleNamespace(main=lambda **_kw: calls.append("strict_first")),
        "ablation": SimpleNamespace(main=lambda **_kw: None),
        "storage_confirmation_report": SimpleNamespace(OUT=tmp_path, main=lambda: None),
        "report_comparison": SimpleNamespace(OUT=tmp_path, main=lambda: None),
        "progress_reports": SimpleNamespace(main=lambda: None),
    }
    monkeypatch.setattr(pipeline, "OUT", tmp_path)
    monkeypatch.setattr(pipeline, "_phase_errors", {})
    monkeypatch.setattr(
        pipeline.importlib, "import_module", lambda name: modules[name.rsplit(".", 1)[-1]]
    )
    monkeypatch.setattr(commands, "process_commands", lambda *_args: control)
    monkeypatch.setattr(pipeline, "cycle", lambda *_args: True)
    monkeypatch.setattr(pipeline, "work_available", lambda: False)
    monkeypatch.setattr(
        pipeline.time, "sleep", lambda _seconds: (_ for _ in ()).throw(KeyboardInterrupt())
    )
    with pytest.raises(KeyboardInterrupt):
        pipeline._main()
    assert calls == []


def test_frozen_plan_rejects_changed_state_before_writing(tmp_path, monkeypatch):
    write(tmp_path / "plan.json", {"implementation_sha256": "current"})
    write(tmp_path / "run-state.json", {"implementation_sha256": "old", "runs": []})
    monkeypatch.setattr(run, "implementation_hash", lambda: "current")
    before = (tmp_path / "run-state.json").read_bytes()
    with pytest.raises(ValueError, match="different implementation"):
        run.validate_frozen(tmp_path)
    assert (tmp_path / "run-state.json").read_bytes() == before


def test_new_primary_creation_explicitly_uses_contract_family_scheduler():
    assert run.creation_options(
        {"search_policy": transition.POLICY}, {"numerical_mode": "tolerance"}
    ) == {
        "search_policy": transition.POLICY,
        "family_scheduler": "public_cost_ucb",
        "numerical_mode": "tolerance",
    }
    assert run.creation_options({}, {}) == {}


def test_pending_qualification_moves_to_history_and_same_attempt_needs_revalidation():
    attempt = {
        "number": 7,
        "status": "checked",
        "revisions": [{"number": 2, "sha256": "candidate", "code": "body"}],
    }
    doc = {"attempts": [attempt]}
    qualification = {
        "passed": True,
        "code_review": "pending",
        "candidate_sha256": "candidate",
    }
    row = {
        "finished": True,
        "terminal_reason": "awaiting_structural_review",
        "qualification": qualification,
        "requests": 9,
    }
    result = transition.row_boundary(row, doc, primary=True, implementation="new")
    assert row["qualification"] == qualification and doc["attempts"] == [attempt]
    assert not result["finished"] and "qualification" not in result
    assert result["historical_qualifications"] == [qualification]
    assert result["first_new_attempt"] == 2
    assert result["revalidate_latest_candidate"] == {
        "attempt": 7,
        "revision": 2,
        "candidate_sha256": "candidate",
    }
    assert result["search_policy"] == transition.POLICY


def test_closed_heldout_failure_and_historical_optimized_result_remain_closed():
    for row in (
        {"finished": True, "terminal_reason": "heldout_qualification_failed"},
        {
            "finished": True,
            "optimization_confirmed": True,
            "qualification": {"passed": True, "code_review": "accepted"},
        },
    ):
        result = transition.row_boundary(
            row, {"attempts": []}, primary=True, implementation="new"
        )
        assert result["finished"]
        assert "revalidate_latest_candidate" not in result
    assert result["historical_optimization_confirmed"]
    assert result["qualification"]["historical_only"]


def test_excluded_historical_controls_and_placeholders_never_reopen():
    rows = [
        {
            "finished": True,
            "comparison_eligible": False,
            "terminal_reason": "protocol_superseded",
        },
        {"finished": True, "session_id": None},
    ]
    for row in rows:
        result = transition.row_boundary(row, None, primary=False, implementation="new")
        assert result["finished"]
        assert "revalidate_latest_candidate" not in result


def test_new_certificate_cannot_apply_an_old_review_with_the_same_code():
    q = {
        "passed": True,
        "code_review": "pending",
        "candidate_sha256": "candidate",
        "implementation_sha256": "new",
    }
    row = {"qualification": q}
    doc = {"source_sha256": "source", "attempts": []}
    old = {
        "decision": "accepted",
        "source_sha256": "source",
        "candidate_sha256": "candidate",
    }
    assert not workflow.apply_review(row, old, doc)
    assert q["code_review"] == "pending"
    assert workflow.apply_review(row, {**old, "implementation_sha256": "new"}, doc)


def test_revalidate_boundary_does_not_generate_or_replace_the_attempt(monkeypatch):
    import eval.qwen_evidence_study as evidence

    doc = {
        "id": "session",
        "status": "checked",
        "attempts": [
            {
                "number": 4,
                "revisions": [{"number": 1, "sha256": "candidate", "code": "body"}],
            }
        ],
    }
    row = {
        "revalidate_latest_candidate": {
            "attempt": 4,
            "revision": 1,
            "candidate_sha256": "candidate",
        }
    }
    calls = []
    api = SimpleNamespace(request=lambda route, payload: calls.append((route, payload)))
    monkeypatch.setattr(evidence, "wait_idle", lambda *_args, **_kw: copy.deepcopy(doc))
    result = workflow.revalidate_boundary(
        row,
        doc,
        api,
        {
            "implementation_sha256": "new",
            "version_transition": {"transition_sha256": "boundary"},
        },
    )
    assert result["attempts"] == doc["attempts"]
    assert len(calls) == 1 and calls[0][1]["action"] == "verify"
    assert calls[0][0].endswith("/review")
    assert "revalidate_latest_candidate" not in row
    assert row["boundary_revalidation"]["implementation_sha256"] == "new"


def make_prepared_history(tmp_path, monkeypatch):
    root = tmp_path / "root"
    out = root / "work/study"
    (out / "tolerance").mkdir(parents=True)
    (root / "Backend").mkdir()
    (root / "source.cpp").write_text("source")
    source_sha = digest("source")
    write(out / "experiment-registry.json", {"directories": ["tolerance"]})
    write(
        out / "experiment-control.json",
        {"paused": True, "active_mode": "tolerance", "last_command": 60},
    )
    write(out / "controller-health.json", {"status": "stopped"})
    documents = {}
    for folder, sid in ((out, "strict"), (out / "tolerance", "tolerance")):
        row = {
            "case": "case",
            "source": "source.cpp",
            "source_sha256": source_sha,
            "session_id": sid,
            "carried_requests": 2,
            "requests": 5,
            "finished": False,
            "lifetime_request_limit": 100,
            "search_request_limit": 100,
        }
        value = {
            "implementation_sha256": "old",
            "protocol": "old",
            "api_root": "unused",
            "controller_sha256": {},
            "runs": [row],
        }
        write(folder / "plan.json", value)
        write(
            folder / "run-state.json",
            {**value, "cursor": {"round": 2, "case_index": 0, "starting_attempts": None}},
        )
        documents[sid] = {
            "id": sid,
            "source_sha256": source_sha,
            "status": "ready",
            "generation_strategy": "adaptive_hybrid",
            "attempts": [{"number": 1, "status": "duplicate", "revisions": []}],
        }
    monkeypatch.setattr(transition, "implementation_hash", lambda: "new")
    monkeypatch.setattr(transition, "IMPLEMENTATION_FILES", ())
    calls = []

    class API:
        def __init__(self, _root):
            pass

        def request(self, route, payload=None):
            sid = route.split("/")[3]
            if payload:
                calls.append((route, payload))
                documents[sid].update(
                    search_policy=payload["search_policy"],
                    family_scheduler=payload["family_scheduler"],
                )
            return copy.deepcopy(documents[sid])

    monkeypatch.setattr(transition, "API", API)
    return root, out, documents, calls


def test_prepare_is_immutable_readonly_and_activation_preserves_budget_and_cursor(
    tmp_path, monkeypatch
):
    root, out, documents, calls = make_prepared_history(tmp_path, monkeypatch)
    before = {
        folder: read(folder / "run-state.json") for folder in (out, out / "tolerance")
    }
    manifest = transition.prepare(out, root)
    assert not calls
    assert read(out / "tolerance/run-state.json") == before[out / "tolerance"]
    assert manifest["sessions"]["tolerance"]["expected_attempts"] == 1
    assert manifest["previous_implementation_sha256"] == "old"
    transition.activate(out)
    after = read(out / "tolerance/run-state.json")
    assert after["cursor"] == before[out / "tolerance"]["cursor"]
    assert after["runs"][0]["carried_requests"] == 2 and after["runs"][0]["requests"] == 5
    assert after["runs"][0]["lifetime_request_limit"] == 100
    assert documents["tolerance"]["attempts"] == [
        {"number": 1, "status": "duplicate", "revisions": []}
    ]
    assert len(calls) == 1 and calls[0][0].endswith("/search-policy-transition")
    assert read(out / "experiment-control.json")["paused"]
    transition.activate(out)
    assert len(calls) == 1


def test_changed_prepared_updates_cannot_activate_sessions(tmp_path, monkeypatch):
    root, out, _documents, calls = make_prepared_history(tmp_path, monkeypatch)
    transition.prepare(out, root)
    path = out / "launch-v43/updates.json"
    updates = read(path)
    updates["tolerance/run-state.json"]["runs"][0]["lifetime_request_limit"] = 200
    write(path, updates)
    with pytest.raises(ValueError, match="state updates changed"):
        transition.activate(out)
    assert not calls


def test_mixed_version_controls_do_not_produce_combined_statistical_tests():
    from tests.test_comparison_report import fixture
    from tests.test_tsvc_allocation_v40 import pair_fixture

    report = importlib.import_module("work.tsvc151-20261011.report_comparison")
    modes = importlib.import_module("work.tsvc151-20261011.mode_comparison")
    state, plan, docs = fixture()
    plan["version_transition"] = {"transition_sha256": "new"}
    result = report.summarize(state, plan, docs)
    assert result["status"] == "complete" and result["comparisons"] == []
    assert all(row["confidence_interval_95"] is None for row in result["profiles"])
    plan, states, docs = pair_fixture()
    plan["version_transition"] = {"transition_sha256": "new"}
    result = modes.paired_summary(plan, states, docs)
    assert result["complete"] and result["tests"] == []
    assert all(
        row["acceptance_interval_95"] is None for row in result["mode_totals"].values()
    )
