import copy
import importlib
from pathlib import Path
import pytest
import json

workflow = importlib.import_module('work.tsvc151-20261011.search_workflow')


@pytest.mark.parametrize('profile,module,flags', [
    ('tsvc151_v1','work.tsvc151-20261011.qualify',[]),
    ('tsvc1d_v1','work.confidence-v10-20261010.qualify',['--tight-arrays','--tsvc-domain'])])
def test_qualification_uses_the_session_adapter(profile,module,flags,tmp_path):
    command=workflow.qualification_command(tmp_path,{'source':'source.cpp','verification_profile':profile},
        tmp_path/'candidate.cpp',tmp_path/'proof.json')
    assert command[command.index('-m')+1]==module
    assert command[-len(flags):]==flags if flags else '--tsvc-domain' not in command


@pytest.mark.parametrize('used,carried,control,limit,finished', [
    (1,0,0,20,False),(4,0,0,4,True),(1,18,1,20,True),(1,0,16,4,False)])
def test_structural_rejection_reopens_only_remaining_budget(used,carried,control,limit,finished):
    row={'qualification':{'passed':True,'candidate_sha256':'candidate','code_review':'pending'},
         'finished':True,'carried_requests':carried,'ablation_requests':control,'search_request_limit':limit}
    doc={'source_sha256':'source','attempts':[{}]*used}
    review={'source_sha256':'source','candidate_sha256':'candidate','decision':'rejected'}
    assert workflow.apply_review(row,review,doc)
    assert row['finished'] is finished
    assert row['qualification']['code_review']=='rejected'


def test_review_cannot_reopen_failed_heldout_or_another_revision():
    row={'qualification':{'passed':False,'candidate_sha256':'candidate'},'finished':True}
    before=copy.deepcopy(row)
    review={'source_sha256':'source','candidate_sha256':'candidate','decision':'rejected'}
    assert not workflow.apply_review(row,review,{'source_sha256':'source'})
    assert row==before
    row['qualification']['passed']=True
    assert not workflow.apply_review(row,{**review,'candidate_sha256':'other'},{'source_sha256':'source'})


def test_rejected_native_candidate_is_not_selected_again():
    doc={'attempts':[{'structural_review':{'decision':'rejected'},
        'feedback':{'simd_transformation_decision':{'eligible':True}}}]}
    assert not workflow.eligible(doc)


def test_ui_rejection_without_review_file_reopens_and_does_not_post(tmp_path):
    row={'case':'case','session_id':'session','qualification':{'passed':True,'candidate_sha256':'candidate','code_review':'accepted'},
         'finished':True,'carried_requests':0,'search_request_limit':20}
    doc={'source_sha256':'source','status':'ready','attempts':[{'revisions':[{'sha256':'candidate'}],
        'structural_review':{'decision':'rejected','source_sha256':'source','candidate_sha256':'candidate'}}],
        'query_budget':{'remaining':19}}
    calls=[]
    class API:
        def request(self,route,payload=None):
            calls.append((route,payload));return doc
    workflow.sync_reviews([row],API(),tmp_path)
    assert row['finished'] is False and row['qualification']['code_review']=='rejected'
    assert calls==[('/api/sessions/session',None)]


def test_old_review_does_not_close_a_new_revision():
    row={'qualification':{'passed':True,'candidate_sha256':'old','code_review':'pending'},'finished':False}
    doc={'source_sha256':'source','attempts':[{'revisions':[{'sha256':'new'}]}]}
    assert not workflow.apply_review(row,{'decision':'accepted','source_sha256':'source','candidate_sha256':'old'},doc)
    assert row['finished'] is False


def test_late_rejection_is_scheduled_after_last_ordering_round():
    rows=[{'finished':True},{'finished':False}]
    assert workflow.search_pending(rows,{'round':21})
    assert not workflow.search_pending(rows,{'round':2},through_round=1)
    assert not workflow.search_pending([{'finished':True}],{'round':1})


def test_transport_retries_keep_one_mutation_key(monkeypatch):
    import urllib.error
    from eval import qwen_evidence_study as study
    keys=[]
    class Response:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def read(self):return b'{"id":"one-session"}'
    def urlopen(request,**kwargs):
        keys.append(json.loads(request.data)['request_key'])
        if len(keys)<3:raise urllib.error.URLError('response lost after admission')
        return Response()
    monkeypatch.setattr(study.urllib.request,'urlopen',urlopen)
    monkeypatch.setattr(study.time,'sleep',lambda _:None)
    assert study.API('http://test').request('/attempts',{'request_key':'one-key'})['id']=='one-session'
    assert keys==['one-key']*3


