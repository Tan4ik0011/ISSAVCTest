import json
from dataclasses import replace

import pytest

from Backend.candidate_patch import PatchRejected, validate_candidate, harness_contract
from Backend.config import Settings
from Backend.generation_client import GenerationClient, GenerationError
from Backend.session_service import SessionService
from Backend.session_store import SessionStore, SessionConflict

SOURCE = "void copy(double* __restrict a, const double* __restrict b, int n) { for(int i=0;i<n;++i) a[i]=b[i]; }"


def test_public_cost_rejects_poisoned_durations_and_stale_job(service):
    sid = ready(service)
    generate(service, sid)
    def poison(doc):
        doc['active_job'] = 'public-cost-test'
        doc['attempts'][0]['public_search_cost'] = {'generation_seconds': 10 ** 400}
    service.store.mutate(sid, poison)
    job = {'id': 'public-cost-test', 'session_id': sid}
    service._record_public_cost(job, 'generation', 2.5, usage={'prompt_tokens': 12, 'completion_tokens': True})
    service._record_public_cost(job, 'verification', 10 ** 400)
    cost = service.store.get(sid)['attempts'][0]['public_search_cost']
    assert cost['generation_seconds'] == 2.5
    assert cost['verification_seconds'] == 0
    assert cost['prompt_tokens'] == 12 and 'completion_tokens' not in cost
    with pytest.raises(ValueError):
        service._record_public_cost(job, 'qualification', 5)
    with pytest.raises(SessionConflict):
        service._record_public_cost({**job, 'id': 'stale'}, 'generation', 1)


def test_existing_vector_loads_do_not_hide_new_packed_compute(service):
    sid = ready(service)
    service.store.mutate(sid, lambda doc: doc['baseline'].update(compiler_feedback={
        'packed_data_operation_count': 4, 'packed_compute_operation_count': 0}))
    generate(service, sid)
    def native(*args, **kwargs):
        report = result()
        report['compiler_feedback'].update(packed_data_operation_count=6,
                                          packed_compute_operation_count=2)
        return report
    service.queue.generated = native
    review(service, sid)
    assert service.process_one()
    feedback = service.store.get(sid)['attempts'][0]['feedback']
    assert feedback['vectorization_decision']['eligible'] is True
    assert feedback['decision']['eligible'] is False
    assert 'new_packed_compute' in feedback['cost_diagnosis']['labels']


def test_numerical_contract_cannot_silently_use_generic_exact_runner():
    from Backend.generated_runner import run_generated_job
    from Backend.numerical_contract import contract
    with pytest.raises(ValueError, match='pinned TSVC151 adapter'):
        run_generated_job(None, SOURCE, SOURCE, numerical_contract=contract('tolerance'))


def test_family_policy_strategy_is_pinned_and_rejection_is_atomic(service):
    doc = service.create(SOURCE, 20, generation_strategy='adaptive_hybrid',
                         search_policy='contract_family_routes_v1', family_scheduler='balanced')
    assert service.process_one()
    before = service.store.get(doc['id'])
    with pytest.raises(SessionConflict, match='Семейная политика закреплена'):
        service.set_strategy(doc['id'], 'direct_simd', 'invalid-family-switch')
    assert service.store.get(doc['id']) == before
    from Backend.loop_evidence import generation_prompt
    plan = GenerationClient.prompt_data(generation_prompt(before))['GENERATION_PLAN']
    assert plan['policy'] == 'contract_family_routes_v1'


@pytest.mark.parametrize("filename,layout", [("e41_leading_vectors.cpp", "row_major"),
                                              ("e47_column_major_rows.cpp", "column_major"),
                                              ("e44_float_rows.cpp", "row_major")])
def test_matrix_contract_uses_original_ast_geometry(filename, layout):
    from pathlib import Path
    source = Path("examples", filename).read_text(encoding="utf-8")
    contract = harness_contract(source)
    assert contract["kind"] == "matrix_dot_update"
    assert contract["layout"] == layout
    assert contract["roles"]["lda"] == "lda"
    assert "exact" in contract["floating_point_policy"]


def test_multiple_integer_parameters_do_not_guess_matrix_contract():
    with pytest.raises(PatchRejected):
        harness_contract("void f(double* a,const double* b,int p,int q){for(int i=0;i<p;++i)a[i]=b[i+q];}")


def test_matrix_cases_cover_aliases_and_skip_them_for_restrict():
    from pathlib import Path
    from Backend.generated_matrix import verification_cases
    source = Path("examples/e47_column_major_rows.cpp").read_text()
    contract = harness_contract(source)
    cases = verification_cases(contract)
    numeric=[args for _,args in cases if args[0]!='empty_range']
    assert {args[6] for args in numeric} == {"0", "1", "2", "3"}
    assert {args[5] for args in numeric} >= {"0", "1", "2", "3", "4"}
    assert {args[4] for args in numeric} >= {"0", "1", "2", "3"}
    assert {args[8] for args in numeric} == {"0", "1"}
    assert all(int(args[0]) >= 4 for args in numeric if args[6] != "0")
    assert len(cases)-len(numeric)==8
    restricted = source.replace("double* matrix", "double* __restrict matrix")
    assert {args[6] for _, args in verification_cases(harness_contract(restricted)) if args[0]!='empty_range'} == {"0"}


