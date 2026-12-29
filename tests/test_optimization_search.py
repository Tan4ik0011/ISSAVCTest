import copy
import importlib
import json
from types import SimpleNamespace
import pytest
from Backend.candidate_patch import digest
from Backend.optimization_search import (TARGET, original_confirmation, retained_acceptances,
    refresh_optimization, selection_already_checked, verified_storage_record)


def evidence(gain=False):
    code='void f(){}';sha=digest(code)
    report={'success':True,'validation_passed':True,
        'simd_transformation_decision':{'eligible':True},
        'vectorization_decision':{'eligible':False},
        'measurement_protocol':{'benchmark_storage':'original_global_arrays'},
        'results':[{'config':c,'valid':True,'sample_count':15,'speedup':2. if gain else 1.,
                    'speedup_cv':.03,'speedup_ci_low':1.5 if gain else .95} for c in ('GCC -O3','Clang -O3')]}
    attempt={'number':1,'status':'confirmed' if gain else 'checked','checked_revision':1,
        'feedback':report,'confirmation':copy.deepcopy(report) if gain else None,
        'revisions':[{'number':1,'sha256':sha,'code':code}]}
    doc={'id':'s','source_sha256':'source','status':'completed','attempts':[attempt],
         'query_budget':{'remaining':99},'verification_profile':'tsvc151_v1'}
    q={'passed':True,'code_review':'accepted','candidate_sha256':sha,'source_sha256':'source',
       'unique_scenarios':256}
    row={'search_target':TARGET,'finished':True,'terminal_reason':'accepted_after_structural_review',
         'qualification':q,'search_request_limit':100,'lifetime_request_limit':100}
    return doc,row


def test_correct_simd_without_speed_reopens_and_does_not_repeat_qualification():
    doc,row=evidence()
    refresh_optimization(row,doc)
    assert not row['finished'] and row['terminal_reason']=='accepted_without_speed_continue'
    assert len(row['accepted_candidates'])==1
    assert selection_already_checked(row,doc) and not row['optimization_confirmed']


def test_legacy_acceptance_without_terminal_label_also_reopens():
    doc,row=evidence();row['terminal_reason']=None
    refresh_optimization(row,doc)
    assert not row['finished'] and row['terminal_reason']=='accepted_without_speed_continue'


def test_two_series_and_both_compilers_end_search():
    doc,row=evidence(True);refresh_optimization(row,doc)
    assert row['finished'] and row['optimization_confirmed']
    assert row['terminal_reason']=='optimized_original_storage_confirmed'
    assert original_confirmation(doc,row['qualification'])['independent_measurements']==2


@pytest.mark.parametrize('mutate',[
    lambda d,r:d['attempts'][0].update(confirmation=None),
    lambda d,r:d['attempts'][0]['confirmation']['results'][1].update(speedup_ci_low=1.),
    lambda d,r:d['attempts'][0]['feedback']['results'][0].update(speedup_cv=.11),
    lambda d,r:d['attempts'][0]['confirmation']['results'][0].update(sample_count=14),
    lambda d,r:d['attempts'][0]['feedback']['measurement_protocol'].update(benchmark_storage='adapted'),
    lambda d,r:r['qualification'].update(code_review='pending'),
    lambda d,r:r['qualification'].update(source_sha256='another-source'),
    lambda d,r:d['attempts'][0].update(checked_revision=2),
    lambda d,r:d['attempts'][0]['revisions'][0].update(code='changed'),
    lambda d,r:d['attempts'][0].update(structural_review={'decision':'rejected','candidate_sha256':r['qualification']['candidate_sha256']}),
])
def test_incomplete_or_wrong_evidence_never_closes_as_optimized(mutate):
    doc,row=evidence(True);mutate(doc,row);refresh_optimization(row,doc)
    assert not row['optimization_confirmed'] and not original_confirmation(doc,row['qualification'])


