from dataclasses import asdict,replace
import json
from pathlib import Path
import pytest
from Backend.checked_gramschmidt import (GSContext,ROOT,REFERENCE,TEMPLATE,discover_gramschmidt_plan,build_gramschmidt_candidate,parse_gramschmidt_plan,context_identity)
from Backend.checked_transformations import PlanRejected
from Backend.gramschmidt_runner import select_contexts

SOURCE=REFERENCE.read_text()
PROTOCOL=json.loads((ROOT/'eval/gramschmidt_protocol.json').read_text())

@pytest.mark.parametrize('dtype',['double','float'])
def test_original_full_translation_unit_is_recognized_without_adapter(dtype):
    context=GSContext(dtype,32,33,3);plan=discover_gramschmidt_plan(SOURCE,context)
    assert plan.template_id==TEMPLATE
    candidate=build_gramschmidt_candidate(SOURCE,plan,context)
    assert 'void kernel_gramschmidt' in candidate and 'int main(' in candidate
    assert 'nrm += A[i][k] * A[i][k];' in candidate
    assert 'Q[i][k] = A[i][k] / R[k][k];' in candidate
    assert '_mm256_loadu_' in candidate and 'for(;isac_gs_j<n;++isac_gs_j)' in candidate
    assert SOURCE.encode()[plan.loop_offset:plan.end_offset].decode() in candidate # exact fallback
    assert 'isac_gs_br<=UINTPTR_MAX-isac_gs_r' in candidate

def test_rule_accepts_comments_and_formatting_but_keeps_byte_identity():
    changed='/* local formatting */\n'+SOURCE.replace('R[k][j] +=','R [ k ] [ j ] +=')
    a=discover_gramschmidt_plan(SOURCE);b=discover_gramschmidt_plan(changed)
    assert a.source_sha256!=b.source_sha256
    with pytest.raises(PlanRejected,match='changed'):build_gramschmidt_candidate(changed,a)
    with pytest.raises(PlanRejected,match='changed'):build_gramschmidt_candidate(SOURCE,a,GSContext('float'))

@pytest.mark.parametrize('before,after',[
    ('R[k][j] += Q[i][k] * A[i][j];','R[k][j] += Q[i][k] * A[i][j - 1];'),
    ('R[k][j] += Q[i][k] * A[i][j];','R[k][j] += Q[i][j] * A[i][j];'),
    ('R[k][j] = SCALAR_VAL(0.0);','R[k][j] = SCALAR_VAL(1.0);'),
    ('A[i][j] = A[i][j] - Q[i][k] * R[k][j];','A[i][j] = A[i][j] - Q[i][k] * R[k][k];'),
    ('k < _PB_N','k <= _PB_N'),
    ('nrm += A[i][k] * A[i][k];','nrm -= A[i][k] * A[i][k];'),
    ('Q[i][k] = A[i][k] / R[k][k];','Q[i][k] = A[i][k];'),
    ('int main(int argc, char** argv)','int main(int argc, char** argv) __attribute__((constructor))')
])
def test_changed_dependencies_or_extra_effects_are_rejected(before,after):
    with pytest.raises(PlanRejected): discover_gramschmidt_plan(SOURCE.replace(before,after))

@pytest.mark.parametrize('directive',['#define _PB_N (n+1)\n','#include "/etc/passwd"\n','#pragma GCC optimize("fast-math")\n'])
def test_macro_and_include_overrides_are_rejected(directive):
    with pytest.raises(PlanRejected,match='release includes'):discover_gramschmidt_plan(directive+SOURCE)

def test_plans_cannot_contain_code_or_boolean_offsets():
    plan=asdict(discover_gramschmidt_plan(SOURCE))
    for changed in ({**plan,'code':'run()'},{**plan,'loop_offset':True},{**plan,'context_sha256':'oops'}):
        with pytest.raises(PlanRejected):parse_gramschmidt_plan(changed)
    with pytest.raises(PlanRejected):build_gramschmidt_candidate(SOURCE,replace(parse_gramschmidt_plan(plan),end_offset=0))

@pytest.mark.parametrize('context',[GSContext('int'),GSContext(m_capacity=True),GSContext(n_capacity=8193),GSContext(padding=-1)])
def test_contexts_are_bounded_typed_compile_options(context):
    with pytest.raises(PlanRejected):context.validate()

def evidence():
    checks=[{'context':asdict(GSContext(dtype,32,33,pad)),'compiler':compiler,'mode':mode,'verified':True,'cases':4704,
             'fast_cases':0 if mode=='forced_fallback' else 1,'fallback_cases':1}
        for dtype in PROTOCOL['scalar_types'] for pad in PROTOCOL['verification']['padding'] for compiler in ('GCC','Clang')
        for mode in ('optimized','asan_ubsan','forced_fallback')]
    rows=[{**asdict(GSContext(dtype,m,n,pad)),'compiler':c,'run_index':i,'profile':p,'scope':s,'load_control':{'valid':True},'comparison':{'status':'confirmed_gain'}}
        for dtype in PROTOCOL['scalar_types'] for m,n,pad in PROTOCOL['benchmarks'] for c in ('GCC','Clang') for i in range(3) for p in (0,1)
        for s in ('whole_function','allocation_init_function_free')]
    return {'validation_passed':True,'verification':checks,'measurements':rows}

def test_selection_requires_both_scopes_compilers_all_processes_and_complete_proofs():
    report=evidence();assert all(s['selected_variant']=='columns_avx2' for s in select_contexts(report,PROTOCOL))
    report['measurements'][0]['comparison']['status']='unstable'
    assert select_contexts(report,PROTOCOL)[0]['selected_variant']=='original'
    report=evidence();report['measurements'].pop()
    assert select_contexts(report,PROTOCOL)[-1]['selected_variant']=='original'
    report=evidence();report['verification'].pop()
    assert all(s['selected_variant']=='original' for s in select_contexts(report,PROTOCOL))
    report=evidence();report['measurements'][0]['load_control']['valid']=False
    assert select_contexts(report,PROTOCOL)[0]['selected_variant']=='original'