def test_matrix_roles_and_argument_order_are_not_inferred_from_names():
    source = """void f(int stride,const double* v,double gain,int count,double* a,int begin,int end){
for(int r=0;r<count;++r){double s=0;for(int j=begin;j<end;++j){s+=a[j*stride+r]*v[j];}
s*=gain;for(int j=begin;j<end;++j){a[j*stride+r]-=s*v[j];}}}"""
    contract = harness_contract(source)
    assert contract["layout"] == "column_major"
    assert contract["roles"] == {"matrix": "a", "vector": "v", "gamma": "gain", "rows": "count",
                                 "lda": "stride", "start": "begin", "n": "end"}
    assert contract["parameter_order"][0] == "stride"


def result(gain=False):
    return {"success": True, "validation_passed": True,
            "compiler_feedback": {"packed_simd_present": True},
            "results": [{"config": c, "valid": True, "sample_count": 15,
                         "speedup": 1.3 if gain else 1.0, "speedup_ci_low": 1.2 if gain else .99,
                         "speedup_ci_high": 1.4, "speedup_cv": .02} for c in ("GCC -O3", "Clang -O3")]}


class Client:
    def __init__(self):
        self.calls = 0
        self.invalid = False
        self.preflight_error = False
    def check_context(self, prompt):
        if self.preflight_error:
            raise GenerationError("overflow")
        return 800
    def generate(self, prompt):
        self.calls += 1
        # A synthetic, substantive loop transformation for workflow tests.
        # An unused marker alone must no longer qualify as a transformation.
        code = SOURCE.replace('for(int i=0;i<n;++i) a[i]=b[i];',
            'int marker='+str(self.calls)+'; int i=0; for(;i+1<n;i+=2){a[i]=b[i];a[i+1]=b[i+1];} for(;i<n;++i)a[i]=b[i];')
        data = GenerationClient.prompt_data(prompt)
        line_count = len([line for line in ((data.get('PREVIOUS_CANDIDATE') or {}).get('candidate') or '').splitlines()
                          if not line.strip().startswith('#include')])
        response = ({"edits":[{"start_line":1,"end_line":line_count,"replacement":code}],
                     "required_headers":[],"explanation":"changed"} if data.get('TASK')=='repair_failed_candidate' else
                    {"replacement_function":code,"required_headers":[],"explanation":"changed"})
        return {"raw_response": "{broken" if self.invalid else json.dumps(response) if GenerationClient.output_format(prompt)=='automatic_line_patch_v1' else code,
                "usage": {"completion_tokens": 120}, "finish_reason": "stop"}


class Queue:
    def __init__(self):
        self.calls = []
        self.gain = False
    def generated(self, original, candidate, on_progress=None):
        self.calls.append((original, candidate))
        if on_progress:
            on_progress({"stage": "asan"})
        return result(self.gain)


@pytest.fixture
def service(tmp_path):
    settings = Settings(session_db_path=tmp_path / "sessions.sqlite3", isolate_analysis=False)
    return SessionService(settings, lambda source: {"issues": [], "metrics": []}, client=Client(), queue=Queue())


def ready(service, limit=20):
    doc = service.create(SOURCE, limit)
    assert service.process_one()
    doc = service.store.get(doc["id"])
    assert doc["status"] == "ready"
    return doc["id"]


def test_structural_rejection_clears_matching_bests_and_keeps_native_report(service):
    sid=ready(service)
    doc=generate(service,sid)
    revision=doc['attempts'][0]['revisions'][-1]
    native={'validation_passed':True,'simd_transformation_decision':{'eligible':True}}
    def checked(d):
        d['attempts'][0].update(status='checked',feedback=native,checked_revision=1)
        d.update(status='completed',best={'sha256':revision['sha256']},best_correct={'sha256':revision['sha256']})
    service.store.mutate(sid,checked)
    doc=service.review(sid,{'action':'reject_transformation','attempt':1,'revision':1,'note':'Only a temporary was renamed.'},'structural-review-test')
    assert doc['status']=='ready' and not doc['best'] and not doc['best_correct']
    assert doc['attempts'][0]['feedback']==native
    assert doc['attempts'][0]['structural_review']['candidate_sha256']==revision['sha256']
    assert len(doc['attempts'])==1 and service.client.calls==1
    doc=generate(service,sid,'retry-after-structural-review')
    assert len(doc['attempts'])==2 and service.client.calls==2
    assert 'Only a temporary was renamed.' in doc['attempts'][-1]['request_messages'][-1]['content']


