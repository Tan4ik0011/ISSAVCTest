import copy
import hashlib
from pathlib import Path

from Backend.source_obligations import source_obligations
from Backend.search_strategy import attach_search_plan, search_plan
from Backend.generation_client import GenerationClient


SOURCE = '''float f(int n, float *a, float *b) {
    float result = 0.;
    for (int i=0; i<n; ++i) {
        if (a[i] > 0.) { a[i] += b[i] * 2.; result = a[i]; }
        else { break; }
    }
    return result;
}'''


def test_literal_effects_preserve_writes_selection_and_return():
    facts=source_obligations(SOURCE)
    assert 'a[i] += b[i] * 2.' in facts['writes_and_updates']
    assert 'result = a[i]' in facts['writes_and_updates']
    assert 'a[i] > 0.' in facts['control_predicates']
    assert facts['return_statements']==['return result']
    assert facts['early_exits']==['break']
    assert facts['source_sha256']==hashlib.sha256(SOURCE.encode()).hexdigest()
    assert facts['loop_headers'][0].strip()=='for (int i=0; i<n; ++i)'
    assert 'not a dependence proof' in facts['obligation']


def test_immutable_helper_effects_are_not_relabelled_as_function_effects():
    from Backend.tsvc_context import split_context
    corpus=Path(__file__).resolve().parents[1]/'eval/tsvc151/sources/s000.cpp'
    prefix,_=split_context(corpus.read_text(encoding='utf8'))
    source=prefix+'''float f(int n, void *arg_info) {
    xx = a;
    test(a);
    tsvc_observed_scalar = a[0];
    return a[0];
}'''
    facts=source_obligations(source)
    assert facts['writes_and_updates']==['xx = a','tsvc_observed_scalar = a[0]']
    assert facts['calls']==['test(a)']


def test_checklist_is_bounded_and_does_not_drop_source_reference():
    source='void f(int *a) {' + ''.join(f'a[{i}] = {i};' for i in range(30)) + '}'
    facts=source_obligations(source)
    assert len(facts['writes_and_updates'])==12
    assert 'complete SOURCE remains the semantic reference' in facts['limit']


def test_only_adaptive_requests_add_source_checklist():
    for strategy in ['hybrid','source_refactor','direct_simd','adaptive_hybrid']:
        doc={'source':SOURCE,'generation_strategy':strategy,'attempts':[],
             'heldout':{'secret':'SECRET_CLOSED_OUTCOME'}}
        original=copy.deepcopy(doc);payload={'SOURCE':SOURCE}
        attach_search_plan(payload,doc)
        assert ('SOURCE_OBLIGATIONS' in payload)==(strategy=='adaptive_hybrid')
        assert 'SECRET_CLOSED_OUTCOME' not in str(payload)
        assert doc==original


def test_legacy_failure_does_not_consume_an_adaptive_repair():
    doc={'generation_strategy':'adaptive_hybrid','attempts':[{
        'number':2,'status':'checked','revisions':[{'code':'bad'}],
        'generation_plan':{'policy':'paired_routes_v2','route':'source_refactor'},
        'feedback':{'validation_passed':False,'failure_stage':'sanitizer_correctness'}}]}
    plan=search_plan(doc)
    assert plan['route']=='direct_simd'
    assert 'repairing_attempt' not in plan


def test_adaptive_message_repeats_source_and_correct_width_near_response():
    doc={'generation_strategy':'adaptive_hybrid','attempts':[],'source':SOURCE}
    payload={'MODEL_INTERFACE':'cpp_dialogue_v1','SOURCE':SOURCE,
             'SEARCH_OBJECTIVE':'simd_transformation','METRICS':{'irrelevant':'details'}}
    attach_search_plan(payload,doc)
    messages=GenerationClient.messages(GenerationClient.format_prompt('',payload))
    assert len(messages)==2 and 'EIGHT float elements' in messages[0]['content']
    assert 'fixed-size automatic local arrays are permitted' in messages[0]['content']
    assert 'SOURCE EFFECT CHECKLIST' in messages[1]['content']
    assert messages[1]['content'].rindex(SOURCE)>messages[1]['content'].index('INPUT EVIDENCE')
    assert 'FINAL SOURCE REFERENCE' in messages[1]['content']


def test_adaptive_source_route_has_no_conflicting_intrinsics_instruction():
    doc={'generation_strategy':'adaptive_hybrid','attempts':[],'source':SOURCE}
    payload={'MODEL_INTERFACE':'cpp_dialogue_v1','SOURCE':SOURCE,'SEARCH_OBJECTIVE':'simd_transformation'}
    attach_search_plan(payload,doc)
    prompt=GenerationClient.format_prompt('',payload)
    assert payload['GENERATION_PLAN']['route']=='source_refactor'
    system=GenerationClient.system_prompt(prompt)
    assert 'Use public _mm/_mm256 intrinsics' not in system
    assert 'ordinary C++ on this route' in system


def test_repair_context_omits_only_repeated_immutable_declarations():
    corpus=Path(__file__).resolve().parents[1]/'eval/tsvc151/sources/s000.cpp'
    source=corpus.read_text(encoding='utf8')
    _,kernel=__import__('Backend.tsvc_context',fromlist=['split_context']).split_context(source)
    payload={'MODEL_INTERFACE':'cpp_dialogue_v1','SOURCE':kernel,'IMMUTABLE_ENVIRONMENT':'provided once',
        'allowed_headers':['immintrin.h','cstdint'],
        'GENERATION_PLAN':{'policy':'adaptive_routes_v2','route':'direct_simd','repairing_attempt':1},
        'TASK':'repair_failed_candidate','PREVIOUS_CANDIDATE':{'candidate':'#include <immintrin.h>\n'+source}}
    before=copy.deepcopy(payload)
    messages=GenerationClient.messages(GenerationClient.format_prompt('',payload))
    assert messages[2]=={'role':'assistant','content':'#include <immintrin.h>\n'+kernel}
    assert payload==before


def test_long_history_is_explicitly_bounded_only_for_adaptive_rendering():
    import json
    history={'request_catalogue':[[i,'duplicate',1,'sanitizer',None,None] for i in range(1,100)],
             'candidates':[{'attempt':1,'code_excerpt':'earliest actual implementation'}]}
    for policy in ['paired_routes_v2','adaptive_routes_v2']:
        payload={'MODEL_INTERFACE':'cpp_dialogue_v1','SOURCE':SOURCE,
                 'GENERATION_PLAN':{'policy':policy,'route':'direct_simd'},'SEARCH_HISTORY':history}
        before=copy.deepcopy(payload)
        user=GenerationClient.messages(GenerationClient.format_prompt('',payload))[-1]['content']
        fragment=user.split('RECORDED CANDIDATES TO AVOID REPEATING:\n')[1].split('\n')[0]
        rendered=json.loads(fragment)
        assert rendered['candidates']==history['candidates']
        if policy=='adaptive_routes_v2':
            assert len(rendered['request_catalogue'])==8
            assert rendered['request_catalogue'][0][0]==92
            assert rendered['request_catalogue_omitted']==91
            assert rendered['all_request_status_counts']=={'duplicate':99}
            assert rendered['all_request_failure_counts']=={'sanitizer':99}
        else:assert rendered==history
        assert payload==before
