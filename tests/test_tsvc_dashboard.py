"""Live control reservations count without inflating primary success rates."""
import json
from types import SimpleNamespace
from Backend import tsvc_dashboard as dashboard


def test_snapshot_exposes_controller_wait_and_finite_confidence_scope(tmp_path,monkeypatch):
    monkeypatch.setattr(dashboard,'catalog',lambda:{'cases':[]})
    monkeypatch.setenv('TSVC_STUDY_DIR',str(tmp_path))
    (tmp_path/'controller-health.json').write_text(json.dumps({'status':'infrastructure_wait','phase':'remaining_search'}))
    result=dashboard.study_snapshot(SimpleNamespace(store=SimpleNamespace(get=lambda sid:{})))
    assert result['controller']['status']=='infrastructure_wait'
    assert result['verification_scope']['kind']=='finite_tsvc_domain'
    assert result['verification_scope']['heldout_scenarios']==256
    assert 'not established' in result['verification_scope']['generalization']


def test_old_metrics_report_cannot_be_displayed_as_current_evidence(tmp_path,monkeypatch):
    monkeypatch.setattr(dashboard,'catalog',lambda:{'cases':[]})
    monkeypatch.setenv('TSVC_STUDY_DIR',str(tmp_path))
    (tmp_path/'run-state.json').write_text(json.dumps({'protocol':'new','runs':[]}))
    (tmp_path/'paired-results.json').write_text(json.dumps({'protocol':'old','status':'complete','conclusion':'old effect'}))
    result=dashboard.study_snapshot(SimpleNamespace(store=SimpleNamespace(get=lambda sid:{})))
    assert result['paired_comparison']['status']=='not_available'
    assert 'old effect' not in result['paired_comparison']['conclusion']


def test_old_and_restarted_arm_have_distinct_ui_identities(tmp_path):
    arms=[{'case':'same','profile':'code_counterexample','session_id':sid,'cohort':cohort,'max_attempts':3}
          for sid,cohort in [('old-session','v26_partial'),(None,'v27_fixed')]]
    (tmp_path/'ablation-plan.json').write_text(json.dumps({'runs':arms,'profiles':[]}))
    service=SimpleNamespace(store=SimpleNamespace(get=lambda sid:{'status':'duplicate','attempts':[]}))
    result=dashboard.ablation_snapshot(tmp_path,service)
    assert len({r['id'] for r in result['runs']})==2


def test_control_requests_are_added_once_and_unreviewed_success_is_excluded(tmp_path,monkeypatch):
    case={'id':'sample','groups':['direct_1d'],'compiler_stratum':'missed_both','original_status':{},'original_loop_lines':[],'minimum_n':40}
    monkeypatch.setattr(dashboard,'catalog',lambda:{'cases':[case]})
    monkeypatch.setenv('TSVC_STUDY_DIR',str(tmp_path))
    write=lambda name,data:(tmp_path/name).write_text(json.dumps(data),encoding='utf-8')
    write('run-state.json',{'runs':[{'case':'sample','session_id':'primary','carried_requests':2,'requests':7,'ablation_requests':3,'search_request_limit':4}]})
    arm={'case':'sample','profile':'code_counterexample','session_id':'control','max_attempts':4,'requests':3,'qualification':{'passed':True,'candidate_sha256':'candidate','code_review':'pending'}}
    write('ablation-plan.json',{'status':'reserved_not_started','profiles':['code_counterexample'],'arm_budget':4,'runs':[arm]})
    write('ablation-state.json',{'status':'running','runs':[arm]})
    documents={
        'primary':{'status':'ready','attempts':[{},{}]},
        'control':{'status':'checked','best_correct':{'sha256':'candidate'},'attempts':[{'status':'interrupted'}, {'status':'invalid_response'}, {'status':'checked','feedback':{'simd_transformation_decision':{'eligible':True}}}]},
    }
    service=SimpleNamespace(store=SimpleNamespace(get=lambda sid:documents[sid]))
    result=dashboard.study_snapshot(service)
    assert result['requests']==7 and result['primary_requests']==4
    assert result['accepted']==0 and result['new_simd']==0
    assert result['ablation']['requests']==3
    assert result['ablation']['profiles'][0]['heldout_passed']==1
    assert result['ablation']['profiles'][0]['accepted']==0
    assert result['cases'][0]['search_request_limit']==4
    arm['qualification']['code_review']='accepted'
    write('ablation-state.json',{'status':'completed','runs':[arm]})
    result=dashboard.study_snapshot(service)
    assert result['ablation']['profiles'][0]['accepted']==1
    assert result['accepted']==0
    # Lost sessions must retain their last observed request count.
    documents.clear()
    result=dashboard.study_snapshot(service)
    assert result['requests']==4+arm.get('requests',0)