@pytest.mark.parametrize("retain_verified_candidate", [False, True])
def test_reject_invalid_response_without_revision_preserves_previous_best(
    service, monkeypatch, retain_verified_candidate
):
    from fastapi.testclient import TestClient

    from Backend.app import create_app

    sid = ready(service)
    if retain_verified_candidate:
        service.queue.gain = True
        generate(service, sid)
        review(service, sid)
        service.process_one()
        review(service, sid, action="confirm", key="confirm-before-invalid")
        service.process_one()
    previous = service.store.get(sid)
    service.client.invalid = True
    invalid = generate(service, sid, key="generate-invalid-response")
    number = len(invalid["attempts"])
    assert invalid["attempts"][-1]["status"] == "invalid_response"
    assert invalid["attempts"][-1]["revisions"] == []

    monkeypatch.setattr(service, "start", lambda: None)
    api = TestClient(
        create_app(service.settings, session_service=service), raise_server_exceptions=False
    )
    payload = {"action": "reject_transformation", "attempt": number, "revision": 0,
               "request_key": "structural-reject-invalid"}
    assert api.post(f"/api/sessions/{sid}/review", json=payload).status_code == 409
    payload.update(action="reject", request_key="reject-invalid-response")
    response = api.post(f"/api/sessions/{sid}/review", json=payload)
    assert response.status_code == 202
    doc = response.json()
    assert doc["status"] == "ready"
    assert doc["attempts"][-1]["status"] == "rejected"
    assert doc["attempts"][-1]["raw_response"] == "{broken"
    assert doc["best"] == previous["best"]
    assert doc["best_correct"] == previous["best_correct"]
    assert len(doc["attempts"]) == number == service.client.calls


def generate(service, sid, key="generate-key"):
    service.generate(sid, key)
    service.process_one()
    return service.store.get(sid)


def review(service, sid, action="verify", revision=1, key="review-key", code=""):
    return service.review(sid, {"action": action, "attempt": 1, "revision": revision, "code": code}, key)


def test_manual_mode_never_executes_generated_code_before_approval(service):
    sid = ready(service)
    doc = generate(service, sid)
    assert doc["status"] == "awaiting_review"
    assert len(service.queue.calls) == 1  # baseline only
    a = doc["attempts"][0]
    assert a["prompt"] and a["raw_response"] and a["revisions"][0]["diff"]
    assert a["output_format"] == "plain_cpp_v1" and a["response_schema"] is None
    assert a["normalized_response"] == {"replacement_function": a["raw_response"],
                                        "required_headers": [], "explanation": ""}
    assert service.client.calls == 1
    review(service, sid)
    service.process_one()
    assert len(service.queue.calls) == 2
    assert service.store.get(sid)["attempts"][0]["status"] == "checked"


@pytest.mark.parametrize('candidate,status', [
    (SOURCE.replace('copy(', 'changed_signature('), 'policy_rejected'),
    (SOURCE.replace('{ for', '{ static int counter=0; for'), 'policy_rejected'),
    ('double global;\n' + SOURCE, 'invalid_response'),
])
def test_raw_cpp_cannot_bypass_signature_or_state_policy(service,candidate,status):
    sid = ready(service)
    service.client.generate = lambda prompt: {'raw_response':candidate,'usage':{},'finish_reason':'stop'}
    doc = generate(service,sid)
    assert doc['attempts'][0]['status'] == status
    assert doc['attempts'][0]['raw_response'] == candidate
    assert len(service.queue.calls) == 1  # Only the original baseline executed.


def test_sanitizer_rejection_finishes_step_and_auto_can_generate_next_candidate(service):
    sid = ready(service)
    def crash(*args, **kwargs):
        return {"success": False, "validation_passed": False, "failure_stage": "sanitizer",
                "error": "AddressSanitizer: heap-buffer-overflow in transformed::kernel"}
    service.queue.generated = crash
    generate(service, sid)
    review(service, sid)
    service.process_one()
    doc = service.store.get(sid)
    assert doc["active_job"] is None and doc["status"] == "checked"
    assert doc["attempts"][0]["feedback"]["decision"]["reason"] == "sanitizer_failed"
    service.control(sid, "auto", "auto-after-sanitizer")
    assert service.process_one()  # Generate the next candidate.
    assert service.process_one()  # Failed verification also advances auto.
    doc = service.store.get(sid)
    assert doc["active_job"] is not None and doc["status"] == "preflight"
    assert service.client.calls == 2


def test_next_generation_can_use_checked_historical_base_and_requires_fresh_check(service):
    sid = ready(service)
    generate(service, sid)
    review(service, sid)
    service.process_one()
    generate(service, sid, key="second-base-generation")
    service.review(sid, {"action": "reject", "attempt": 2, "revision": 1, "note": "Bad newer candidate"}, "reject-newer")
    service.generate(sid, "generation-from-base", base_attempt=1, note="Only fix the overlap guard")
    service.process_one()
    doc = service.store.get(sid)
    a = doc["attempts"][-1]
    payload = GenerationClient.prompt_data(a["prompt"])
    assert a["base_attempt"] == 1 and payload["base_attempt"] == 1
    assert payload["PREVIOUS_CANDIDATE"]["candidate"] == doc["attempts"][0]["revisions"][-1]["code"]
    assert payload["prompt_strategy"] == "targeted_repair_of_checked_base_v1"
    assert a["feedback"] is None and a["revisions"][-1]["approved_at"] is None
    assert len(doc["attempts"]) == 3 and service.client.calls == 3


def test_generation_base_must_exist(service):
    sid = ready(service)
    with pytest.raises(SessionConflict):
        service.generate(sid, "missing-base-generation", base_attempt=1)
    assert service.store.get(sid)["active_job"] is None


