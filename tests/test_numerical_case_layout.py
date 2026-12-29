import copy,importlib,json
from pathlib import Path

BASE=Path(__file__).resolve().parents[1]/'work/tsvc151-20261011'

def staged_module(name):
    path=BASE/'staging-v38'/f'{name}.py'
    ns={'__file__':str(path),'__name__':f'work.tsvc151-20261011._test_layout_{name}',
        '__package__':'work.tsvc151-20261011'}
    exec(compile(path.read_text(encoding='utf8'),str(path),'exec'),ns)
    return ns


def report(ids):
    return {'validation_passed':True,'sanitizers':[{'cases':[{'case_id':x,'valid':True} for x in ids]} for _ in range(2)],
        'results':[{'cases':[{'case_id':x,'valid':True} for x in ids+['original_global_'+x for x in ids]]} for _ in range(2)]}


def test_global_checks_do_not_turn_all_passing_public_tests_into_a_rejection(monkeypatch):
    gate=staged_module('public_special_gate')
    numeric=importlib.import_module('Backend.numerical_tsvc')
    ids=[f'isolated_{kind}_{array}' for kind in ('nan','posinf','neginf','negzero')
        for array in ('a','b','c','d','e','x','aa','bb','cc','tt','flat_2d_array')]
    source=Path('eval/tsvc151/sources/s1112.cpp').read_text()
    result=report(ids)
    monkeypatch.setattr(numeric,'run',lambda *a,**k:result)
    accepted=gate['audit'](source,source,'tolerance')
    assert accepted['passed'] and [len(r['cases']) for r in accepted['reports']]==[44,44,88,88]
    result['validation_passed']=False
    assert not gate['audit'](source,source,'tolerance')['passed']


def test_missing_duplicate_or_wrong_global_cases_cannot_pass_layout():
    layout=staged_module('public_special_gate')['numerical_case_layout']
    ids=['heldout_'+str(i) for i in range(256)]
    good=report(ids)
    assert layout(good,ids)
    for kind in ('missing','duplicate','wrong','missing_configuration'):
        bad=copy.deepcopy(good)
        if kind=='missing':bad['results'][0]['cases'].pop()
        elif kind=='duplicate':bad['results'][0]['cases'][-1]=bad['results'][0]['cases'][0]
        elif kind=='wrong':bad['results'][0]['cases'][-1]['case_id']='unrelated'
        else:bad['results'].pop()
        assert not layout(bad,ids)


def test_closed_qualification_accepts_256_inputs_in_both_storage_layouts(tmp_path,monkeypatch):
    gate=importlib.import_module('work.tsvc151-20261011.public_special_gate')
    layout=staged_module('public_special_gate')['numerical_case_layout']
    monkeypatch.setattr(gate,'numerical_case_layout',layout,raising=False)
    numeric=importlib.import_module('Backend.numerical_tsvc')
    ids=['heldout_'+str(i) for i in range(256)]
    result={**report(ids),'verification_matrix':{'case_ids':ids}}
    monkeypatch.setattr(numeric,'run',lambda *a,**k:copy.deepcopy(result))
    output=tmp_path/'qualification.json'
    source='eval/tsvc151/sources/s1112.cpp'
    monkeypatch.setattr('sys.argv',['qualify',source,source,str(output),'--numerical-mode','tolerance'])
    staged_module('qualify')['main']()
    accepted=json.loads(output.read_text())
    assert accepted['passed'] and accepted['cases_per_configuration']==[256,256,512,512]
    assert accepted['unique_scenarios']==256
    result['validation_passed']=False
    staged_module('qualify')['main']()
    assert not json.loads(output.read_text())['passed']
