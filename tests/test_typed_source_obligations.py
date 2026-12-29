import copy
from Backend.source_obligations import source_obligations
from Backend.search_strategy import search_plan
from Backend.generation_client import GenerationClient


def test_compound_rhs_tree_preserves_original_multiply_grouping():
    facts=source_obligations('void f(int n,float *a,float *b,float *c) { for(int i=0;i<n;++i) a[i] *= b[i] * c[i]; }')
    update=facts['numerical_assignments'][0]
    assert update['assignment_operator']=='*=' and update['reads_previous_lhs'] is True
    assert update['lhs']=='a[i]' and update['lhs_type']=='float'
    assert update['rhs_tree']==['*','float',['float','b[i]'],['float','c[i]']]
    assert facts['access_types']=={'a[i]':'float','b[i]':'float','c[i]':'float'}


def test_double_literal_conversion_is_recorded_without_simplification():
    facts=source_obligations('void f(float *a,float *b) { a[0] = b[0] * 1.5; }')
    tree=facts['numerical_assignments'][0]['rhs_tree']
    assert tree==['convert','float',['*','double',['convert','double',['float','b[0]']],['double','1.5']]]
    assert facts['numerical_assignments'][0]['reads_previous_lhs'] is False


def test_plain_assignment_is_not_relabelled_as_compound_addition():
    facts=source_obligations('void f(float *a,float *b) { a[0] = b[0]; b[0] += a[0]; }')
    assert [u['reads_previous_lhs'] for u in facts['numerical_assignments']]==[False,True]
    assert [u['assignment_operator'] for u in facts['numerical_assignments']]==['=','+=']


def test_large_polynomial_is_marked_opaque_and_full_source_is_unchanged():
    rhs=' + '.join(f'b[{i}] * c[{i}]' for i in range(40))
    source='void f(float *a,float *b,float *c) { a[0] = '+rhs+'; }'
    facts=source_obligations(source)
    tree=facts['numerical_assignments'][0]['rhs_tree']
    assert tree[0]=='opaque_partial' and tree[1]=='float'
    assert tree[2]==rhs[:400]
    assert facts['tree_scope'].endswith('Complete SOURCE is never truncated.')


def test_repair_depth_from_prior_policy_is_preserved_and_duplicate_ends_chain():
    doc={'generation_strategy':'adaptive_hybrid','attempts':[{'number':2,'status':'checked',
        'generation_plan':{'policy':'adaptive_routes_v2','route':'direct_simd','repairing_attempt':1},
        'revisions':[{'code':'bad'}],'feedback':{'validation_passed':False,'failure_stage':'compile'}}]}
    plan=search_plan(doc)
    assert plan['repair_depth']==2 and plan['repairing_attempt']==2
    doc['attempts'][-1]['status']='duplicate'
    assert 'repairing_attempt' not in search_plan(doc)


def test_exploration_drops_stale_full_candidate_but_keeps_source_and_history():
    data={'MODEL_INTERFACE':'cpp_dialogue_v1','SOURCE':'void f(){}',
          'GENERATION_PLAN':{'policy':'adaptive_routes_v3','route':'direct_simd'},
          'PREVIOUS_CANDIDATE':{'candidate':'STALE_COMPLETE_IMPLEMENTATION'},
          'SEARCH_HISTORY':{'candidates':[{'code_excerpt':'actual partial old candidate'}], 'request_catalogue':[]}}
    original=copy.deepcopy(data)
    messages=GenerationClient.messages(GenerationClient.format_prompt('',data))
    assert len(messages)==2
    assert 'STALE_COMPLETE_IMPLEMENTATION' not in str(messages)
    assert 'actual partial old candidate' in str(messages) and 'void f(){}' in str(messages)
    assert data==original


def test_complete_source_is_once_near_response_even_during_repair():
    source='void f(float *a) { a[0] += 3.125f; }'
    for repair in (False,True):
        data={'MODEL_INTERFACE':'cpp_dialogue_v1','SOURCE':source,
            'GENERATION_PLAN':{'policy':'adaptive_routes_v3','route':'direct_simd'},
            'METRICS':{'data':'evidence before source'}}
        if repair:
            data['GENERATION_PLAN']['repairing_attempt']=1
            data['TASK']='repair_failed_candidate'
            data['PREVIOUS_CANDIDATE']={'candidate':'previous bad implementation'}
        messages=GenerationClient.messages(GenerationClient.format_prompt('',data))
        assert sum(m['content'].count(source) for m in messages)==1
        assert source in messages[-1]['content']
        assert messages[-1]['content'].rindex(source)>messages[-1]['content'].index('FINAL SOURCE REFERENCE')


def test_compact_model_facts_have_explicit_fields_and_preserve_every_tree():
    import json
    source='void f(float *a,float *b) { a[0] += b[0] * 2.f; }'
    facts=source_obligations(source)
    data={'MODEL_INTERFACE':'cpp_dialogue_v1','SOURCE':source,'SOURCE_OBLIGATIONS':facts,
          'GENERATION_PLAN':{'policy':'adaptive_routes_v3','route':'direct_simd'}}
    before=copy.deepcopy(data)
    user=GenerationClient.messages(GenerationClient.format_prompt('',data))[-1]['content']
    rendered=json.loads(user.split('SOURCE EFFECT CHECKLIST:\n')[1].split('\n')[0])
    rebuilt=[dict(zip(rendered['numerical_assignment_fields'],u)) for u in rendered['numerical_assignments']]
    assert rebuilt==facts['numerical_assignments']
    assert data==before
