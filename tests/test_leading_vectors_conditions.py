from copy import deepcopy
import pytest
from Backend.leading_vectors_conditions import comparison,summarize_conditions,summarize_reuse_measurement
from Backend.leading_vectors_experiment import build_experiment_source
from Backend.checked_transformations import PlanRejected
from pathlib import Path
from tests.test_leading_vectors_experiment import SOURCE,measurement


def reports():
    factorial={'success':True,'validation_passed':True,'source_sha256':'a'*64,
               'measurements':[{'compiler':c,**measurement()} for c in ('GCC','Clang')]}
    base={k:measurement()[k] for k in ('rows','n','lda','start','matrix_offset','vector_offset')}
    reuse={'success':True,'validation_passed':True,'experiment_kind':'reuse_batches','source_sha256':'a'*64,
           'verification':[{'compiler':c,'optimized':{'verified':True},'asan_ubsan':{'verified':True}} for c in ('GCC','Clang')],
           'measurements':[]}
    for compiler in ('GCC','Clang'):
        for repeats in (1,2,4,8,16,32):
            # A deliberately nonmonotonic result: only K=4 and K=16 win.
            time=5 if repeats in (4,16) else 20
            reuse['measurements'].append({'compiler':compiler,**base,'repeats':repeats,
                'samples_us':{'N1':[10]*15,'N4':[9]*15,'M1_prepared':[time]*15,'M4_prepared':[25]*15}})
    return factorial,reuse


def test_separate_channel_estimate_never_authorizes_production_reuse():
    factorial,_=reports()
    result=summarize_conditions(factorial)
    assert result['measurements'][0]['break_even_estimates']['M4']['N4']['estimated_calls'] is not None
    assert not result['reuse_production_justified'] and result['break_even_confirmed']==[]


def test_direct_batch_requires_both_natural_variants_and_compilers_and_keeps_nonmonotonicity():
    factorial,reuse=reports()
    result=summarize_conditions(factorial,reuse)
    assert result['reuse_production_justified']
    assert result['break_even_confirmed'][0]['minimum_measured_calls']==4
    assert result['break_even_confirmed'][0]['confirmed_call_counts']==[4,16]
    for m in reuse['measurements']:
        if m['compiler']=='Clang': m['samples_us']['N4']=[1]*15
    assert not summarize_conditions(factorial,reuse)['reuse_production_justified']


@pytest.mark.parametrize('damage',['source','verification','validation','kind','duplicate'])
def test_reuse_evidence_identity_and_completeness(damage):
    factorial,reuse=reports()
    if damage=='source': reuse['source_sha256']='b'*64
    elif damage=='verification': reuse['verification'][1]['asan_ubsan']['verified']=False
    elif damage=='validation': reuse['validation_passed']=False
    elif damage=='kind': reuse['experiment_kind']='factorial'
    else: reuse['measurements'].append(deepcopy(reuse['measurements'][0]))
    with pytest.raises(ValueError): summarize_conditions(factorial,reuse)


def test_zero_short_noisy_and_incomplete_timings_do_not_confirm_gain():
    assert comparison([10]*15,[0]*15)['status']=='timer_resolution_or_invalid'
    assert comparison([10]*15,[.1]*15)['status']=='clock_limited'
    assert comparison([10]*15,list(range(1,16)))['status']=='unstable'
    assert comparison([10]*8,[5]*8)['status']=='timer_resolution_or_invalid'
    _,reuse=reports()
    m=reuse['measurements'][0]
    assert summarize_reuse_measurement(m)['samples_us']==m['samples_us']
    m['samples_us'].pop('N4')
    with pytest.raises(ValueError): summarize_reuse_measurement(m)


@pytest.mark.parametrize('example',['e43_embedded_rows.cpp','e44_float_rows.cpp'])
def test_factorial_controls_do_not_silently_accept_a_different_scope(example):
    source=(Path(__file__).resolve().parents[1]/'examples'/example).read_text()
    with pytest.raises(PlanRejected): build_experiment_source(source,reuse=True)