def test_model_patch_assembles_full_revision_without_inheriting_base_approval(service):
    sid = ready(service)
    generate(service, sid)
    review(service, sid)
    service.process_one()
    service.client.generate = lambda prompt: {"raw_response": json.dumps({"explanation": "change marker", "edits": [
        {"search": "marker=1", "replacement": "marker=2"}]}), "usage": {}, "finish_reason": "stop"}
    service.generate(sid, "model-patch", base_attempt=1, repair_mode="patch", note="Change marker only")
    service.process_one()
    doc = service.store.get(sid)
    a = doc["attempts"][-1]
    assert a["repair_mode"] == "patch" and a["base_attempt"] == 1
    assert a["patch_edits"][0]["replacement"] == "marker=2"
    assert "marker=2" in a["revisions"][-1]["code"]
    assert a["feedback"] is None and a["revisions"][-1]["approved_at"] is None
    assert len(service.queue.calls) == 2  # Baseline and previous approval only.


def test_model_patch_cannot_escape_execution_policy_and_keeps_exact_edits(service):
    sid = ready(service)
    generate(service, sid)
    review(service, sid, action="reject", key="reject-patch-base")
    service.client.generate = lambda prompt: {"raw_response": json.dumps({"explanation": "unsafe state", "edits": [
        {"search": "marker=1", "replacement": "marker=1; static int state=0"}]}), "usage": {}, "finish_reason": "stop"}
    service.generate(sid, "unsafe-model-patch", base_attempt=1, repair_mode="patch", note="local edit")
    service.process_one()
    a = service.store.get(sid)["attempts"][-1]
    assert a["status"] == "policy_rejected" and a["patch_edits"]
    assert a["revisions"][-1]["approved_at"] is None
    assert len(service.queue.calls) == 1


def test_reanalyze_recovers_old_session_without_spending_model_attempt(service):
    sid = ready(service)
    service.store.mutate(sid, lambda d: d.update(status="requires_harness", error="old limitation"), "old_contract")
    service.control(sid, "reanalyze", "retry-analysis-key")
    service.control(sid, "reanalyze", "retry-analysis-key")
    assert service.process_one()
    assert not service.process_one()
    doc = service.store.get(sid)
    assert doc["status"] == "ready" and doc["error"] is None
    assert not doc["attempts"] and service.client.calls == 0
    assert len(service.queue.calls) == 2


def test_reanalyze_does_not_replace_existing_attempt_qualification(service):
    sid = ready(service)
    generate(service, sid)
    with pytest.raises(SessionConflict):
        service.control(sid, "reanalyze", "retry-analysis-key")


def test_rechecking_confirmed_code_archives_qualification_and_clears_best(service):
    service.queue.gain = True
    sid = ready(service)
    generate(service, sid)
    review(service, sid)
    service.process_one()
    review(service, sid, action="confirm", key="confirm-key")
    service.process_one()
    assert service.store.get(sid)["best"] is not None
    doc = review(service, sid, key="recheck-key")
    assert doc["best"] is None and doc["superseded_best"]
    a = doc["attempts"][0]
    assert a["feedback"] is None and a["confirmation"] is None
    assert a["previous_checks"][0]["confirmation"]["validation_passed"] is True
    service.queue.gain = False
    service.process_one()
    assert service.store.get(sid)["best"] is None


def test_duplicate_requests_cannot_send_extra_model_calls(service):
    sid = ready(service)
    service.generate(sid, "same-request")
    service.generate(sid, "same-request")
    service.process_one()
    service.generate(sid, "same-request")
    assert not service.process_one()
    assert service.client.calls == 1
    with pytest.raises(SessionConflict):
        service.generate(sid, "same-request", note="different")


@pytest.mark.parametrize("status", ["duplicate", "rejected"])
def test_manual_approval_can_verify_saved_duplicate_or_rejected_code(service, status):
    sid = ready(service)
    generate(service, sid)
    service.store.mutate(sid, lambda d: d["attempts"][0].update(status=status), "test_status")
    doc = review(service, sid)
    assert doc["attempts"][0]["revisions"][0]["approved_at"] is not None
    assert service.process_one()
    assert service.store.get(sid)["attempts"][0]["status"] == "checked"
    assert service.client.calls == 1  # Rechecking spends no model requests.


@pytest.mark.parametrize("fail", [False, True])
def test_history_check_targets_selected_attempt_and_does_not_advance_auto(service, fail):
    sid = ready(service)
    generate(service, sid)
    review(service, sid)
    service.process_one()
    generate(service, sid, key="second-generation")
    service.store.mutate(sid, lambda d: d.update(mode="auto"), "test_mode")
    if fail:
        def broken_queue(*args, **kwargs):
            raise OSError("runner unavailable")
        service.queue.generated = broken_queue
    doc = review(service, sid, key="history-check")
    assert doc["mode"] == "step"
    assert service.process_one()
    doc = service.store.get(sid)
    assert doc["attempts"][0]["status"] == ("infrastructure_error" if fail else "checked")
    assert doc["attempts"][1]["status"] == "awaiting_review"
    assert service.client.calls == 2
    assert not service.process_one()


def test_preflight_does_not_spend_attempt_and_invalid_reply_does(service):
    sid = ready(service)
    service.client.preflight_error = True
    doc = generate(service, sid)
    assert len(doc["attempts"]) == 0 and service.client.calls == 0
    service.client.preflight_error = False
    service.client.invalid = True
    doc = generate(service, sid, "second-request")
    assert len(doc["attempts"]) == 1
    assert doc["attempts"][0]["raw_response"] == "{broken"
    assert doc["attempts"][0]["status"] == "invalid_response"


