import pytest

from Backend.atomic_json import write_json
from eval.tsvc151 import early_campaign as campaign
from eval.tsvc151.model_call_ledger import CallLedger


def calibration_fixture(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign, "ROOT", tmp_path)
    monkeypatch.setattr(campaign.agent, "hashes", lambda: {"agent": "helper"})
    monkeypatch.setattr(campaign, "implementation_hash", lambda: "implementation")
    monkeypatch.setattr(campaign, "hashes", lambda: {"campaign": "helper"})
    root = tmp_path / "calibration"
    root.mkdir()
    write_json(root / "protocol.json", {"kind": "calibration"})
    write_json(root / "state.json", {"status": "finished"})
    write_json(root / "results.json", [{"status": "counterexample"}])
    (root / "calls.sqlite3").write_bytes(b"calibration ledger fixture")
    artifacts = {p.name: campaign.sha(p) for p in root.iterdir()}
    write_json(
        root / "assessment.json",
        {
            "passed": True,
            "protocol_sha256": campaign.identity(campaign.read(root / "protocol.json")),
            "helpers": campaign.agent.hashes(),
            "implementation": "implementation",
            "artifacts": artifacts,
        },
    )
    write_json(
        root / "semantic-review.json",
        {
            "passed": True,
            "assessment_sha256": campaign.sha(root / "assessment.json"),
            "artifacts_sha256": campaign.identity(artifacts),
            "reviewer": "root",
            "notes": ["Read candidate and concrete counterexample in this unit fixture."],
        },
    )
    return root


def campaign_fixture(tmp_path, monkeypatch):
    calibration = calibration_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(
        campaign,
        "historical_counts",
        lambda: {
            "counts": dict.fromkeys(campaign.COHORT, 0),
            "calls": [],
            "total_direct_calls": 0,
        },
    )

    def prepare(folder, case, mode, *, seed, **limits):
        folder.mkdir(parents=True)
        protocol = {
            "version": campaign.agent.VERSION,
            "case": case,
            "mode": mode,
            "source_sha256": "pinned-" + case,
            "parameters": {"seed": seed},
            "calibration": None,
            **limits,
        }
        write_json(folder / "protocol.json", protocol)
        write_json(folder / "state.json", {"status": "prepared"})
        for name in ("calls", "tools"):
            CallLedger(
                folder / (name + ".sqlite3"),
                binding=campaign.identity(protocol),
                limit=limits["calls"],
            )
        return protocol

    monkeypatch.setattr(campaign.agent, "prepare", prepare)
    budgets = {
        "cases": [
            {"id": case, "budget_history_status": "available", "remaining_requests": 40}
            for case in campaign.COHORT
        ]
    }
    return calibration, budgets


def test_calibration_requires_bound_semantic_review(tmp_path, monkeypatch):
    calibration = calibration_fixture(tmp_path, monkeypatch)
    campaign.validate_calibration(calibration)
    review = campaign.read(calibration / "semantic-review.json")
    review["passed"] = False
    write_json(calibration / "semantic-review.json", review)
    with pytest.raises(ValueError, match="both pass"):
        campaign.prepare(tmp_path / "study", calibration, budgets={"cases": []})
    assert not (tmp_path / "study").exists()


def test_calibration_rejects_changed_evidence_and_implementation(tmp_path, monkeypatch):
    calibration = calibration_fixture(tmp_path, monkeypatch)
    (calibration / "results.json").write_text("[]")
    with pytest.raises(ValueError, match="missing or changed"):
        campaign.validate_calibration(calibration)
    monkeypatch.setattr(campaign.agent, "hashes", lambda: {"agent": "different"})
    with pytest.raises(ValueError, match="revision changed"):
        campaign.validate_calibration(calibration)