def test_unstarted_controls_have_no_model_requests(tmp_path):
    (tmp_path/'ablation-plan.json').write_text(json.dumps({'status':'reserved_not_started','arm_budget':4,
        'profiles':['code_counterexample'],'runs':[{'case':'x','profile':'code_counterexample','max_attempts':4,'session_id':None}]}),encoding='utf-8')
    result=dashboard.ablation_snapshot(tmp_path,SimpleNamespace())
    assert result['requests']==0 and result['status']=='reserved_not_started'


def test_original_compiler_simd_cannot_inflate_new_vectorization(tmp_path,monkeypatch):
    cases=[{'id':name,'groups':[],'compiler_stratum':stratum,'original_status':{},'original_loop_lines':[],'minimum_n':40}
        for name,stratum in [('scalar','missed_both'),('mixed','compiler_simd_or_mixed')]]
    monkeypatch.setattr(dashboard,'catalog',lambda:{'cases':cases,'source_sha256':'pinned'})
    monkeypatch.setenv('TSVC_STUDY_DIR',str(tmp_path))
    directory=tmp_path/'original-isa';directory.mkdir()
    (directory/'results.json').write_text(json.dumps({'source_sha256':'pinned','cases':{
        name:{compiler:{'packed_compute_count':0} for compiler in ('gcc','clang')} for name in ('scalar','mixed')}}))
    (tmp_path/'run-state.json').write_text(json.dumps({'runs':[{'case':r['id'],'session_id':r['id']} for r in cases]}))
    doc={'status':'checked','attempts':[{}],'best_correct':{'sha256':'x','feedback':{'vectorization_decision':{'eligible':True}}}}
    result=dashboard.study_snapshot(SimpleNamespace(store=SimpleNamespace(get=lambda sid:doc)))
    assert result['adapted_new_simd']==2 and result['new_simd']==1
    assert not next(r for r in result['cases'] if r['id']=='mixed')['new_simd']


def test_original_slp_or_missing_audit_cannot_be_counted_as_new_simd(tmp_path,monkeypatch):
    cases=[{'id':name,'groups':[],'compiler_stratum':'missed_both','original_status':{},'original_loop_lines':[],'minimum_n':40}
        for name in ('scalar','slp','not_audited')]
    monkeypatch.setattr(dashboard,'catalog',lambda:{'cases':cases,'source_sha256':'pinned'})
    monkeypatch.setenv('TSVC_STUDY_DIR',str(tmp_path))
    (tmp_path/'run-state.json').write_text(json.dumps({'runs':[{'case':r['id'],'session_id':r['id']} for r in cases]}))
    directory=tmp_path/'original-isa';directory.mkdir()
    audit={'source_sha256':'pinned','cases':{
        'scalar':{'gcc':{'packed_compute_count':0},'clang':{'packed_compute_count':0}},
        'slp':{'gcc':{'packed_compute_count':0},'clang':{'packed_compute_count':1}}}}
    path=directory/'results.json';path.write_text(json.dumps(audit))
    doc={'status':'checked','attempts':[{}],'best_correct':{'sha256':'x','feedback':{'vectorization_decision':{'eligible':True}}}}
    service=SimpleNamespace(store=SimpleNamespace(get=lambda sid:doc))
    result=dashboard.study_snapshot(service)
    assert result['loop_missed_new_simd']==3 and result['new_simd']==1
    assert [r['id'] for r in result['cases'] if r['new_simd']]==['scalar']
    audit['source_sha256']='old_source';path.write_text(json.dumps(audit))
    assert dashboard.study_snapshot(service)['new_simd']==0


def test_storage_measurement_requires_source_and_candidate_hashes(tmp_path,monkeypatch):
    case={'id':'x','groups':[],'compiler_stratum':'compiler_simd_or_mixed','original_status':{},'original_loop_lines':[],'minimum_n':40}
    monkeypatch.setattr(dashboard,'catalog',lambda:{'cases':[case]})
    monkeypatch.setenv('TSVC_STUDY_DIR',str(tmp_path))
    q={'passed':True,'code_review':'accepted','candidate_sha256':'candidate'}
    (tmp_path/'run-state.json').write_text(json.dumps({'runs':[{'case':'x','session_id':'s','qualification':q}]}))
    directory=tmp_path/'storage-audit';directory.mkdir()
    measurement={'source_sha256':'source','candidate_sha256':'candidate','confirmed':True}
    path=directory/'results.json'
    doc={'source_sha256':'source','status':'completed','attempts':[{}],'best_correct':{'sha256':'candidate'}}
    service=SimpleNamespace(store=SimpleNamespace(get=lambda sid:doc))
    path.write_text(json.dumps({'x':measurement}))
    assert dashboard.study_snapshot(service)['original_storage_confirmed_speed']==1
    for field in ('source_sha256','candidate_sha256'):
        path.write_text(json.dumps({'x':{**measurement,field:'another_revision'}}))
        result=dashboard.study_snapshot(service)
        assert result['original_storage_confirmed_speed']==0
        assert 'original_storage_audit' not in result['cases'][0]