def test_auto_stops_at_twenty_even_for_invalid_responses(service):
    sid = ready(service)
    service.client.invalid = True
    service.control(sid, "auto", "start-auto")
    for _ in range(25):
        service.process_one()
    doc = service.store.get(sid)
    assert service.client.calls == 20 and len(doc["attempts"]) == 20
    assert doc["status"] == "exhausted"
    with pytest.raises(SessionConflict):
        service.generate(sid, "twenty-first")


def test_edit_is_new_unapproved_revision_and_stale_approval_rejected(service):
    sid = ready(service)
    doc = generate(service, sid)
    code = doc["attempts"][0]["revisions"][0]["code"].replace("marker=1", "marker=9")
    review(service, sid, "edit", code=code)
    a = service.store.get(sid)["attempts"][0]
    assert len(a["revisions"]) == 2 and a["revisions"][-1]["approved_at"] is None
    assert a["feedback"] is None and len(service.queue.calls) == 1
    with pytest.raises(SessionConflict):
        review(service, sid, revision=1, key="stale-review")
    review(service, sid, revision=2, key="new-review")
    service.process_one()
    assert service.store.get(sid)["attempts"][0]["checked_revision"] == 2


def test_winner_requires_fresh_confirmation(service):
    sid = ready(service)
    service.queue.gain = True
    generate(service, sid)
    review(service, sid)
    service.process_one()
    doc = service.store.get(sid)
    assert doc["status"] == "needs_confirmation" and doc["best"] is None
    review(service, sid, "confirm", key="confirm-review")
    service.process_one()
    doc = service.store.get(sid)
    assert doc["status"] == "completed" and doc["best"]["sha256"] == doc["attempts"][0]["revisions"][0]["sha256"]
    assert len(service.queue.calls) == 3


def test_failed_confirmation_cannot_export_best(service):
    sid = ready(service)
    service.queue.gain = True
    generate(service, sid)
    review(service, sid)
    service.process_one()
    service.queue.gain = False
    review(service, sid, "confirm", key="confirm-failure")
    service.process_one()
    assert service.store.get(sid)["best"] is None


def test_correctness_objective_stops_on_checked_loop_change_and_recheck_clears_export(service):
    changed=SOURCE.replace('for(int i=0;i<n;++i) a[i]=b[i];',
        'int i=0;for(;i<n-1;i+=2){a[i]=b[i];a[i+1]=b[i+1];}for(;i<n;++i)a[i]=b[i];')
    service.client.generate=lambda prompt:{'raw_response':changed,'usage':{},'finish_reason':'stop'}
    sid=service.create(SOURCE,20,success_objective='correct_transformation')['id']
    assert service.process_one()
    service.control(sid,'auto','correctness-objective')
    assert service.process_one() and service.process_one()
    doc=service.store.get(sid)
    assert doc['status']=='completed' and doc['mode']=='step' and not doc['best']
    assert doc['best_correct']['code']==changed and len(doc['attempts'])==1
    doc=review(service,sid,key='correctness-recheck')
    assert doc['best_correct'] is None and doc['superseded_correct']


def test_vectorization_objective_does_not_stop_on_scalar_loop_change(service):
    changed=SOURCE.replace('for(int i=0;i<n;++i) a[i]=b[i];',
        'int i=0;for(;i<n-1;i+=2){a[i]=b[i];a[i+1]=b[i+1];}for(;i<n;++i)a[i]=b[i];')
    service.client.generate=lambda prompt:{'raw_response':changed,'usage':{},'finish_reason':'stop'}
    sid=service.create(SOURCE,3,success_objective='vectorized_transformation')['id']
    assert service.process_one()
    service.control(sid,'auto','vector-objective')
    assert service.process_one() and service.process_one()
    doc=service.store.get(sid)
    assert doc['status']!='completed' and doc['mode']=='auto' and doc['active_job']
    assert not doc['attempts'][0]['feedback']['vectorization_decision']['eligible']
    assert doc['best_correct'] and not doc['best']


def test_pause_prevents_queued_model_request(service):
    sid = ready(service)
    service.generate(sid, "queued-generation")
    service.control(sid, "pause", "pause-session")
    service.process_one()
    assert service.client.calls == 0
    assert service.store.get(sid)["status"] == "paused"
    service.control(sid, "resume", "resume-session")
    assert service.store.get(sid)["status"] == "ready"