def test_two_seeds_preserve_equal_caps_and_balanced_mode_order(tmp_path, monkeypatch):
    calibration, budgets = campaign_fixture(tmp_path, monkeypatch)
    output = tmp_path / "study"
    protocol = campaign.prepare(output, calibration, budgets=budgets)
    assert len(protocol["tasks"]) == 180
    assert protocol["seeds"] == [20261111, 20261112]
    assert protocol["single_seed_preliminary"] is False
    assert [t["mode"] for t in protocol["tasks"][:9]] == list("ABCB CACAB".replace(" ", ""))
    assert [t["mode"] for t in protocol["tasks"][90:93]] == list("BCA")
    assert {r["reserved_for_study"] for r in protocol["budget_plan"]} == {36}
    assert {r["remaining_after_maximum"] for r in protocol["budget_plan"]} == {4}
    assert [t["case"] for t in protocol["tasks"] if t["known_control"]][:3] == ["s271"] * 3
    assert campaign.load_protocol(output)["sha256"] == protocol["sha256"]
    for task in protocol["tasks"]:
        frozen = campaign.read(output / task["directory"] / "protocol.json")
        assert {k: frozen[k] for k in campaign.LIMITS} == campaign.LIMITS


def test_missing_or_insufficient_historical_budget_cannot_be_reset(tmp_path, monkeypatch):
    calibration, budgets = campaign_fixture(tmp_path, monkeypatch)
    budgets["cases"][0]["remaining_requests"] = 35
    with pytest.raises(ValueError, match="Insufficient historical budget for s271"):
        campaign.prepare(tmp_path / "study", calibration, budgets=budgets)
    budgets["cases"][0]["remaining_requests"] = 40
    budgets["cases"][0]["budget_history_status"] = "unavailable"
    with pytest.raises(ValueError, match="budget unavailable"):
        campaign.prepare(tmp_path / "study", calibration, budgets=budgets)


def test_single_seed_is_explicitly_preliminary(tmp_path, monkeypatch):
    calibration, budgets = campaign_fixture(tmp_path, monkeypatch)
    protocol = campaign.prepare(tmp_path / "study", calibration, budgets=budgets, seeds=[7])
    assert protocol["single_seed_preliminary"]
    assert len(protocol["tasks"]) == 90
    assert {p["reserved_for_study"] for p in protocol["budget_plan"]} == {18}


def add_history_ledger(folder, case, number, prefix):
    folder.mkdir(parents=True, exist_ok=True)
    write_json(folder / "protocol.json", {"case": case})
    ledger = CallLedger(folder / "calls.sqlite3", binding=case, limit=max(1, number))
    for i in range(number):
        ticket = ledger.reserve(prefix + str(i), {"history": i})
        ledger.finish(ticket, status="success", response={})


def history_fixture(tmp_path):
    for model in ("30b", "35b", "9b"):
        folder = tmp_path / "work/proof-before-code-20261110" / model
        folder.mkdir(parents=True)
        for stage in ("plan", "code"):
            write_json(
                folder / (stage + "-request.json"), {"messages": [{"content": "s271"}]}
            )
    for name, case, count in (
        ("s271-final", "s271", 2),
        ("s271-typed-json", "s271", 2),
        ("s2711", "s2711", 1),
        ("s2711-json", "s2711", 1),
        ("s2711-typed-json", "s2711", 1),
    ):
        add_history_ledger(
            tmp_path / "work/checked-plan-20261110" / name, case, count, name
        )
    add_history_ledger(
        tmp_path / "work/experiment-agent-pilot-20261111", "s271", 3, "pilot"
    )
    old = tmp_path / "work/experiment-abc30-20261111-v2"
    tasks = [{"case": "s271", "mode": "A"}, {"case": "s2711", "mode": "B"}]
    for task in tasks:
        add_history_ledger(
            old / task["case"] / task["mode"],
            task["case"],
            14 if task["case"] == "s271" else 8,
            "old",
        )
    write_json(old / "campaign.json", {"tasks": tasks})