def test_later_failure_preserves_accepted_code_and_earlier_optimization():
    doc,row=evidence(True);refresh_optimization(row,doc)
    doc['attempts'].append({'number':2,'status':'invalid_response','revisions':[]})
    row['qualification']={'passed':False,'code_review':'pending','candidate_sha256':'bad'}
    refresh_optimization(row,doc)
    assert row['optimization_confirmed'] and row['finished']
    assert retained_acceptances(row,doc)[0]['attempt']==1


def test_budget_termination_preserves_acceptance_but_final_native_candidate_gets_review():
    doc,row=evidence();refresh_optimization(row,doc)
    doc['query_budget']['remaining']=0;refresh_optimization(row,doc)
    assert row['finished'] and row['terminal_reason']=='request_budget_exhausted'
    assert row['accepted_candidates'] and not row['optimization_confirmed']
    doc,row=evidence();refresh_optimization(row,doc)
    latest=copy.deepcopy(doc['attempts'][0]);latest['number']=2
    latest['revisions'][0]['code']='void g(){}';latest['revisions'][0]['sha256']=digest('void g(){}')
    doc['attempts'].append(latest);doc['query_budget']['remaining']=0
    refresh_optimization(row,doc)
    assert not row['finished'] and not selection_already_checked(row,doc)


@pytest.mark.parametrize('reason',['paused','stopped','heldout_qualification_failed'])
def test_closed_selection_and_user_flags_are_preserved(reason):
    doc,row=evidence();row.update(terminal_reason=reason,finished=True)
    refresh_optimization(row,doc)
    assert row['finished'] and row['terminal_reason']==reason


def test_legacy_storage_requires_hashes_and_two_strict_series():
    doc,row=evidence(True);record=original_confirmation(doc,row['qualification'])
    assert verified_storage_record(doc,row['qualification'],record)
    for field in ('discovery','results'):
        bad={**record,field:[]}
        assert not verified_storage_record(doc,row['qualification'],bad)
    assert not verified_storage_record(doc,row['qualification'],{**record,'candidate_sha256':'other'})
    assert not verified_storage_record(doc,row['qualification'],{**record,'independent_measurements':1})


def test_fixed_control_review_still_closes_on_correct_simd():
    workflow=importlib.import_module('work.tsvc151-20261011.search_workflow')
    doc,row=evidence();row.pop('search_target')
    review={'decision':'accepted','source_sha256':'source','candidate_sha256':row['qualification']['candidate_sha256']}
    assert workflow.apply_review(row,review,doc)
    assert row['finished'] and row['terminal_reason']=='accepted_after_structural_review'
    assert 'accepted_candidates' not in row


def test_target_is_primary_only_and_preserves_history(service,monkeypatch):
    # Reuse the real session service with an isolated durable SQLite store.
    from Backend import session_service
    from Backend.session_store import SessionConflict
    from tests.test_generation_sessions import SOURCE
    doc=service.create(SOURCE,100,'optimization-create')
    service.store.mutate(doc['id'],lambda d:d.update(active_job=None,mode='step'),'fixture_idle')
    before=copy.deepcopy(doc['attempts'])
    monkeypatch.setattr(session_service,'request_budget',lambda d,s:{'role':'control'})
    with pytest.raises(SessionConflict):service.set_optimization_target(doc['id'],'control-denied')
    assert not service.store.get(doc['id']).get('optimization_search_target')
    monkeypatch.setattr(session_service,'request_budget',lambda d,s:{'role':'primary'})
    after=service.set_optimization_target(doc['id'],'primary-target')
    assert after['optimization_search_target']==TARGET and after['attempts']==before
    assert service.client.calls==0


# Fixture lives in another test module; importing it exposes it to pytest here.
from tests.test_generation_sessions import service


@pytest.mark.parametrize('optimization,expected',[(False,'completed'),(True,'checked')])
def test_native_simd_completion_is_only_an_intermediate_state_when_optimizing(service,optimization,expected):
    from tests.test_generation_sessions import SOURCE,result,generate,review
    sid=service.create(SOURCE,3,success_objective='simd_transformation')['id']
    assert service.process_one()
    if optimization:
        service.store.mutate(sid,lambda d:d.update(optimization_search_target=TARGET),'fixture_target')
    def checked(original,candidate,on_progress=None):
        report=result(False)
        report['compiler_feedback'].update(packed_data_operation_count=4,packed_compute_operation_count=2)
        return report
    service.queue.generated=checked
    doc=generate(service,sid)
    review(service,sid);assert service.process_one()
    doc=service.store.get(sid)
    assert doc['status']==expected and doc['best_correct'] and not doc['best']
    assert doc['attempts'][-1]['feedback']['simd_transformation_decision']['eligible']