@pytest.mark.parametrize("control_action", ["pause", "stop"])
@pytest.mark.parametrize("review_action", ["verify", "confirm"])
def test_cancelled_queued_verification_can_be_retried_after_resume(
    service, control_action, review_action
):
    sid = ready(service)
    service.queue.gain = True
    generate(service, sid)
    review(service, sid)
    service.process_one()
    review(service, sid, action="confirm", key="confirm-retained-best")
    service.process_one()
    retained = service.store.get(sid)

    generate(service, sid, key="generate-second-candidate")
    payload = {"action": "verify", "attempt": 2, "revision": 1}
    service.review(sid, payload, "queue-second-verification")
    if review_action == "confirm":
        service.process_one()
        payload["action"] = "confirm"
        service.review(sid, payload, "queue-second-confirmation")
    pending = service.store.get(sid)
    queue_calls = len(service.queue.calls)
    model_calls = service.client.calls
    service.control(sid, control_action, "cancel-pending-verification")
    assert service.process_one()
    cancelled = service.store.get(sid)
    assert cancelled["status"] == ("paused" if control_action == "pause" else "stopped")
    assert cancelled["active_job"] is None
    assert cancelled["attempts"][-1]["status"] == "interrupted"
    assert cancelled["attempts"][-1]["feedback"] == pending["attempts"][-1]["feedback"]
    assert cancelled["attempts"][-1]["confirmation"] is None
    assert cancelled["best"] == retained["best"]
    assert cancelled["best_correct"] == retained["best_correct"]
    assert len(service.queue.calls) == queue_calls

    resumed = service.control(sid, "resume", "resume-cancelled-verification")
    assert resumed["status"] == "interrupted" and resumed["active_job"] is None
    service.review(sid, payload, "retry-cancelled-verification")
    assert service.process_one()
    checked = service.store.get(sid)
    assert checked["attempts"][-1]["status"] == (
        "needs_confirmation" if review_action == "verify" else "confirmed"
    )
    assert checked["attempts"][-1]["checked_revision"] == 1
    assert len(service.queue.calls) == queue_calls + 1
    assert service.client.calls == model_calls


def test_cancelled_recheck_keeps_previous_qualification_archived(service):
    sid = ready(service)
    service.queue.gain = True
    generate(service, sid)
    review(service, sid)
    service.process_one()
    review(service, sid, action="confirm", key="confirm-before-recheck")
    service.process_one()
    queued = review(service, sid, key="queue-best-recheck")
    assert queued["best"] is None and queued["best_correct"] is None
    previous_checks = queued["attempts"][0]["previous_checks"]

    service.control(sid, "pause", "pause-best-recheck")
    assert service.process_one()
    resumed = service.control(sid, "resume", "resume-best-recheck")
    assert resumed["attempts"][0]["status"] == "interrupted"
    assert resumed["best"] is None and resumed["best_correct"] is None
    assert resumed["attempts"][0]["feedback"] is None
    assert resumed["attempts"][0]["confirmation"] is None
    assert resumed["attempts"][0]["previous_checks"] == previous_checks

    service.queue.gain = False
    review(service, sid, key="retry-best-recheck")
    assert service.process_one()
    checked = service.store.get(sid)
    assert checked["attempts"][0]["status"] == "checked"
    assert checked["best"] is None and checked["best_correct"] is not None
    assert service.client.calls == 1


def test_database_restores_history_without_regeneration(service):
    sid = ready(service)
    doc = generate(service, sid)
    restored = SessionStore(service.store.path)
    assert restored.get(sid)["attempts"] == doc["attempts"]
    assert len(restored.events(sid)) >= 6


def test_expired_lease_is_interrupted_not_requeued(service):
    doc = service.create(SOURCE, 20)
    job = service.store.claim("dead-worker")
    with service.store.connection() as db:
        db.execute("UPDATE jobs SET lease=0 WHERE id=?", (job["id"],))
    assert service.store.claim("new-worker") is None
    recovered = service.store.get(doc["id"])
    assert recovered["status"] == "interrupted" and recovered["active_job"] is None


@pytest.mark.parametrize("change", [
    lambda code: code.replace("int n", "int size"),
    lambda code: "int global;\n" + code,
    lambda code: code.replace("a[i]=b[i]", "a[i]=system(\"echo hi\")"),
    lambda code: "#pragma GCC optimize(\"fast-math\")\n" + code,
])
def test_candidate_policy_rejects_contract_escape(change):
    with pytest.raises(ValueError):
        validate_candidate(SOURCE, change(SOURCE))


def test_non_intrinsic_comments_do_not_trigger_state_ban():
    validate_candidate(SOURCE, SOURCE.replace("{ for", "{ /* static analysis */ for"))


def test_typed_flops_exclude_loop_header():
    from Backend.loop_evidence import loop_flops
    assert loop_flops(SOURCE)[1]["value"] == 0
    daxpy = SOURCE.replace("a[i]=b[i]", "a[i]+=2.0*b[i]")
    assert loop_flops(daxpy)[1]["value"] == 2


def test_branched_flops_are_unknown():
    from Backend.loop_evidence import loop_flops
    branched = SOURCE.replace("a[i]=b[i];", "{if(b[i]>0)a[i]=b[i]+2.0;else a[i]=b[i];}")
    assert loop_flops(branched)[1]["value"] is None


def test_auto_time_budget_prevents_next_request(service):
    sid = ready(service)
    service.store.mutate(sid, lambda d: d.update(work_seconds=3600))
    doc = service.control(sid, "auto", "budget-control")
    assert doc["status"] == "time_budget_exhausted"
    assert not service.process_one() and service.client.calls == 0


def repeated_client(service):
    original = service.client.generate
    def repeat(prompt):
        reply = original(prompt)
        if GenerationClient.output_format(prompt) == 'automatic_line_patch_v1':
            payload = json.loads(reply['raw_response'])
            payload['edits'][0]['replacement'] = payload['edits'][0]['replacement'].replace(f'marker={service.client.calls}', 'marker=1')
            reply['raw_response'] = json.dumps(payload)
        else:
            reply['raw_response'] = reply['raw_response'].replace(f'marker={service.client.calls}', 'marker=1')
        return reply
    service.client.generate = repeat