def test_history_uses_actual_sources_and_deduplicates_call_ids(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign, "ROOT", tmp_path)
    history_fixture(tmp_path)
    history = campaign.historical_counts()
    assert history["counts"]["s271"] == 27
    assert history["counts"]["s2711"] == 11
    assert history["total_direct_calls"] == 38
    # A duplicated new-version ledger must not charge a reservation twice.
    copy = tmp_path / "work/new-study/seed-1/s271/A"
    copy.mkdir(parents=True)
    origin = tmp_path / "work/experiment-agent-pilot-20261111/calls.sqlite3"
    (copy / "calls.sqlite3").write_bytes(origin.read_bytes())
    write_json(
        copy / "protocol.json",
        {"version": campaign.agent.VERSION, "case": "s271", "calibration": None},
    )
    assert campaign.historical_counts()["counts"]["s271"] == 27


def test_missing_history_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign, "ROOT", tmp_path)
    history_fixture(tmp_path)
    missing = tmp_path / "work/checked-plan-20261110/s2711/calls.sqlite3"
    missing.unlink()
    with pytest.raises(ValueError, match="Required historical dispatch ledger missing"):
        campaign.historical_counts()


def test_registered_new_history_cannot_disappear_when_arm_protocol_is_deleted(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(campaign, "ROOT", tmp_path)
    history_fixture(tmp_path)
    new = tmp_path / "work/new-main"
    arm = new / "seed-1/s271/A"
    add_history_ledger(arm, "s271", 1, "new")
    write_json(
        arm / "protocol.json",
        {"version": campaign.agent.VERSION, "case": "s271", "calibration": None},
    )
    write_json(
        new / "campaign.json",
        {
            "version": campaign.VERSION,
            "tasks": [{"case": "s271", "directory": "seed-1/s271/A"}],
        },
    )
    write_json(
        tmp_path / "work/early-study-history.json", {"version": 1, "campaigns": [str(new)]}
    )
    assert campaign.historical_counts()["counts"]["s271"] == 28
    (arm / "protocol.json").unlink()
    with pytest.raises(ValueError, match="historical arm protocol missing"):
        campaign.historical_counts()
    (new / "campaign.json").unlink()
    with pytest.raises(ValueError, match="Registered historical campaign is missing"):
        campaign.historical_counts()


def test_candidate_gate_refusal_is_not_counted_as_a_full_check(tmp_path):
    ledger = CallLedger(tmp_path / "tools.sqlite3", binding="test", limit=4)
    candidate = ledger.reserve("turn-001", {"action": {"action": "candidate"}})
    ledger.finish(
        candidate, status="success", response={"status": "generated_compile_failure"}
    )
    invalid = ledger.reserve("turn-002", {"action": {"action": "hypothesis"}})
    ledger.finish(invalid, status="success", response={"status": "invalid_tool_request"})
    ledger.reserve("turn-003", {"action": {"action": "lookup"}})
    rows = [
        {"action": "candidate", "result": {"status": "invalid_action"}},
        {"action": "candidate", "result": {"status": "generated_compile_failure"}},
        {"action": "hypothesis", "result": {"status": "invalid_tool_request"}},
    ]
    counts = campaign._dispatch_counts(tmp_path, rows)
    assert counts["candidate_attempts"] == 2
    assert counts["candidate_checks"] == 1
    assert counts["candidate_dispatches"] == 1
    assert counts["experiment_dispatches"] == 1
    assert counts["experiment_executions"] == 0
    assert counts["reference_pending"] == 1
    assert counts["reference_executions"] == 0


def finish_arm(folder, rows):
    write_json(folder / "results.json", rows)
    write_json(folder / "state.json", {"status": "finished", "seconds": 2})
    campaign.agent.old.terminal_receipt(folder)


def test_unsupported_and_compile_failed_probes_are_not_runtime_experiments(tmp_path):
    ledger = CallLedger(tmp_path / "tools.sqlite3", binding="test", limit=3)
    responses = [
        {"status": "unsupported_hypothesis", "executed": False},
        {"status": "compile_failed", "executed": False},
        {"status": "counterexample", "executed": True},
    ]
    for turn, response in enumerate(responses):
        ticket = ledger.reserve(str(turn), {"action": {"action": "hypothesis"}})
        ledger.finish(ticket, status="success", response=response)
    counts = campaign._dispatch_counts(tmp_path, [{"action": "hypothesis"}] * 3)
    assert counts["experiment_dispatches"] == 3
    assert counts["experiment_completed_responses"] == 3
    assert counts["experiment_scope_rejections"] == 1
    assert counts["experiment_compile_attempts"] == 2
    assert counts["experiment_compile_failures"] == 1
    assert counts["experiment_executions"] == 1


def test_repeated_seeds_do_not_inflate_distinct_functions_or_unfinished_pairs(
    tmp_path,
    monkeypatch,
):
    calibration, budgets = campaign_fixture(tmp_path, monkeypatch)
    output = tmp_path / "study"
    campaign.prepare(output, calibration, budgets=budgets)
    accepted = {
        "turn": 0,
        "action": "candidate",
        "request": {"code": "candidate"},
        "result": {
            "status": "accepted",
            "public_passed": True,
            "closed_passed": True,
            "substantive_simd": True,
            "semantic_certificate": True,
            "accepted": True,
            "speed": {"status": "confirmed"},
        },
    }
    for seed in campaign.SEEDS:
        finish_arm(output / f"seed-{seed}/s271/C", [accepted])
    finish_arm(output / "seed-20261111/s271/B", [])
    report = campaign.aggregate(output)
    assert report["unique_functions_across_seeds"]["all"]["C"]["accepted"] == 1
    assert report["replicated_in_all_seeds"]["controls"]["C"]["accepted"] == 1
    assert report["unique_functions_across_seeds"]["other_28"]["C"]["accepted"] == 0
    assert report["mode_resource_totals"]["C"]["accepted_replicate_runs"] == 2
    assert report["mode_resource_totals"]["C"]["unique_accepted_functions"] == 1
    assert report["by_seed"]["20261111"]["controls"]["C"]["accepted"] == 1
    first = report["comparisons"]["C_vs_B"]["20261111"]["controls"]
    second = report["comparisons"]["C_vs_B"]["20261112"]["controls"]
    assert first["paired_complete_cases"] == 1
    assert first["metrics"]["accepted"]["left_only"] == ["s271"]
    assert second["paired_complete_cases"] == 0


def test_wrong_candidate_simd_and_speed_do_not_pass_correctness_staircase():
    result = campaign._outcome(
        [
            {
                "action": "candidate",
                "result": {
                    "public_passed": False,
                    "closed_passed": False,
                    "substantive_simd": True,
                    "speed": {"status": "confirmed"},
                    "accepted": False,
                },
            }
        ]
    )
    assert result == dict.fromkeys(campaign.METRICS, False)


def test_counterexample_followup_links_actual_candidate_and_keeps_review_limit(tmp_path):
    rows = [
        {
            "turn": 0,
            "action": "hypothesis",
            "request": {"claim": "negation", "target_excerpt": "-a[i]", "kind": "simd"},
            "result": {
                "status": "counterexample",
                "reports": [
                    {
                        "counterexample": {
                            "x": ["00000000"],
                            "original": "80000000",
                            "proposed": "00000000",
                        }
                    }
                ],
            },
        },
        {
            "turn": 1,
            "action": "candidate",
            "request": {
                "evidence": [0],
                "revision": "Preserve the negative zero",
                "code": "new candidate",
            },
            "result": {"status": "pending_manual_review"},
        },
    ]
    result = campaign._experiment_audit(tmp_path, rows)[0]
    assert result["found_error"]
    assert result["counterexamples"][0]["x"] == ["00000000"]
    linked = result["subsequent_linked_candidates"][0]
    assert linked["code_sha256"] == campaign.agent.old.digest("new candidate")
    assert linked["first_full_candidate_after_experiment"]
    assert "require semantic review" in result["semantic_link_status"]
