"""Replay provenance and keep the strict TSVC2 result counts disjoint."""

import json

import pytest

from Backend.atomic_json import write_json
from Backend.candidate_patch import apply_response, digest
from Backend.execution_receipt import native_origin, sha
from Backend.generated_tsvc import TIMING_PROTOCOL
from Backend.numerical_contract import contract
from Backend.tsvc_context import ROOT
from eval.tsvc151 import full_report
from eval.tsvc151.full_run import MODEL, PROTOCOL, FullRun
from eval.tsvc151.pilot_report import _Snapshot

IMPLEMENTATION = "a" * 64


@pytest.fixture
def model_attempt():
    source = (ROOT / "eval/tsvc151/sources/s254.cpp").read_text(encoding="utf-8")
    function = "float s254(int n, void* arg_info) { return 0.0f; }"
    envelope = {
        "replacement_function": function, "required_headers": [], "explanation": "",
    }
    code = apply_response(source, function, [], validate=False)
    attempt = {
        "number": 1, "model": MODEL, "finish_reason": "stop",
        "output_format": "json_cpp_v1", "cpp_transport": "json_cpp_v1",
        "raw_response": json.dumps(envelope), "normalized_response": envelope,
        "revisions": [{"number": 1, "origin": "qwen", "code": code,
                       "sha256": digest(code)}],
    }
    return source, code, attempt


def native_result(source, code, job, *, phase=1, explicit_phase=None, cv=0.01):
    job_request = {"job_id": job, "kind": "generated", "original_code": source,
                   "optimized_code": code, "verification_profile": "tsvc151_v1"}
    if explicit_phase is not None:
        job_request["measurement_phase"] = explicit_phase
    result = {
        "success": True, "validation_passed": True, "benchmark_size": 32000,
        "native_origin": native_origin(job_request, job, implementation=IMPLEMENTATION),
        "measurement_protocol": {
            "timing_protocol": TIMING_PROTOCOL, "measurement_phase": phase,
            "benchmark_storage": "original_global_arrays", "restore_outside_timer": True,
            "pairs_alternate_order": True,
        },
        "results": [{
            "config": compiler, "valid": True, "sample_count": 15, "speedup": 1.5,
            "speedup_cv": cv, "speedup_ci_low": 1.4, "speedup_ci_high": 1.6,
            "timing_protocol": TIMING_PROTOCOL,
            "benchmark_storage": "original_global_arrays",
        } for compiler in ("GCC -O3", "Clang -O3")],
    }
    receipt = {
        "version": "native_execution_v43", "job_id": job,
        "source_sha256": digest(source), "candidate_sha256": digest(code),
        "implementation_sha256": IMPLEMENTATION, "numerical_contract_sha256": None,
        "request_sha256": sha(job_request), "native_result_sha256": sha(result),
        "native_result_keys": sorted(result), "measurement_phase": explicit_phase,
        "measurement_protocol_sha256": sha(result["measurement_protocol"]),
        "completed_at": 2,
    }
    receipt["sha256"] = sha(receipt)
    return {**result, "execution_receipt": receipt}


def test_model_response_replays_exact_bytes_and_normalized_envelope(model_attempt):
    source, code, attempt = model_attempt
    protocol = {"model_alias": MODEL, "cpp_transport": "json_cpp_v1"}
    assert full_report.replay_candidate(source, attempt, protocol)["code"] == code
    attempt["normalized_response"] = {
        **attempt["normalized_response"], "explanation": "edit",
    }
    with pytest.raises(ValueError, match="response replay"):
        full_report.replay_candidate(source, attempt, protocol)


def test_sha_bound_but_manually_changed_candidate_fails_replay(model_attempt):
    source, code, attempt = model_attempt
    protocol = {"model_alias": MODEL, "cpp_transport": "json_cpp_v1"}
    edited = code.replace("return 0.0f;", "return 1.0f;")
    attempt["revisions"][0].update(code=edited, sha256=digest(edited))
    with pytest.raises(ValueError, match="response replay"):
        full_report.replay_candidate(source, attempt, protocol)


