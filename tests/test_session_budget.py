import json
from types import SimpleNamespace
import pytest
from Backend.session_budget import request_budget,require_request_budget
from Backend.session_store import SessionConflict,SessionNotFound


def setup_study(tmp_path,carried=2,primary_count=1,control_count=2):
    primary={'id':'p','max_attempts':20,'verification_profile':'tsvc151_v1','attempts':[{}]*primary_count}
    control={'id':'c','max_attempts':4,'verification_profile':'tsvc151_v1','attempts':[{'status':'interrupted'},{'status':'invalid_response'}][:control_count]}
    documents={'p':primary,'c':control}
    row={'case':'x','session_id':'p','carried_requests':carried,'search_request_limit':4}
    (tmp_path/'run-state.json').write_text(json.dumps({'runs':[row]}))
    (tmp_path/'ablation-state.json').write_text(json.dumps({'runs':[{'case':'x','session_id':'c','max_attempts':4}]}))
    def get(sid):
        if sid not in documents:raise SessionNotFound(sid)
        return documents[sid]
    return primary,control,documents,SimpleNamespace(get=get),row


def test_failed_control_calls_and_carried_history_limit_ui_primary(tmp_path,monkeypatch):
    primary,control,documents,store,row=setup_study(tmp_path)
    monkeypatch.setenv('TSVC_STUDY_DIR',str(tmp_path))
    budget=request_budget(primary,store)
    assert budget['lifetime_spent']==5 and budget['role_spent']==3 and budget['remaining']==1
    primary['attempts'].append({'status':'invalid_response'})
    assert request_budget(primary,store)['remaining']==0
    with pytest.raises(SessionConflict):require_request_budget(primary,store)


def test_controls_cannot_exceed_shared_twenty_even_with_arm_space(tmp_path):
    primary,control,documents,store,row=setup_study(tmp_path,carried=17)
    budget=request_budget(control,store,tmp_path)
    assert budget['role_spent']==2 and budget['role_limit']==4 and budget['lifetime_spent']==20 and budget['remaining']==0


def test_authorized_hundred_budget_counts_all_existing_requests(tmp_path):
    p,c,docs,store,row=setup_study(tmp_path,carried=2,primary_count=94,control_count=2)
    p['max_attempts']=100
    row.update(lifetime_request_limit=100,search_request_limit=98)
    (tmp_path/'run-state.json').write_text(json.dumps({'runs':[row]}))
    budget=request_budget(p,store,tmp_path)
    assert budget['lifetime_spent']==98 and budget['lifetime_limit']==100 and budget['remaining']==2
    p['attempts'] += [{'status':'invalid_response'},{'status':'duplicate'}]
    assert request_budget(p,store,tmp_path)['remaining']==0
    assert request_budget(c,store,tmp_path)['remaining']==0


def test_worker_reservation_uses_own_transaction_snapshot(tmp_path):
    primary,control,documents,store,row=setup_study(tmp_path)
    latest={**primary,'attempts':[{},{}]}
    assert request_budget(latest,store,tmp_path)['remaining']==0


def test_missing_history_is_not_zero_cost(tmp_path):
    primary,control,documents,store,row=setup_study(tmp_path)
    del documents['c']
    assert request_budget(primary,store,tmp_path)['reason']=='budget_history_unavailable'
    (tmp_path/'run-state.json').write_text('{broken')
    assert request_budget(primary,store,tmp_path)['remaining']==0


def test_lost_control_file_uses_saved_identities(tmp_path):
    primary,control,documents,store,row=setup_study(tmp_path)
    row['ablation_sessions']=[{'session_id':'c','profile':'code_counterexample'}]
    (tmp_path/'run-state.json').write_text(json.dumps({'runs':[row]}))
    (tmp_path/'ablation-state.json').unlink()
    assert request_budget(primary,store,tmp_path)['lifetime_spent']==5
    assert request_budget(control,store,tmp_path)['lifetime_spent']==5


def test_duplicate_control_identity_blocks_query(tmp_path):
    primary,control,documents,store,row=setup_study(tmp_path)
    (tmp_path/'ablation-state.json').write_text(json.dumps({'runs':[{'case':'x','session_id':'c','max_attempts':4}]*2}))
    assert request_budget(primary,store,tmp_path)['remaining']==0


def test_unregistered_workbench_session_keeps_its_own_limit(tmp_path):
    primary,control,documents,store,row=setup_study(tmp_path)
    personal={'id':'other','max_attempts':3,'verification_profile':'standard','attempts':[{}]}
    assert request_budget(personal,store,tmp_path)['remaining']==2


def test_queued_worker_cannot_send_a_model_request_after_budget_changes(tmp_path,monkeypatch):
    from Backend.session_service import SessionService
    primary,control,documents,store,row=setup_study(tmp_path,primary_count=2)
    monkeypatch.setenv('TSVC_STUDY_DIR',str(tmp_path))
    service=object.__new__(SessionService);service.store=store
    def forbidden(*args,**kwargs):raise AssertionError('No model API call is permitted')
    service.client=SimpleNamespace(check_context=forbidden,generate=forbidden)
    service._change=lambda job,change,*args:change(primary)
    service._generate({'payload':{}},primary)
    assert primary['status']=='exhausted' and primary['mode']=='step'
    assert len(primary['attempts'])==2


def test_generate_api_rejects_shared_limit_before_enqueueing_model_work(tmp_path,monkeypatch):
    from Backend.session_service import SessionService
    from Backend.session_store import SessionStore
    store=SessionStore(tmp_path/'sessions.sqlite')
    doc=store.create('void f(float*a,int n){for(int i=0;i<n;++i)a[i]+=1;}',20)
    job=store.claim('budget-test');store.finish(job['id'],'budget-test')
    store.mutate(doc['id'],lambda d:d['attempts'].append({'status':'invalid_response'}),'test_history')
    (tmp_path/'run-state.json').write_text(json.dumps({'runs':[{'case':'x','session_id':doc['id'],'search_request_limit':1}]}))
    monkeypatch.setenv('TSVC_STUDY_DIR',str(tmp_path))
    store.mutate(doc['id'],lambda d:d.update(verification_profile='tsvc151_v1'),'test_profile')
    service=SessionService(SimpleNamespace(),lambda source:None,store=store,client=SimpleNamespace(),queue=SimpleNamespace())
    with pytest.raises(SessionConflict,match='общий бюджет'):
        service.generate(doc['id'],'blocked_budget_request')
    assert len(store.get(doc['id'])['attempts'])==1