def test_unkeyed_mutation_is_never_resent(monkeypatch):
    from eval import qwen_evidence_study as study
    calls=[]
    def unavailable(*args,**kwargs):
        calls.append(1);raise TimeoutError('unknown reply')
    monkeypatch.setattr(study.urllib.request,'urlopen',unavailable)
    with pytest.raises(study.APIUnavailable):study.API('http://test').request('/attempts',{})
    assert len(calls)==1


def test_pipeline_recovers_cursor_without_resending_inflight_request(tmp_path,monkeypatch):
    pipeline=importlib.import_module('work.tsvc151-20261011.pipeline')
    monkeypatch.setattr(pipeline,'OUT',tmp_path)
    monkeypatch.setattr(pipeline.time,'sleep',lambda _:None)
    visits=[]
    def phase():
        visits.append('same durable cursor')
        if len(visits)==1:raise TimeoutError('active job remains on server')
    pipeline.supervised('test',phase)
    assert len(visits)==2
    assert json.loads((tmp_path/'controller-health.json').read_text())['status']=='ready'


@pytest.mark.parametrize('reason',['paused','stopped'])
def test_ui_resume_without_qualification_reopens_search(reason,tmp_path):
    row={'case':'case','session_id':'session','source_sha256':'source','finished':True,
         'terminal_reason':reason,'search_request_limit':100}
    document={'source_sha256':'source','status':'ready','attempts':[{}],
              'pause_requested':False,'stop_requested':False,'query_budget':{'remaining':99}}
    calls=[]
    class API:
        def request(self,route,payload=None):calls.append((route,payload));return document
    workflow.sync_reviews([row],API(),tmp_path)
    assert row['finished'] is False
    assert row['terminal_reason']=='user_resumed'
    assert calls==[('/api/sessions/session',None)]  # No auto resume command.


@pytest.mark.parametrize('terminal',['heldout_qualification_failed','accepted_after_structural_review','protocol_superseded'])
def test_pause_resume_preserves_closed_selection(terminal):
    row={'finished':True,'terminal_reason':terminal,'status':'checked'}
    document={'status':'paused','pause_requested':True,'attempts':[{}]}
    assert workflow.reconcile_user_control(row,document)
    assert row['terminal_reason']=='paused'
    assert workflow.reconcile_user_control(row,{**document,'status':'ready','pause_requested':False})
    assert row['finished'] is True and row['terminal_reason']==terminal


def test_paused_session_is_not_reopened_by_review_sync(tmp_path):
    row={'case':'case','session_id':'s','finished':True,'terminal_reason':'paused'}
    class API:
        def request(self,*args):return {'status':'pausing','pause_requested':True}
    workflow.sync_reviews([row],API(),tmp_path)
    assert row['finished'] and row['terminal_reason']=='paused'


def test_resume_cannot_authorize_a_different_source_or_exhausted_budget():
    row={'source_sha256':'source','terminal_reason':'paused','finished':True,'search_request_limit':100}
    assert not workflow.reconcile_user_control(row,{'source_sha256':'different','status':'ready'})
    assert row['finished']
    assert workflow.reconcile_user_control(row,{'source_sha256':'source','status':'ready','attempts':[{}],
                                               'query_budget':{'remaining':0}})
    assert row['finished'] and row['terminal_reason']=='request_budget_exhausted'


def test_inflight_last_slot_is_not_lost_on_resume():
    row={'terminal_reason':'paused','finished':True,'search_request_limit':1}
    doc={'status':'generating','active_job':'reserved','attempts':[{}],'query_budget':{'remaining':0}}
    workflow.reconcile_user_control(row,doc)
    assert row['finished'] is False


def test_broken_review_does_not_stop_other_reviews_and_can_be_repaired(tmp_path):
    rows=[{'case':case,'session_id':case,'finished':True,'qualification':{
        'passed':True,'candidate_sha256':'candidate','path':str(tmp_path/'native.json'),'code_review':'pending'}}
        for case in ('bad','good')]
    (tmp_path/'native.json').write_text(json.dumps({'source_sha256':'source'}))
    review={'source_sha256':'source','candidate_sha256':'candidate','decision':'accepted'}
    broken=tmp_path/'bad-attempt-1.json';broken.write_text('{')
    (tmp_path/'good-attempt-1.json').write_text(json.dumps(review))
    class API:
        def request(self,*args):return {'status':'checked','source_sha256':'source','attempts':[{'revisions':[{'sha256':'candidate'}]}]}
    workflow.sync_reviews(rows,API(),tmp_path)
    assert rows[0]['qualification']['code_review']=='pending' and rows[0]['review_infrastructure_errors']
    assert rows[1]['qualification']['code_review']=='accepted'
    broken.write_text(json.dumps(review))
    workflow.sync_reviews(rows,API(),tmp_path)
    assert rows[0]['qualification']['code_review']=='accepted' and not rows[0]['review_infrastructure_errors']


