"""Safety of acceptance: one missing/noisy series keeps the original."""
from copy import deepcopy
import pytest
from dataclasses import asdict
from Backend.checked_gramschmidt import GSContext
from eval.measure_typed_projection import select

def evidence():
    checks=[{'context':asdict(GSContext(t,32,33,p)),'compiler':c,'mode':mode,'verified':True,'cases':22464,
        'fast_cases':0 if mode=='forced_fallback' else 1,'fallback_cases':1}
        for t in ('double','float') for p in (0,1,3) for c in ('GCC','Clang') for mode in ('optimized','asan_ubsan','forced_fallback')]
    rows=[{**asdict(GSContext(t,m,n,p)),'compiler':c,'run_index':run,'profile':profile,'scope':scope,
        'load_control':{'valid':True},'comparison':{'status':'confirmed_gain'}}
        for t in ('double','float') for m,n,p in ((256,192,3),(1024,512,1)) for c in ('GCC','Clang')
        for run in range(3) for profile in (0,1) for scope in ('whole_function','allocation_init_function_free')]
    return checks,rows

def test_complete_evidence_is_required_for_each_context():
    checks,rows=evidence()
    assert all(r['selected_variant']=='typed_columns' for r in select(checks,rows,16))
    rows.pop(0)
    selections=select(checks,rows,16)
    assert selections[0]['selected_variant']=='original'
    assert all(r['selected_variant']=='typed_columns' for r in selections[1:])

@pytest.mark.parametrize('failure',['noisy','load','compiler','sanitizer','dimensions','corruption'])
def test_bad_evidence_never_becomes_a_positive_result(failure):
    checks,rows=evidence();controls=16
    if failure=='noisy':rows[0]['comparison']['status']='unstable'
    elif failure=='load':rows[0]['load_control']['valid']=False
    elif failure=='compiler':rows[0]['compiler']='GCC_only'
    elif failure=='sanitizer':checks=[r for r in checks if r['mode']!='asan_ubsan']
    elif failure=='dimensions':checks[0]['context']['m_capacity']=1
    elif failure=='corruption':controls=15
    assert select(checks,rows,controls)[0]['selected_variant']=='original'