def test_main_controller_generates_after_an_accepted_candidate_without_rechecking(tmp_path,monkeypatch):
    run=importlib.import_module('work.tsvc151-20261011.run')
    from eval.qwen_evidence_study import write,read
    root=tmp_path/'root';out=tmp_path/'study';root.mkdir();out.mkdir()
    (root/'source.cpp').write_text('source');(root/'eval/tsvc151').mkdir(parents=True)
    (root/'eval/tsvc151/catalog.json').write_text('{}')
    doc,row=evidence();row.update(case='case',session_id='s',source='source.cpp',source_sha256=digest('source'),
        carried_requests=0,primary_requests=1,finished=False,terminal_reason='accepted_without_speed_continue')
    doc.update(source_sha256=digest('source'),optimization_search_target=TARGET,max_attempts=100)
    row['qualification']['source_sha256']=doc['source_sha256'];row['accepted_candidates']=[copy.deepcopy(row['qualification'])]
    rows=[row,*[{'case':str(i),'source':'source.cpp','source_sha256':doc['source_sha256'],'finished':True} for i in range(150)]]
    write(out/'plan.json',{'implementation_sha256':'frozen','catalog_sha256':digest('{}')})
    write(out/'run-state.json',{'implementation_sha256':'frozen','runs':rows,
        'cursor':{'round':2,'case_index':0,'starting_attempts':None}})
    calls=[]
    class API:
        def request(self,route,payload=None):
            if payload:
                calls.append((route,payload))
                assert route.endswith('/attempts'),'Do not requalify/reject/confirm the old accepted body'
                doc['attempts'].append({'number':2,'status':'duplicate','feedback':{},'revisions':[]})
                doc['status']='duplicate'
            return copy.deepcopy(doc)
    monkeypatch.setattr(run,'api',API());monkeypatch.setattr(run,'OUT',out);monkeypatch.setattr(run,'ROOT',root)
    monkeypatch.setattr(run,'implementation_hash',lambda:'frozen')
    run.main(max_visits=1)
    saved=read(out/'run-state.json')
    assert len(calls)==1 and saved['runs'][0]['primary_requests']==2
    assert not saved['runs'][0]['finished'] and len(saved['runs'][0]['accepted_candidates'])==1
    assert saved['cursor']['case_index']==1


def test_dashboard_keeps_accepted_result_when_latest_body_fails(tmp_path,monkeypatch):
    from Backend import tsvc_dashboard as dashboard
    doc,row=evidence();refresh_optimization(row,doc)
    row.update(case='sample',session_id='s',carried_requests=0)
    doc['attempts'].append({'number':2,'status':'invalid_response','revisions':[]})
    doc['status']='invalid_response';doc['best_correct']={'sha256':'unqualified-body'}
    row['qualification']={'passed':False,'candidate_sha256':'bad','code_review':'pending'}
    monkeypatch.setenv('TSVC_STUDY_DIR',str(tmp_path))
    (tmp_path/'run-state.json').write_text(json.dumps({'runs':[row]}))
    case={'id':'sample','groups':[],'compiler_stratum':'compiler_simd_or_mixed','original_status':{},'original_loop_lines':[],'minimum_n':40}
    monkeypatch.setattr(dashboard,'catalog',lambda:{'cases':[case]})
    result=dashboard.study_snapshot(SimpleNamespace(store=SimpleNamespace(get=lambda sid:doc)))
    assert result['accepted']==1 and result['optimization_confirmed']==0
    assert result['cases'][0]['accepted_candidate']['attempt']==1
    assert result['cases'][0]['search_status']=='correct_simd_searching_speed'