@pytest.mark.parametrize('profile', ['standard','code_counterexample','metrics_counterexample','adaptive_metrics_counterexample'])
def test_auto_duplicate_uses_available_budget_with_immutable_feedback(service,profile):
    sid = ready(service,limit=5)
    service.store.mutate(sid,lambda d:d.update(evidence_profile=profile,study_seed=None if profile=='standard' else 1001))
    repeated_client(service)
    old_queue = service.queue.generated
    def mismatch(*args,**kwargs):
        old_queue(*args,**kwargs)
        return {'validation_passed':False,'failure_stage':'sanitizer_correctness',
                'sanitizers':[{'config':'ASan','valid':False,'cases':[{'case_id':'example','valid':False,
                     'counterexample':{'first_expected':'1','first_actual':'2'}}]}], 'results':[]}
    service.queue.generated = mismatch
    service.control(sid,'auto','auto-repeat')
    for _ in range(10):
        if not service.process_one(): break
    doc = service.store.get(sid)
    assert service.client.calls == 5 and len(doc['attempts']) == 5
    assert doc['status'] == 'duplicate' and doc['mode'] == 'step' and doc['active_job'] is None
    assert [a['restart_from_source'] for a in doc['attempts']] == [False,False,True,True,True]
    last = GenerationClient.prompt_data(doc['attempts'][-1]['prompt'])
    assert last['SOURCE'] == SOURCE and last['PREVIOUS_CANDIDATE']['candidate'] is None
    assert last['RESTART']['failures'][0]['feedback']['failure_stage'] == 'sanitizer_correctness'
    assert 'first_expected' in json.dumps(last)
    assert len(service.queue.calls) == 2  # Baseline + one distinct candidate; mocks only.
    assert doc['attempts'][0]['feedback']['sanitizers'][0]['cases'][0]['case_id'] == 'example'
    assert doc['attempts'][1]['revisions'][-1]['code']==doc['attempts'][2]['revisions'][-1]['code']
    assert not service.process_one()


@pytest.mark.parametrize('change',['budget','legacy'])
def test_duplicate_restart_never_extends_budget_or_changes_legacy_policy(service,change):
    sid = ready(service,limit=2 if change=='budget' else 5)
    if change == 'legacy':
        service.store.mutate(sid,lambda d:d.pop('generation_policy'))
    repeated_client(service)
    service.control(sid,'auto','auto-bounded')
    for _ in range(5):
        if not service.process_one(): break
    doc = service.store.get(sid)
    assert service.client.calls == 2 and len(doc['attempts']) == 2
    assert doc['mode'] == 'step' and not any(a['restart_from_source'] for a in doc['attempts'])


def test_pause_cancels_queued_restart_before_any_model_request(service):
    sid = ready(service,limit=5)
    repeated_client(service)
    service.control(sid,'auto','auto-before-pause')
    for _ in range(3): assert service.process_one()  # first code, check, no-op repair
    assert service.store.get(sid)['active_job'] is not None
    service.control(sid,'pause','pause-restart')
    assert service.process_one() and not service.process_one()
    doc = service.store.get(sid)
    assert doc['status'] == 'paused' and service.client.calls == 2
    assert len(doc['attempts']) == 2 and not any(a['restart_from_source'] for a in doc['attempts'])


def test_header_only_repeat_is_not_executed_and_repair_messages_are_persisted(service):
    sid = ready(service)
    generate(service,sid)
    review(service,sid)
    service.process_one()
    first = service.store.get(sid)['attempts'][0]
    fixed_reply = '#include <cstdint>\n' + first['raw_response']
    service.client.generate = lambda prompt: {'raw_response':fixed_reply,'usage':{},'finish_reason':'stop'}
    doc = generate(service,sid,key='header-only-repeat')
    repeat=doc['attempts'][-1]
    assert repeat['status']=='duplicate' and repeat['duplicate_match']['identity']=='function_tokens_v1'
    assert repeat['revisions'][-1]['sha256']!=first['revisions'][-1]['sha256']
    assert repeat['revisions'][-1]['function_sha256']==first['revisions'][-1]['function_sha256']
    assert len(service.queue.calls)==2


def test_failed_candidate_uses_repair_dialogue_without_false_explanation(service):
    sid=ready(service)
    generate(service,sid)
    def mismatch(*args,**kwargs):
        return {'success':True,'validation_passed':False,'failure_stage':'sanitizer_correctness',
            'results':[{'config':'GCC','cases':[{'valid':False,'case_id':'small',
                'counterexample':{'first_expected':'1','first_actual':'2'}}]}]}
    service.queue.generated=mismatch
    review(service,sid)
    service.process_one()
    doc=generate(service,sid,key='real-repair-dialogue')
    attempt=doc['attempts'][-1]
    assert [m['role'] for m in attempt['request_messages']]==['system','user','assistant','user']
    assert attempt['request_messages'][2]['content'] == doc['attempts'][0]['revisions'][-1]['code']
    assert attempt['output_format']=='plain_cpp_v1' and attempt['response_schema'] is None
    assert 'first_expected' in attempt['request_messages'][-1]['content']


def test_step_mode_does_not_resume_a_pause(service):
    sid = ready(service)
    service.control(sid, "pause", "pause-again")
    doc = service.control(sid, "step", "step-again")
    assert doc["pause_requested"] and doc["status"] == "paused"