@pytest.mark.parametrize("field", ["measurement_protocol", "results", "execution_receipt"])
def test_native_evidence_digest_catches_mutation(field):
    result = native_result("source", "candidate", "job-a")
    assert full_report.native_receipt(result, "source", "candidate", IMPLEMENTATION)
    if field == "results":
        result[field][0]["speedup"] = 3.0
    elif field == "measurement_protocol":
        result[field]["measurement_phase"] = 0
    else:
        result[field]["job_id"] = "job-changed"
    with pytest.raises(ValueError, match="receipt"):
        full_report.native_receipt(result, "source", "candidate", IMPLEMENTATION)


def test_acceleration_requires_two_jobs_with_opposite_order():
    initial = native_result("source", "candidate", "job-a")
    repeat = native_result("source", "candidate", "job-b", phase=0, explicit_phase=0)
    assert full_report.speed_confirmation(initial, repeat, qualified=True)["status"] == (
        "confirmed"
    )
    assert full_report.speed_confirmation(initial, repeat, qualified=False)["status"] == (
        "not_qualified"
    )
    same_job = native_result("source", "candidate", "job-a", phase=0, explicit_phase=0)
    with pytest.raises(ValueError, match="phase|distinct"):
        full_report.speed_confirmation(initial, same_job, qualified=True)
    same_order = native_result("source", "candidate", "job-b")
    with pytest.raises(ValueError, match="phase|distinct"):
        full_report.speed_confirmation(initial, same_order, qualified=True)


def test_noisy_repeat_does_not_count_as_acceleration():
    initial = native_result("source", "candidate", "job-a")
    noisy = native_result(
        "source", "candidate", "job-b", phase=0, explicit_phase=0, cv=0.11,
    )
    outcome = full_report.speed_confirmation(initial, noisy, qualified=True)
    assert outcome["status"] == "threshold_not_met"
    assert outcome["repeat_reason"] == "unstable_cv:GCC -O3"


def test_memory_review_requires_check_and_both_gates(tmp_path):
    spec = {"case": "s293", "source_sha256": digest("source")}
    candidate = digest("candidate")
    review = {
        "policy": "independent_tsvc_memory_review_v1",
        "source_sha256": spec["source_sha256"], "candidate_sha256": candidate,
        "implementation_sha256": IMPLEMENTATION,
        "numerical_contract_sha256": contract("strict")["sha256"],
        "uses_private_inputs": False, "semantic_correctness": "accepted",
        "substantive_memory_simd": "accepted", "decision": "accepted",
        "proof": ["PRIVATE_EXAMPLE_MUST_NOT_APPEAR"],
    }
    write_json(tmp_path / "gates/s293" / f"memory-review-{candidate}.json", review)
    attempt = {"candidate_sha256": candidate, "validation_passed": True,
               "checked_current_revision": True, "native_receipt_bound": True,
               "public_specials": {"status": "passed"},
               "closed_qualification": {"status": "not_run"}}
    snapshot = _Snapshot(tmp_path)
    assert full_report.memory_review(snapshot, spec, attempt, IMPLEMENTATION)["status"] == (
        "missing_qualification"
    )
    attempt["closed_qualification"]["status"] = "passed"
    decision = full_report.memory_review(snapshot, spec, attempt, IMPLEMENTATION)
    assert decision["status"] == "accepted"
    assert "PRIVATE_EXAMPLE" not in json.dumps(decision)
    kind = full_report.classify_simd(
        spec["case"], attempt, decision, {"GCC": 0, "Clang": 0},
    )
    assert kind == "known_memory_simd"


def test_ledger_rejects_unknown_attempts_and_cap_overflow():
    row = {"case": "s254", "search_request_limit": 1}
    protocol = {"protocol": PROTOCOL, "maximum_requests": 1, "per_function_limit": 3}
    controller = object.__new__(FullRun)
    entry = {"case": "s254", "key": controller.key(row, "generate-1"), "target_attempt": 1}
    ledger = [entry]
    assert full_report.validate_ledger(protocol, [row], ledger) == {("s254", 1)}
    with pytest.raises(ValueError, match="allocation"):
        full_report.validate_ledger(protocol, [row], [{**entry, "target_attempt": 2}])
    with pytest.raises(ValueError, match="allocation"):
        full_report.validate_ledger(protocol, [row], [{**entry, "case": "s255"}])
