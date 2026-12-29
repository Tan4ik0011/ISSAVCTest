"""Offline pilot reports distinguish attempts, gates, proof and timing evidence."""

import hashlib
import json

import pytest

from Backend.numerical_contract import contract
from Backend.tsvc_context import ROOT, catalog
from eval.tsvc151 import pilot_report


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def sha(value):
    return hashlib.sha256(value.encode()).hexdigest()


@pytest.fixture
def pilot(tmp_path):
    entries = catalog()["cases"]
    selected = [
        next(case for case in entries if case["id"] == name) for name in ("va", "s311")
    ]
    identity = {"flags": ["-O3", "-mavx2", "-std=c++17", "-ffp-contract=off"]}
    baseline_sha = pilot_report._digest(identity)
    protocol = {
        "protocol": "test-strict-pilot",
        "implementation_sha256": "implementation",
        "gate_sha256": {"gate.py": "frozen-gate"},
        "numerical_mode": "strict",
        "baseline_identity_sha256": baseline_sha,
        "maximum_requests": 6,
        "per_function_limit": 3,
        "cases": [
            {
                "case": case["id"],
                "source": case["source"],
                "source_sha256": case["source_sha256"],
                "tier": "test",
                "goals": [{"id": "goal"}],
            }
            for case in selected
        ],
    }
    protocol["sha256"] = pilot_report._digest(protocol)
    state = {
        "protocol_sha256": protocol["sha256"],
        "status": "running",
        "model_request_ledger": [{"case": "va", "key": "one", "target_attempt": 1}],
        "runs": [
            {**case, "session_id": case["case"], "stages": []} for case in protocol["cases"]
        ],
    }
    baseline = {
        "identity": identity,
        "identity_sha256": baseline_sha,
        "cases": [
            {
                "case_id": case["id"],
                "source_sha256": case["source_sha256"],
                "status": "complete",
                "current_adapted_stratum": "unresolved",
            }
            for case in entries
        ],
    }
    save(tmp_path / "protocol.json", protocol)
    save(tmp_path / "state.json", state)
    save(tmp_path / "baseline/report.json", baseline)
    for case in protocol["cases"]:
        code = (ROOT / case["source"]).read_text(encoding="utf-8")
        save(
            tmp_path / "sessions" / (case["case"] + ".json"),
            {
                "id": case["case"],
                "source": code,
                "source_sha256": case["source_sha256"],
                "status": "ready",
                "attempts": [],
            },
        )
    return tmp_path, protocol, state


def add_attempt(pilot, number=1, passed=True, status="checked"):
    directory, protocol, _ = pilot
    path = directory / "sessions/va.json"
    session = json.loads(path.read_text(encoding="utf-8"))
    candidate = session["source"] + f"\n// candidate {number}\n"
    digest = sha(candidate)
    session["attempts"].append(
        {
            "number": number,
            "status": status,
            "raw_response": "model response",
            "revisions": [{"number": 1, "code": candidate, "sha256": digest}],
            "checked_revision": 1,
            "feedback": {
                "validation_passed": passed,
                "failure_stage": None if passed else "correctness",
                "simd_transformation_decision": {"eligible": passed},
                "execution_receipt": {
                    "source_sha256": session["source_sha256"],
                    "candidate_sha256": digest,
                    "implementation_sha256": protocol["implementation_sha256"],
                },
                "results": [
                    {
                        "config": "GCC -O3",
                        "valid": True,
                        "sample_count": 15,
                        "timing_protocol": "exploratory",
                        "speedup": 1.9,
                        "speedup_ci_low": 1.8,
                        "speedup_ci_high": 2.0,
                    }
                ],
            },
        }
    )
    save(path, session)
    return digest


