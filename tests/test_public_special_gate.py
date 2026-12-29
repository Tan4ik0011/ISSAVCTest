import importlib
import json
from pathlib import Path
import pytest
from Backend.candidate_patch import digest

gate=importlib.import_module('work.tsvc151-20261011.public_special_gate')


def test_public_failure_note_contains_replay_facts_and_no_hidden_data():
    report={'heldout_secret':'SECRET_NOT_ALLOWED','reports':[{'config':'Clang -O3','cases':[{
        'valid':False,'case_id':'isolated_nan_d','arguments':['280','3','101','9','2'],
        'counterexample':{'first_buffer':'a','first_index':'3','first_expected':'4','first_actual':'2'}}]}]}
    text=gate.rejection_note(report)
    assert 'PUBLIC' in text and 'isolated_nan_d' in text and 'expected=4, actual=2' in text
    assert 'SECRET_NOT_ALLOWED' not in text and 'not a closed qualification outcome' in text


def test_source_and_candidate_sha_bind_all_44_tests(monkeypatch):
    source=(Path(__file__).resolve().parents[1]/'eval/tsvc151/sources/s441.cpp').read_text(encoding='utf8')
    calls=[]
    def run(self,wrapper,config,executable,**kwargs):
        calls.append((config,kwargs))
        return {'valid':True,'cases':[{'valid':True} for _ in kwargs['run_case_ids']]}
    monkeypatch.setattr(gate.BenchmarkEngine,'_compile_and_run',run)
    result=gate.audit(source,source)
    assert result['passed'] and result['source_sha256']==result['candidate_sha256']==digest(source)
    assert len(calls)==4 and all(len(k['run_case_ids'])==44 for c,k in calls)
    assert all('-ffp-contract=off' in c.flags for c,k in calls)
    assert all(k['measure_performance'] is False for c,k in calls)


@pytest.mark.parametrize('profile,expected_module,expected_rejection',[
    ('tsvc151_v1','work.tsvc151-20261011.public_special_gate',True),
    ('tsvc1d_v1','work.confidence-v10-20261010.qualify',False)])
def test_primary_public_failure_precedes_closed_checks_and_legacy_stays_separate(tmp_path,monkeypatch,profile,expected_module,expected_rejection):
    package='work.tsvc151-20261011'
    parent=Path(__file__).resolve().parents[1]/'work/tsvc151-20261011'
    namespace={'__name__':package+'._staged_public_gate','__package__':package}
    code=parent/'staging-v34/controller/run.py'
    namespace['__file__']=str(code)
    exec(compile(code.read_text(encoding='utf8'),str(code),'exec'),namespace)
    main=namespace['main'];g=main.__globals__
    out=tmp_path/'work';out.mkdir();root=tmp_path/'project';(root/'eval/tsvc151').mkdir(parents=True)
    (root/'eval/tsvc151/catalog.json').write_text('{}');(root/'source.cpp').write_text('original')
    (root/'work').mkdir();out=root/'work'
    row={'case':'s441','source':'source.cpp','source_sha256':digest('original'),'session_id':'session',
         'finished':False,'carried_requests':0,'verification_profile':profile}
    state={'runs':[row],'cursor':{'round':2,'case_index':0,'starting_attempts':None}}
    (out/'run-state.json').write_text(json.dumps(state))
    (out/'plan.json').write_text(json.dumps({'implementation_sha256':'frozen','catalog_sha256':digest('{}')}))
    revision={'number':1,'origin':'qwen','sha256':digest('candidate'),'code':'candidate'}
    doc={'id':'session','source_sha256':digest('original'),'status':'checked',
         'attempts':[{'number':1,'status':'checked','revisions':[revision],'checked_revision':1}]}
    actions=[]
    class API:
        def request(self,path,payload=None):
            actions.append((path,payload));return doc
    g.update(OUT=out,ROOT=root,api=API(),implementation_hash=lambda:'frozen',
        wait_idle=lambda *a,**k:doc,sync_reviews=lambda *a:None,
        reconcile_user_control=lambda *a:False,eligible=lambda *a:True)
    commands=[]
    def execute(command,**kwargs):
        commands.append(command);assert command[command.index('-m')+1]==expected_module
        output=root/command[command.index('-m')+4]
        report={'source_sha256':digest('original'),'candidate_sha256':digest('candidate'),'passed':False,
            'policy':'public_independent_specials_v1','scenarios':44,'configurations':4,
            'reports':[{'config':'Clang -O3','cases':[{'valid':False,'case_id':'isolated_nan_d','counterexample':{}}]}]}
        output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(report))
    monkeypatch.setattr(g['subprocess'],'run',execute)
    main(max_visits=1)
    saved=json.loads((out/'run-state.json').read_text())['runs'][0]
    assert len(commands)==1
    assert bool(actions)==expected_rejection
    if expected_rejection:
        assert actions[0][1]['action']=='reject_transformation' and 'PUBLIC' in actions[0][1]['note']
        assert not saved['finished'] and saved['terminal_reason']=='public_specials_rejected_retry'
        assert 'qualification' not in saved
    else:assert saved['finished'] and saved['terminal_reason']=='heldout_qualification_failed'