def test_create_retry_reuses_session_without_resetting_budget(service):
    first = service.create(SOURCE, 20, "create-request")
    service.process_one()
    service.store.mutate(first["id"], lambda d: d.update(work_seconds=100.0))
    second = service.create(SOURCE, 20, "create-request")
    assert second["id"] == first["id"] and second["work_seconds"] == 100.0
    assert not service.process_one()
    with pytest.raises(SessionConflict):
        service.create(SOURCE, 19, "create-request")


def test_concurrent_requests_leave_one_active_job(service):
    from concurrent.futures import ThreadPoolExecutor
    sid = ready(service)
    def submit(key):
        try:
            service.generate(sid, key)
            return "queued"
        except SessionConflict:
            return "conflict"
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(submit, ("race-first", "race-second")))
    assert sorted(outcomes) == ["conflict", "queued"]
    service.process_one()
    assert service.client.calls == 1


def test_pause_during_model_reply_saves_code_but_cannot_auto_execute(service):
    sid = ready(service)
    original_generate = service.client.generate
    def paused_reply(prompt):
        service.control(sid, "pause", "pause-during-reply")
        return original_generate(prompt)
    service.client.generate = paused_reply
    service.control(sid, "auto", "auto-during-reply")
    service.process_one()
    doc = service.store.get(sid)
    assert doc["status"] == "paused" and doc["attempts"][0]["revisions"]
    assert len(service.queue.calls) == 1 and not service.process_one()


def test_session_api_validates_budget_and_stale_revision(service, monkeypatch):
    from fastapi.testclient import TestClient
    from Backend.app import create_app
    monkeypatch.setattr(service, "start", lambda: None)
    api = TestClient(create_app(service.settings, session_service=service))
    assert api.post("/api/sessions", json={"code": SOURCE, "max_attempts": 101}).status_code == 422
    response = api.post("/api/sessions", json={"code": SOURCE, "max_attempts": 2, "request_key": "api-create-key"})
    assert response.status_code == 202
    sid = response.json()["id"]
    service.process_one()
    assert api.get(f"/api/sessions/{sid}").json()["status"] == "ready"
    assert len(api.get("/api/sessions").json()) == 1
    assert api.post(f"/api/sessions/{sid}/attempts", json={"request_key": "api-generate"}).status_code == 202
    service.process_one()
    code = service.store.get(sid)["attempts"][0]["revisions"][0]["code"].replace("marker=1", "marker=7")
    assert api.post(f"/api/sessions/{sid}/review", json={"action": "edit", "attempt": 1, "revision": 1,
        "code": code, "request_key": "api-edit-key"}).status_code == 202
    assert api.post(f"/api/sessions/{sid}/review", json={"action": "verify", "attempt": 1, "revision": 1,
        "request_key": "api-stale-key"}).status_code == 409
    assert api.get(f"/api/sessions/{sid}/export").headers["content-disposition"].endswith('.json"')


def test_budget_raise_preserves_history_pause_and_creation_identity(service):
    sid=ready(service,limit=20)
    generate(service,sid)
    before=service.store.get(sid)
    service.store.mutate(sid,lambda d:d.update(pause_requested=True,status='paused'),'test_pause')
    doc=service.set_budget(sid,100,'raise-budget-to-100')
    assert doc['max_attempts']==100 and doc['attempts']==before['attempts']
    assert doc['status']=='paused' and doc['pause_requested'] is True
    assert len(doc['budget_history'])==1 and doc['budget_history'][0]['spent']==1
    assert service.set_budget(sid,100,'raise-budget-to-100')['revision']==doc['revision']
    with pytest.raises(SessionConflict):service.set_budget(sid,101,'invalid-budget')
    with pytest.raises(SessionConflict):service.set_budget(sid,20,'decrease-budget')


def test_api_accepts_attempts_above_twenty_and_caps_one_hundred():
    from Backend.session_api import SessionInput,ReviewInput,AttemptInput
    from pydantic import ValidationError
    assert SessionInput(code=SOURCE,max_attempts=100).max_attempts==100
    assert ReviewInput(action='verify',attempt=100,revision=1,request_key='request-100').attempt==100
    assert AttemptInput(base_attempt=99,request_key='base-attempt-99').base_attempt==99
    with pytest.raises(ValidationError):SessionInput(code=SOURCE,max_attempts=101)


def test_manual_revision_can_recover_invalid_model_json(service):
    sid = ready(service)
    service.client.invalid = True
    generate(service, sid)
    code = SOURCE.replace("{ for", "{ int marker=10; for")
    review(service, sid, "edit", revision=0, key="repair-invalid", code=code)
    doc = service.store.get(sid)
    assert doc["attempts"][0]["raw_response"] == "{broken"
    assert doc["attempts"][0]["revisions"][0]["origin"] == "manual"
    assert doc["attempts"][0]["revisions"][0]["approved_at"] is None


def test_redundant_allowed_header_is_moved_without_editing_function():
    from Backend.candidate_patch import apply_response
    code = apply_response(SOURCE, "#include <cstdint>\n" + SOURCE, ["cstdint"])
    assert code == "#include <cstdint>\n" + SOURCE
    with pytest.raises(PatchRejected):
        apply_response(SOURCE, "#include <unistd.h>\n" + SOURCE, [])