def accepted_gates(pilot, digest):
    directory, protocol, _ = pilot
    source_sha = protocol["cases"][0]["source_sha256"]
    for kind in ("public", "closed"):
        report = {
            "source_sha256": source_sha,
            "candidate_sha256": digest,
            "passed": True,
            "PRIVATE_INPUTS": "DO_NOT_COPY_CLOSED_INPUTS",
        }
        if kind == "public":
            report.update(scenarios=44, configurations=4)
        else:
            report.update(unique_scenarios=256, cases_per_configuration=[256] * 4)
        path = directory / "gates/va" / f"{kind}-{digest}.json"
        save(path, report)
        save(
            path.with_suffix(".receipt.json"),
            {
                "source_sha256": source_sha,
                "candidate_sha256": digest,
                "implementation_sha256": protocol["implementation_sha256"],
                "gate_sha256": protocol["gate_sha256"],
                "numerical_mode": "strict",
                "result_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            },
        )
    save(
        directory / "gates/va" / f"audit-{digest}.json",
        {
            "source_sha256": source_sha,
            "candidate_sha256": digest,
            "decision": "accepted",
            "numerical_contract_sha256": contract("strict")["sha256"],
        },
    )


def test_acceptance_requires_public_closed_and_strict_structural_proof(pilot):
    digest = add_attempt(pilot)
    before = pilot_report.build_summary(pilot[0])
    assert before["summary"]["native_correct_functions"] == 1
    assert before["summary"]["accepted_correctness_and_simd"] == 0
    accepted_gates(pilot, digest)
    after = pilot_report.build_summary(pilot[0])
    assert after["summary"]["accepted_correctness_and_simd"] == 1
    assert after["cases"][0]["accepted_candidate"]["candidate_sha256"] == digest
    assert after["denominators"] == {
        "all_functions": 151,
        "pilot_functions": 2,
        "attempted_functions": 1,
    }


def test_timings_never_create_formally_confirmed_acceleration(pilot):
    digest = add_attempt(pilot)
    accepted_gates(pilot, digest)
    summary = pilot_report.build_summary(pilot[0])
    assert summary["summary"]["confirmed_accelerations"] == 0
    timing = summary["cases"][0]["attempts"][0]["preliminary_timings"][0]
    assert timing["speedup"] == 1.9
    assert timing["qualification"] == "preliminary"


def test_duplicates_invalid_responses_and_preflight_are_separate(pilot):
    directory, _, _ = pilot
    path = directory / "sessions/va.json"
    session = json.loads(path.read_text(encoding="utf-8"))
    session["attempts"] = [
        {"number": 1, "status": "duplicate", "raw_response": "response", "revisions": []},
        {"number": 2, "status": "invalid_response", "raw_response": "", "revisions": []},
        {"number": 3, "status": "generating", "raw_response": None, "revisions": []},
    ]
    save(path, session)
    other = directory / "sessions/s311.json"
    doc = json.loads(other.read_text(encoding="utf-8"))
    doc["status"] = "preflight_failed"
    save(other, doc)
    counts = pilot_report.build_summary(directory)["summary"]
    assert counts["actual_attempts"] == 3
    assert counts["responses_received"] == 2
    assert counts["attempt_statuses"]["duplicate"] == 1
    assert counts["attempt_statuses"]["invalid_response"] == 1
    assert counts["preflight_failed_functions"] == 1


def test_last_failure_does_not_erase_earlier_accepted_candidate(pilot):
    accepted = add_attempt(pilot)
    accepted_gates(pilot, accepted)
    add_attempt(pilot, number=2, passed=False)
    summary = pilot_report.build_summary(pilot[0])
    assert summary["summary"]["native_correct_functions"] == 1
    assert summary["summary"]["final_native_correct_functions"] == 0
    assert summary["cases"][0]["accepted_candidate"]["candidate_sha256"] == accepted
    assert len(summary["cases"][0]["attempts"]) == 2


def test_missing_sessions_remain_in_running_snapshot(pilot):
    (pilot[0] / "sessions/s311.json").unlink()
    summary = pilot_report.build_summary(pilot[0])
    assert summary["status"] == "running"
    assert summary["incomplete_snapshot"]
    assert len(summary["cases"]) == 2
    assert summary["cases"][1]["session_status"] == "missing"


def test_generated_reports_omit_closed_inputs_and_do_not_touch_controller(pilot, tmp_path):
    digest = add_attempt(pilot)
    accepted_gates(pilot, digest)
    state_before = (pilot[0] / "state.json").read_bytes()
    output = tmp_path / "results"
    pilot_report.write_report(pilot[0], output)
    assert (pilot[0] / "state.json").read_bytes() == state_before
    assert all(
        (output / name).is_file() for name in ("summary.json", "RESULTS.md", "cases.csv")
    )
    assert "DO_NOT_COPY_CLOSED_INPUTS" not in " ".join(
        path.read_text(encoding="utf-8") for path in output.iterdir()
    )


def test_stale_candidate_or_gate_hash_fails(pilot):
    digest = add_attempt(pilot)
    accepted_gates(pilot, digest)
    path = pilot[0] / "gates/va" / f"closed-{digest}.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    report["candidate_sha256"] = "stale"
    save(path, report)
    with pytest.raises(ValueError, match="identity|hash"):
        pilot_report.build_summary(pilot[0])


def test_memory_failure_classification_uses_native_feedback_not_model_prose(pilot):
    add_attempt(pilot, passed=False)
    path = pilot[0] / "sessions/va.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    attempt = doc["attempts"][0]
    attempt["raw_response"] = "This is correct; no memory errors"
    attempt["feedback"]["failure_stage"] = "sanitizer"
    attempt["feedback"]["execution_failure"] = {
        "kind": "out_of_bounds",
        "tool": "ASan",
        "memory_action": "read",
        "arguments": ["SECRET"],
        "raw_log": "DO_NOT_COPY_LOG",
    }
    save(path, doc)
    summary = pilot_report.build_summary(pilot[0])
    assert summary["summary"]["memory_failure_attempts"] == 1
    assert "DO_NOT_COPY_LOG" not in json.dumps(summary)


def test_controller_reservation_is_not_a_response_or_actual_attempt(pilot):
    counts = pilot_report.build_summary(pilot[0])["summary"]
    assert counts["ledger_reservations"] == 1
    assert counts["reserved_without_attempt"] == 1
    assert counts["actual_attempts"] == counts["responses_received"] == 0


def test_missing_gate_receipt_remains_pending(pilot):
    digest = add_attempt(pilot)
    accepted_gates(pilot, digest)
    (pilot[0] / "gates/va" / f"closed-{digest}.receipt.json").unlink()
    report = pilot_report.build_summary(pilot[0])
    assert report["summary"]["accepted_correctness_and_simd"] == 0
    gate = report["cases"][0]["attempts"][0]["closed_qualification"]
    assert gate["status"] == "pending_receipt"
    assert gate["passed"] is None


def test_stale_session_source_fails(pilot):
    path = pilot[0] / "sessions/va.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["source"] += "//changed"
    save(path, doc)
    with pytest.raises(ValueError, match="source"):
        pilot_report.build_summary(pilot[0])


def test_feedback_from_old_revision_cannot_qualify_current_revision(pilot):
    digest = add_attempt(pilot)
    accepted_gates(pilot, digest)
    path = pilot[0] / "sessions/va.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["attempts"][0]["checked_revision"] = 0
    save(path, doc)
    report = pilot_report.build_summary(pilot[0])
    assert report["summary"]["native_correct_functions"] == 0
    assert report["summary"]["accepted_correctness_and_simd"] == 0


def test_model_amendments_keep_actual_attempt_costs_and_outcomes_separate(pilot):
    add_attempt(pilot, passed=False)
    add_attempt(pilot, number=2, passed=True)
    path = pilot[0] / "sessions/va.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    first, second = doc["attempts"]
    first.update(
        model="autovec",
        finish_reason="length",
        output_format="plain_cpp_v1",
        usage={"prompt_tokens": 30, "completion_tokens": 15, "total_tokens": 45},
    )
    second.update(
        model="qwen",
        finish_reason="stop",
        cpp_transport="json_cpp_v1",
        usage={
            "prompt_tokens": 11,
            "completion_tokens": 7,
            "total_tokens": 18,
            "private": "DO_NOT_COPY_USAGE_DATA",
        },
    )
    save(path, doc)
    report = pilot_report.build_summary(pilot[0])
    by_model = report["summary"]["by_model"]
    assert by_model["autovec"]["actual_attempts"] == 1
    assert by_model["autovec"]["native_correct_attempts"] == 0
    assert by_model["autovec"]["usage_tokens"]["completion_tokens"] == 15
    assert by_model["qwen"]["native_correct_attempts"] == 1
    assert by_model["qwen"]["responses_received"] == 1
    assert by_model["qwen"]["usage_tokens"]["completion_tokens"] == 7
    attempt = report["cases"][0]["attempts"][1]
    assert (attempt["model"], attempt["cpp_transport"], attempt["finish_reason"]) == (
        "qwen",
        "json_cpp_v1",
        "stop",
    )
    assert "DO_NOT_COPY_USAGE_DATA" not in json.dumps(report)


def test_unknown_historical_model_is_not_inferred_from_current_protocol(pilot):
    add_attempt(pilot)
    report = pilot_report.build_summary(pilot[0])
    assert report["cases"][0]["attempts"][0]["model"] == "unknown"
    assert report["summary"]["by_model"]["unknown"]["actual_attempts"] == 1


def test_protocol_revision_and_parent_archive_are_reported(pilot):
    directory, protocol, state = pilot
    save(directory / "revision1/protocol.json", protocol)
    previous_sha = protocol["sha256"]
    updated = {key: value for key, value in protocol.items() if key != "sha256"}
    updated.update(
        revision=2,
        parent_protocol_sha256=previous_sha,
        model_alias="qwen",
        model_amendment={"requests_preserved": 1},
    )
    updated["sha256"] = pilot_report._digest(updated)
    state["protocol_sha256"] = updated["sha256"]
    save(directory / "protocol.json", updated)
    save(directory / "state.json", state)
    report = pilot_report.build_summary(directory)
    provenance = report["provenance"]
    assert provenance["protocol_revision"] == 2
    assert provenance["parent_protocol_sha256"] == previous_sha
    assert [item["protocol_sha256"] for item in provenance["amendment_chain"]] == [
        updated["sha256"],
        previous_sha,
    ]
    markdown = pilot_report._markdown(report)
    assert previous_sha in markdown and "Модели" in markdown


def independent_review(pilot, digest, **updates):
    directory, protocol, _ = pilot
    save(
        directory / "gates/va" / f"independent-review-{digest}.json",
        {
            "source_sha256": protocol["cases"][0]["source_sha256"],
            "candidate_sha256": digest,
            "implementation_sha256": protocol["implementation_sha256"],
            "numerical_contract_sha256": contract("strict")["sha256"],
            "policy": "independent_tsvc_review_v1",
            "semantic_correctness": "accepted",
            "substantive_transformation": "rejected",
            "decision": "rejected",
            "proof": "Source/public evidence only",
            "uses_private_inputs": False,
            "api_action_key": "recorded-review-key",
            **updates,
        },
    )


def test_independent_goal_rejection_overrides_automatic_acceptance(pilot):
    digest = add_attempt(pilot)
    accepted_gates(pilot, digest)
    automatic_path = pilot[0] / "gates/va" / f"audit-{digest}.json"
    automatic_bytes = automatic_path.read_bytes()
    independent_review(pilot, digest)
    report = pilot_report.build_summary(pilot[0])
    assert report["summary"]["native_correct_functions"] == 1
    assert report["summary"]["public_specials_passed_functions"] == 1
    assert report["summary"]["closed_qualification_passed_functions"] == 1
    assert report["summary"]["accepted_correctness_and_simd"] == 0
    proof = report["cases"][0]["attempts"][0]["structural_review"]
    assert proof["status"] == "rejected"
    assert proof["semantic_correctness"] == "accepted"
    assert proof["substantive_transformation"] == "rejected"
    assert automatic_path.read_bytes() == automatic_bytes


def test_independent_acceptance_requires_semantics_and_substantive_goal(pilot):
    digest = add_attempt(pilot)
    accepted_gates(pilot, digest)
    independent_review(pilot, digest, decision="accepted", substantive_transformation=None)
    assert (
        pilot_report.build_summary(pilot[0])["summary"]["accepted_correctness_and_simd"]
        == 0
    )
    independent_review(
        pilot, digest, decision="accepted", substantive_transformation="accepted"
    )
    report = pilot_report.build_summary(pilot[0])
    assert report["summary"]["accepted_correctness_and_simd"] == 1
    assert report["cases"][0]["attempts"][0]["structural_review"]["status"] == "accepted"


@pytest.mark.parametrize(
    "field",
    [
        "source_sha256",
        "candidate_sha256",
        "implementation_sha256",
        "numerical_contract_sha256",
    ],
)
def test_independent_review_mismatched_binding_fails(pilot, field):
    digest = add_attempt(pilot)
    accepted_gates(pilot, digest)
    independent_review(pilot, digest, **{field: "stale"})
    with pytest.raises(ValueError, match="identity|contract"):
        pilot_report.build_summary(pilot[0])
