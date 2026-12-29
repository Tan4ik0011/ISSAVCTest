import copy
from types import SimpleNamespace
import pytest
from Backend.search_strategy import search_plan
from Backend.generation_client import GenerationClient
from Backend.session_store import SessionStore, SessionConflict
from Backend.session_service import SessionService


def session(attempts=None):
    return {'generation_strategy': 'adaptive_hybrid', 'attempts': attempts or []}


def attempt(number, route, status='duplicate', **extra):
    return {'number': number, 'status': status, 'revisions': [],
            'generation_plan': {'route': route,'policy':'adaptive_routes_v1'}, **extra}


def test_duplicate_does_not_spend_another_request_on_same_route():
    d=session([attempt(1,'source_refactor'),attempt(2,'source_refactor')])
    assert search_plan(d)['route']=='direct_simd'
    assert search_plan(d)['selection_reason']=='switch_after_unproductive_response'
    assert search_plan(d)['extra_model_calls']==0


def test_every_focus_is_explored_on_both_routes():
    d=session();pairs=set()
    for number in range(1,9):
        plan=search_plan(d);pairs.add((plan['route'],plan['exploration_focus']))
        d['attempts'].append(attempt(number,plan['route'],status='checked',generation_plan=plan))
    assert len(pairs)==8
    assert {r for r,f in pairs}=={'source_refactor','direct_simd'}


def test_three_bounded_repairs_then_explore_without_old_assistant_code():
    failure={'validation_passed':False,'failure_stage':'sanitizer_correctness'}
    bad=attempt(1,'direct_simd',status='checked',revisions=[{'code':'bad'}],feedback=failure)
    d=session([bad]);repair=search_plan(d)
    assert repair['route']=='direct_simd' and repair['repairing_attempt']==1
    d['attempts'].append(attempt(2,'direct_simd',status='checked',generation_plan=repair,
                                 revisions=[{'code':'bad'}],feedback=failure))
    for number in (3,4):
        next_repair=search_plan(d)
        assert next_repair['repair_depth']==number-1
        d['attempts'].append(attempt(number,'direct_simd',status='checked',generation_plan=next_repair, revisions=[{'code':'bad'}],feedback=failure))
    next_plan=search_plan(d)
    assert next_plan['route']=='source_refactor' and 'repairing_attempt' not in next_plan
    prompt=GenerationClient.format_prompt('',{'MODEL_INTERFACE':'cpp_dialogue_v1',
        'SOURCE':'void f(){}','TASK':'repair_failed_candidate','GENERATION_PLAN':next_plan,
        'PREVIOUS_CANDIDATE':{'candidate':'BAD_ASSISTANT_CODE','feedback':failure}})
    messages=GenerationClient.messages(prompt)
    assert len(messages)==2 and all(m['role']!='assistant' for m in messages)
    assert 'BAD_ASSISTANT_CODE' not in str(messages)


def test_policy_does_not_use_source_identity_or_heldout_results():
    d=session([attempt(1,'source_refactor')]);before=copy.deepcopy(d)
    other={**d,'source':'different arbitrary algorithm','heldout':{'secret':'SECRET'}}
    assert search_plan(d)==search_plan(other) and d==before
    assert 'SECRET' not in str(search_plan(other))


def test_fixed_hybrid_retains_its_original_routes_and_focuses():
    assert [(search_plan({'generation_strategy':'hybrid','attempts':[{}]*i})['route'],
             search_plan({'generation_strategy':'hybrid','attempts':[{}]*i})['exploration_focus'])
            for i in range(4)]==[('source_refactor','dataflow'),('source_refactor','schedule'),
                                 ('direct_simd','lane_mapping'),('direct_simd','control')]


def test_strategy_boundary_keeps_every_old_attempt_and_budget(tmp_path,monkeypatch):
    store=SessionStore(tmp_path/'sessions.sqlite');doc=store.create('void f(){}',20)
    store.mutate(doc['id'],lambda d:d.update(active_job=None,status='ready',work_seconds=100,
        attempts=[attempt(1,'source_refactor')]))
    svc=object.__new__(SessionService);svc.store=store
    monkeypatch.setattr('Backend.session_service.request_budget',lambda *args:{'role':'primary'})
    before=store.get(doc['id']);updated=svc.set_strategy(doc['id'],'adaptive_hybrid','new-route')
    assert updated['attempts']==before['attempts'] and updated['max_attempts']==20
    assert updated['work_seconds']==100 and updated['strategy_history'][0]['first_attempt']==2
    assert svc.set_strategy(doc['id'],'adaptive_hybrid','new-route')['strategy_history']==updated['strategy_history']
    with pytest.raises(SessionConflict):svc.set_strategy(doc['id'],'direct_simd','new-route')


@pytest.mark.parametrize('budget',[{'role':'control'},{'role':'session','reason':'budget_history_unavailable'}])
def test_control_and_unknown_budget_history_cannot_change_strategy(tmp_path,monkeypatch,budget):
    store=SessionStore(tmp_path/'sessions.sqlite');doc=store.create('void f(){}')
    store.mutate(doc['id'],lambda d:d.update(active_job=None))
    svc=object.__new__(SessionService);svc.store=store
    monkeypatch.setattr('Backend.session_service.request_budget',lambda *args:budget)
    with pytest.raises(SessionConflict):svc.set_strategy(doc['id'],'adaptive_hybrid','new-route')
    assert store.get(doc['id'])['generation_strategy']=='hybrid'


def test_pending_job_cannot_change_its_generation_route(tmp_path):
    store=SessionStore(tmp_path/'sessions.sqlite');doc=store.create('void f(){}')
    svc=object.__new__(SessionService);svc.store=store
    with pytest.raises(SessionConflict):svc.set_strategy(doc['id'],'adaptive_hybrid','new-route')