def test_missing_native_review_proof_never_accepts_or_crashes(tmp_path):
    row={'case':'case','session_id':'s','finished':True,'qualification':{'passed':True,
         'candidate_sha256':'candidate','code_review':'pending','path':str(tmp_path/'missing.json')}}
    (tmp_path/'case-attempt-1.json').write_text(json.dumps({'decision':'accepted',
        'source_sha256':'source','candidate_sha256':'candidate'}))
    class API:
        def request(self,*args):return {'source_sha256':'source','status':'checked','attempts':[{}]}
    workflow.sync_reviews([row],API(),tmp_path)
    assert row['qualification']['code_review']=='pending' and row['review_infrastructure_errors']


def test_gain_without_simd_is_rejected_once_without_an_extra_model_request():
    document={'id':'s','status':'needs_confirmation','success_objective':'simd_transformation',
        'attempts':[{'number':1,'revisions':[{'number':1,'sha256':'sha'}],
                     'feedback':{'validation_passed':True,'decision':{'eligible':True},'simd_transformation_decision':{'eligible':False}}}]}
    calls=[]
    class API:
        def request(self,route,payload):calls.append((route,payload));return {**document,'status':'ready'}
    result=workflow.release_ineligible_confirmation(document,API())
    assert result['status']=='ready'
    assert calls[0][1]['action']=='reject_transformation'
    workflow.release_ineligible_confirmation(result,API())
    assert len(calls)==1
    assert workflow.release_ineligible_confirmation({**document,'pause_requested':True},API())['pause_requested']


def test_heartbeat_updates_during_a_blocked_operation_and_stops_after_error(tmp_path,monkeypatch):
    import threading
    pipeline=importlib.import_module('work.tsvc151-20261011.pipeline')
    monkeypatch.setattr(pipeline,'OUT',tmp_path)
    monkeypatch.setattr(pipeline,'HEARTBEAT_SECONDS',0.01)
    monkeypatch.setattr(pipeline,'_phase_errors',{})
    writes=[];pulsed=threading.Event()
    original=pipeline.write
    def observed(path,document):
        original(path,document);writes.append(document)
        if len(writes)>1:pulsed.set()
    monkeypatch.setattr(pipeline,'write',observed)
    def broken():
        assert pulsed.wait(2),'Heartbeat must run while the phase is blocked'
        raise RuntimeError('native proof missing')
    assert not pipeline.supervised('search',broken)
    assert writes[0]['status']==writes[1]['status']=='running'
    assert writes[-1]['status']=='needs_attention'
    assert not any(t.name=='controller-heartbeat' for t in threading.enumerate())
    assert pipeline.supervised('controls',lambda:None)
    assert 'search' in writes[-1]['phase_errors']
    assert pipeline.supervised('search',lambda:None)
    assert not writes[-1]['phase_errors']


def test_scheduler_alternates_bounded_visits_even_after_one_phase_fails(tmp_path,monkeypatch):
    from types import SimpleNamespace
    pipeline=importlib.import_module('work.tsvc151-20261011.pipeline')
    monkeypatch.setattr(pipeline,'OUT',tmp_path)
    monkeypatch.setattr(pipeline,'_phase_errors',{})
    order=[]
    def primary(**kwargs):order.append(('primary',kwargs))
    def control(**kwargs):
        order.append(('control',kwargs))
        if len(order)==2:raise ValueError('corrupt control state')
    p=SimpleNamespace(main=primary);c=SimpleNamespace(main=control)
    assert not pipeline.cycle(p,c)
    assert pipeline.cycle(p,c)
    assert order==[('primary',{'max_visits':1}),('control',{'max_visits':1})]*2


def test_transient_phase_failures_are_bounded_and_leave_visible_status(tmp_path,monkeypatch):
    pipeline=importlib.import_module('work.tsvc151-20261011.pipeline')
    monkeypatch.setattr(pipeline,'OUT',tmp_path)
    monkeypatch.setattr(pipeline,'_phase_errors',{})
    monkeypatch.setattr(pipeline.time,'sleep',lambda _:None)
    visits=[]
    def unavailable():visits.append(1);raise TimeoutError('same reserved request')
    assert not pipeline.supervised('search',unavailable)
    health=json.loads((tmp_path/'controller-health.json').read_text())
    assert len(visits)==3 and health['status']=='needs_attention'
    assert health['phase_errors']['search']['consecutive_failures']==3


