from pathlib import Path
import pytest
from Backend.transformation_hints import exploration_hints, replicated_scalar_lanes
from Backend.search_strategy import search_plan
from Backend.candidate_qualification import transformation_scope
from Backend.structural_audit import audit
from Backend.tsvc_context import contract
from Backend.generation_client import GenerationClient
import importlib


def test_shape_hints_follow_source_structure_without_case_names():
    source='float f(float*a,const float*b,int n){float s=0;for(int i=0;i<n;i++){if(b[i]>0)a[i]=b[i];s+=b[i];}return s;}'
    hints=exploration_hints(source)
    assert {h[0] for h in hints}=={'ordered_reduction','predication'}
    assert hints==exploration_hints(source.replace('float f(','float renamed('))
    nested='void f(float*a,const int*k,int n){for(int i=0;i<n;i++)for(int j=0;j<n;j++)a[j]=a[k[j]];}'
    assert {h[0] for h in exploration_hints(nested)}=={'nested_layout','indirect_access'}


def test_adaptive_focus_honors_reduction_and_has_no_extra_requests():
    source='float f(const float*a,int n){float s=0;for(int i=0;i<n;i++)s+=a[i];return s;}'
    adaptive=search_plan({'source':source,'generation_strategy':'adaptive_hybrid','attempts':[]})
    assert adaptive['policy']=='adaptive_routes_v4' and adaptive['exploration_focus']=='ordered_reduction'
    assert adaptive['extra_model_calls']==0 and 'SOURCE order' in adaptive['exploration_instruction']
    legacy=search_plan({'source':source,'generation_strategy':'hybrid','attempts':[]})
    assert legacy['policy']=='paired_routes_v2' and legacy['exploration_focus']=='dataflow'
    messages=GenerationClient.messages(GenerationClient.format_prompt('',{
        'MODEL_INTERFACE':'cpp_dialogue_v1','SOURCE':source,'GENERATION_PLAN':adaptive,
        'TASK':'repair_failed_candidate','PREVIOUS_CANDIDATE':{'candidate':'STALE_BODY'}}))
    assert 'STALE_BODY' not in str(messages)


def test_real_qwen_replicated_recurrence_is_rejected_only_by_primary_filter():
    source=Path('eval/tsvc151/sources/s317.cpp').read_text()
    candidate=Path('work/tsvc151-20261011/candidates/s317/attempt-3.cpp').read_text()
    assert replicated_scalar_lanes(source,candidate)
    assert transformation_scope(source,candidate,reject_replicated=True)=='replicated_scalar_lanes'
    assert transformation_scope(source,candidate)=='changed_loop_code'


def test_distinct_source_terms_are_never_called_a_replicated_recurrence():
    source='float f(float*a,int n){float s=0;for(int i=0;i<n;i++)s+=a[i];return s;}'
    candidate='#include <immintrin.h>\nfloat f(float*a,int n){__m256 s=_mm256_setzero_ps();for(int i=0;i<n;i+=8)s=_mm256_add_ps(s,_mm256_loadu_ps(a+i));return _mm256_cvtss_f32(s);}'
    assert not replicated_scalar_lanes(source,candidate)


def test_certificate_preserves_immutable_prefix_and_parameter_values():
    source='void f(float*a,const float*b,int n,float scale){float gain=scale;for(int i=0;i<n;i++)a[i]=b[i]*gain;}'
    candidate='void f(float*a,const float*b,int n,float scale){float gain=scale;int j=0;for(;j<=n-2;j+=2){a[j]=b[j]*gain;a[j+1]=b[j+1]*gain;}for(;j<n;j++)a[j]=b[j]*gain;}'
    domain={'size_parameter':'n','size_domain':'non-negative sizes'}
    assert audit(source,candidate,domain)['decision']=='accepted'
    for wrong in (candidate.replace('gain=scale','gain=scale+1'),
                  candidate.replace('a[j]=b[j]*gain','gain=1;a[j]=b[j]*gain'),
                  candidate.replace('a[j+1]=b[j+1]*gain','a[j+1]=b[j+1]+gain')):
        assert audit(source,wrong,domain)['decision']=='needs_review'


def test_tsvc_vector_certificate_can_continue_a_scalar_tail():
    source=Path('eval/tsvc151/sources/vtv.cpp').read_text()
    start=source.index('for (int i = 0; i < n; i++) {');end=source.index('tsvc_observed_scalar',start)
    loop='int j=0;for(;j+8<=n;j+=8){_mm256_storeu_ps(a+j,_mm256_mul_ps(_mm256_loadu_ps(a+j),_mm256_loadu_ps(b+j)));}for(;j<n;j++)a[j]=a[j]*b[j];\n'
    candidate='#include <immintrin.h>\n'+source[:start]+loop+source[end:]
    assert audit(source,candidate,contract(source))['decision']=='accepted'
    assert audit(source,candidate.replace('j<n;j++','j<n-1;j++'),contract(source))['decision']=='needs_review'


def test_controller_retains_only_bounded_public_native_repairs():
    retain=importlib.import_module('work.tsvc151-20261011.search_workflow').retain_native_repair
    row={'finished':False,'carried_requests':0,'search_request_limit':100}
    attempt={'number':4,'status':'checked','revisions':[{'code':'bad'}],
        'generation_plan':{'policy':'adaptive_routes_v4','route':'direct_simd'},
        'feedback':{'validation_passed':False,'failure_stage':'correctness'}}
    doc={'generation_strategy':'adaptive_hybrid','attempts':[attempt],'query_budget':{'remaining':99}}
    cursor={'case_index':8,'starting_attempts':0}
    assert retain(row,doc,cursor) and cursor['case_index']==8 and cursor['starting_attempts']==1
    for update in ({'pause_requested':True},{'generation_strategy':'hybrid'},{'query_budget':{'remaining':0}}):
        assert not retain(row,{**doc,**update},cursor)
    attempt['generation_plan']['repair_depth']=3
    assert not retain(row,doc,cursor)
    attempt['generation_plan'].pop('repair_depth')
    attempt['status']='rejected'
    assert not retain(row,doc,cursor)
    attempt['status']='checked';attempt['feedback']={'validation_passed':True}
    assert not retain(row,doc,cursor)
