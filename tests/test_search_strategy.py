"""Route enforcement and evidence isolation at the production boundaries."""
import importlib
import pytest
from Backend.candidate_patch import PatchRejected
from Backend.context_selection import select_context, candidate_compiler_context
from Backend.search_strategy import search_plan, validate_route
from Backend.session_store import SessionStore, SessionConflict
from Backend.generation_client import GenerationClient
from Backend.session_api import SessionInput


def test_route_budget_does_not_depend_on_benchmark_identity():
    for used in range(20):
        first=search_plan({'generation_strategy':'hybrid','attempts':[{}]*used,'source':'unseen matrix'})
        second=search_plan({'generation_strategy':'hybrid','attempts':[{}]*used,'source':'renamed conditional loop'})
        assert first==second and first['extra_model_calls']==0
    assert [search_plan({'generation_strategy':'hybrid','attempts':[{}]*n})['route'] for n in range(4)] == ['source_refactor']*2+['direct_simd']*2
    assert search_plan({})['route']=='direct_simd'


def test_plain_source_route_rejects_simd_but_allows_compiler_vectorizable_code():
    scalar='void f(float*a,const float*b,int n){for(int i=0;i<n;i++)a[i]=b[i]+1;}'
    validate_route(scalar,'source_refactor')
    simd='#include <immintrin.h>\nvoid f(float*a,const float*b,int n){for(int i=0;i+8<=n;i+=8)_mm256_storeu_ps(a+i,_mm256_add_ps(_mm256_loadu_ps(b+i),_mm256_set1_ps(1)));}'
    with pytest.raises(PatchRejected,match='SIMD'):
        validate_route(simd,'source_refactor')
    validate_route(simd,'direct_simd')


def test_source_prompt_and_api_selection_agree():
    config=SessionInput(code='void f(){}',generation_strategy='source_refactor',evidence_profile='adaptive_trusted_metrics_counterexample')
    assert config.generation_strategy=='source_refactor'
    p=GenerationClient.format_prompt('',{'MODEL_INTERFACE':'cpp_dialogue_v1','SOURCE':'void f(){}','SEARCH_OBJECTIVE':'simd_transformation',
        'GENERATION_PLAN':search_plan({'generation_strategy':config.generation_strategy})})
    messages=GenerationClient.messages(p)
    assert 'ordinary scalar C++' in messages[0]['content']
    assert 'source_refactor' in messages[1]['content'] and 'avoid explicit SIMD' in messages[1]['content']


def test_creation_key_cannot_silently_change_route(tmp_path):
    s=SessionStore(tmp_path/'sessions.sqlite3')
    one=s.create('void f(){}',request_key='same-creation',generation_strategy='source_refactor')
    assert s.create('void f(){}',request_key='same-creation',generation_strategy='source_refactor')['id']==one['id']
    with pytest.raises(SessionConflict):
        s.create('void f(){}',request_key='same-creation',generation_strategy='direct_simd')


def evidence():
    return {'loops':[{'id':'target','line':40,'end_line':48,'accesses':[{'variable':'a','inner_stride':1}],
                     'dependencies':[{'kind':'FLOW','distance':0}]}],
        'static_metrics':[{'name':'Bytes/iter','value':48,'line':40}],
        'compiler_baseline':{'reports':[{'compiler':'GCC','compile_ok':True,
            'remarks':[{'line':2,'message':'helper vectorized'}]*20+[{'line':43,'message':'kernel dependence'}]}],
            'gcc_cost_models':[],'flags':['-O3']}}


def test_trusted_selection_filters_helpers_before_capping_and_labels_uncertainty():
    result=select_context(evidence(),'target',trusted=True)
    assert [m['message'] for m in result['compiler_baseline']['reports'][0]['remarks']]==['kernel dependence']
    assert 'static_metrics' not in result
    assert result['evidence_assessment']['dependencies']['status']=='hypothesis'
    assert result['selection']['omitted_legacy_metrics']==1
    assert evidence()['static_metrics'][0]['value']==48