def test_actual_primary_controller_resumes_ui_pause_and_yields_after_one_visit(tmp_path,monkeypatch):
    run=importlib.import_module('work.tsvc151-20261011.run')
    from eval.qwen_evidence_study import write,read
    root=tmp_path/'root';out=tmp_path/'study';root.mkdir();out.mkdir()
    source='immutable source';(root/'source.cpp').write_text(source)
    (root/'eval/tsvc151').mkdir(parents=True)
    (root/'eval/tsvc151/catalog.json').write_text('{}')
    sha=workflow.digest(source)
    rows=[{'case':f'case{i}','source':'source.cpp','source_sha256':sha,
        'session_id':f's{i}','carried_requests':0,'finished':i>1,'primary_requests':0,
        'search_request_limit':100,'lifetime_request_limit':100,'terminal_reason':'paused' if i==0 else 'ready'}
        for i in range(151)]
    rows[0]['finished']=True
    write(out/'plan.json',{'implementation_sha256':'frozen','catalog_sha256':workflow.digest('{}')})
    write(out/'run-state.json',{'runs':rows,'cursor':{'round':2,'case_index':0,'starting_attempts':None}})
    documents={f's{i}':{'id':f's{i}','source_sha256':sha,'status':'ready','attempts':[],
                       'max_attempts':100,'query_budget':{'remaining':100}} for i in range(2)}
    reserved=[]
    class API:
        def request(self,route,payload=None):
            sid=route.split('/')[3];doc=documents[sid]
            if payload is not None:
                assert route.endswith('/attempts')
                reserved.append((sid,payload['request_key']))
                doc['attempts'].append({'status':'duplicate','feedback':{}})
                doc['status']='duplicate';doc['query_budget']['remaining']-=1
            return copy.deepcopy(doc)
    monkeypatch.setattr(run,'ROOT',root);monkeypatch.setattr(run,'OUT',out)
    monkeypatch.setattr(run,'api',API());monkeypatch.setattr(run,'implementation_hash',lambda:'frozen')
    run.main(max_visits=1)
    state=read(out/'run-state.json')
    assert state['runs'][0]['finished'] is False and state['runs'][0]['primary_requests']==1
    assert state['cursor']['case_index']==1 and len(reserved)==1
    run.main(max_visits=1)
    assert [sid for sid,key in reserved]==['s0','s1']
    assert len({key for sid,key in reserved})==2


def test_actual_control_controller_skips_paused_arm_and_yields(tmp_path,monkeypatch):
    ablation=importlib.import_module('work.tsvc151-20261011.ablation')
    from eval.qwen_evidence_study import write,read
    root=tmp_path/'root';out=tmp_path/'study';root.mkdir();out.mkdir()
    source='immutable source';(root/'source.cpp').write_text(source);sha=workflow.digest(source)
    rows=[{'case':'case','profile':p,'source':'source.cpp','source_sha256':sha,'session_id':f'c{i}',
        'finished':False,'max_attempts':3,'verification_profile':'tsvc151_v1','seed':1001,'generation_strategy':'hybrid'}
        for i,p in enumerate(('code_counterexample','metrics_counterexample'))]
    plan={'protocol':'frozen','implementation_sha256':'frozen','controller_sha256':{},
          'runtime':{},'sampling_profile':{},'generation_strategy':'hybrid','paired_model_seed':1001}
    write(out/'ablation-plan.json',plan)
    write(out/'ablation-state.json',{**plan,'runs':rows,'cursor':{'round':1,'index':0}})
    write(out/'run-state.json',{'runs':[{'case':'case','session_id':'primary','carried_requests':0,
         'primary_requests':0,'lifetime_request_limit':100}]})
    documents={sid:{'id':sid,'source_sha256':sha,'status':'ready','attempts':[],
        'query_budget':{'remaining':3},'generation_strategy':'hybrid','study_seed':1001,
        'generation_sampling_profile':{}} for sid in ('primary','c0','c1')}
    documents['c0'].update(status='paused',pause_requested=True)
    reserved=[]
    class API:
        def request(self,route,payload=None):
            sid=route.split('/')[3];doc=documents[sid]
            if 'prompt-preview' in route:
                return {'implementation_sha256':'frozen','runtime':{},'generation_parameters':{}}
            if payload:
                assert route.endswith('/attempts')
                reserved.append((sid,payload['request_key']))
                doc['attempts'].append({'status':'duplicate','feedback':{}});doc['status']='duplicate'
            return copy.deepcopy(doc)
    monkeypatch.setattr(ablation,'ROOT',root);monkeypatch.setattr(ablation,'OUT',out)
    monkeypatch.setattr(ablation,'API',lambda _:API())
    monkeypatch.setattr(ablation,'implementation_hash',lambda:'frozen')
    ablation.main(max_visits=1)
    state=read(out/'ablation-state.json')
    assert not reserved and state['runs'][0]['terminal_reason']=='paused' and state['cursor']['index']==1
    ablation.main(max_visits=1)
    assert [sid for sid,key in reserved]==['c1']
    documents['c0'].update(status='ready',pause_requested=False)
    ablation.main(max_visits=1)
    assert [sid for sid,key in reserved]==['c1','c0']
    assert not read(out/'ablation-state.json')['runs'][0]['finished']