def test_adaptive_selection_also_filters_before_capping():
    selected=select_context(evidence(),'target')
    assert selected['compiler_baseline']['reports'][0]['remarks']==[{'line':43,'message':'kernel dependence'}]


def test_called_computation_has_source_bindings_and_reaches_messages(tmp_path):
    from pathlib import Path
    from Backend.loop_evidence import collect_loop_evidence, scope_to_target
    source=Path('eval/tsvc151/sources/s151.cpp').read_text()
    path=tmp_path/'source.cpp';path.write_text(source)
    scoped=scope_to_target(source,collect_loop_evidence(path))
    assert scoped['loops'][0]['function']=='s151' and scoped['loops'][0]['id']=='statement_region'
    helpers=[l for l in scoped['loops'] if l.get('called_from')=='s151']
    assert helpers and helpers[0]['function']=='s151s' and helpers[0]['editable'] is False
    assert set(helpers[0]['call_sites'][0]['bindings'].values())=={'a','b','1'}
    assert helpers[0]['floating_point_operations']['value'] is not None
    selected=select_context(scoped,'statement_region')
    assert helpers[0]['id'] in selected['selection']['included_loop_ids']
    data={'MODEL_INTERFACE':'cpp_dialogue_v1','SOURCE':'void f(){}','SOURCE_DEFINED_CALLS':scoped['call_graph']}
    content=GenerationClient.messages(GenerationClient.format_prompt('',data))[-1]['content']
    assert 's151s' in content and 'bindings' in content


def test_null_failure_and_memory_failures_do_not_leak_performance_costs():
    memory=select_context(evidence(),'target',{'validation_passed':False,'failure_stage':'sanitizer_correctness',
                        'execution_failure':{'kind':'out_of_bounds'}},trusted=True)
    assert memory['selection']['phase']=='memory_failure'
    assert 'compiler_baseline' not in memory
    semantic=select_context(evidence(),'target',{'validation_passed':False,'failure_stage':'correctness','execution_failure':None},trusted=True)
    assert semantic['selection']['phase']=='semantic_failure'


@pytest.mark.parametrize('feedback,expected',[
    ({'validation_passed':True},'not_observed'),
    ({'validation_passed':False,'execution_failure':{'kind':'out_of_bounds'}},'observed'),
    ({'failure_stage':'compile','error':'unknown symbol'},'unknown')])
def test_runtime_failure_label_requires_an_actual_witness(feedback,expected):
    selected=select_context(evidence(),'target',feedback,trusted=True)
    assert selected['evidence_assessment']['runtime_failure']['status']==expected


def test_candidate_diagnostics_use_candidate_region_not_helper_region():
    from pathlib import Path
    from Backend.candidate_patch import function_contract
    code=Path('eval/tsvc151/sources/s442.cpp').read_text()
    _,fn,_=function_contract(code)
    start,end=fn.extent.start.line,fn.extent.end.line
    result=candidate_compiler_context({'compiler_feedback':{'reports':[{'compiler':'Clang','remarks':[
        {'line':1,'message':'helper'},{'line':start+1,'message':'target'}]}]}},code)
    assert result['source_region']==[start,end]
    assert result['reports'][0]['remarks']==[{'line':start+1,'message':'target'}]


@pytest.mark.parametrize('attempts,baseline,expected',[
    ([],False,'reanalyze'),([{'status':'infrastructure_error','revisions':[]}],True,'next_budgeted_attempt'),
    ([{'status':'infrastructure_error','revisions':[{'code':'unchanged'}]}],True,'verify')])
def test_recovery_keeps_model_request_and_native_retry_separate(attempts,baseline,expected):
    controller=importlib.import_module('work.tsvc151-20261011.run')
    assert controller.infrastructure_action({'status':'infrastructure_error','baseline':{'validation_passed':baseline},'attempts':attempts})==expected
