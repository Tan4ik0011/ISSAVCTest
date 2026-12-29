import copy
import json
from Backend.search_feedback import attach_search_feedback
from Backend.generation_client import GenerationClient


def test_actual_messages_receive_repeated_code_and_match_not_just_hashes():
    code='void f(float*a,int n){for(int i=0;i<n;++i)a[i]+=1;}'
    session={'attempts':[{'number':1,'status':'duplicate','duplicate_match':{'reason':'same_as_source'},
        'revisions':[{'sha256':'candidate','code':code}]}]}
    before=copy.deepcopy(session)
    payload={'MODEL_INTERFACE':'cpp_dialogue_v1','SOURCE':code}
    attach_search_feedback(payload,session)
    content=GenerationClient.messages(GenerationClient.format_prompt('',payload))[-1]['content']
    assert 'same_as_source' in content and 'a[i]+=1' in content
    assert session==before


def test_truncated_reply_has_explicit_next_request_instruction_without_executing_fragment():
    session={'attempts':[{'number':1,'status':'invalid_response','finish_reason':'length',
        'raw_response':'void incomplete(', 'usage':{'completion_tokens':8192},'revisions':[]}]}
    payload={'MODEL_INTERFACE':'cpp_dialogue_v1','SOURCE':'void f(){}'}
    attach_search_feedback(payload,session)
    content=GenerationClient.messages(GenerationClient.format_prompt('',payload))[-1]['content']
    assert 'compact complete function' in content and '8192' in content
    assert 'void incomplete(' not in content


def test_history_bounds_distinct_bodies_and_never_sends_heldout():
    session={'attempts':[{'number':i,'status':'checked','heldout':{'secret':'hidden'},
        'revisions':[{'sha256':str(i),'code':f'void f(float*a){{a[0]+={i};}}'}],
        'feedback':{'validation_passed':False,'failed_cases':[{'secret':'hidden'}]}}for i in range(8)]}
    payload={};attach_search_feedback(payload,session)
    assert len(payload['SEARCH_HISTORY']['candidates'])==3
    assert 'hidden' not in json.dumps(payload)
    assert len(payload['SEARCH_HISTORY']['request_catalogue'])==8
    assert payload['SEARCH_HISTORY']['candidates'][0]['attempt']==0


def test_long_search_keeps_every_request_and_an_early_rejected_body():
    session={'attempts':[{'number':i+1,'status':'duplicate' if i%2 else 'checked','heldout':{'secret':'hidden'},
        'revisions':[{'sha256':str(i),'code':f'void f(float*a){{a[0]+={i};}}'}]}for i in range(100)]}
    payload={};attach_search_feedback(payload,session)
    history=payload['SEARCH_HISTORY']
    assert len(history['request_catalogue'])==100 and len(history['candidates'])==3
    assert history['candidates'][0]['attempt']==1 and history['candidates'][-1]['attempt']==100
    assert history['distinct_bodies']==100 and 'hidden' not in json.dumps(payload)
    assert history['request_catalogue'][0][:3]==[1,'checked',1]
    assert history['request_catalogue'][-1][:3]==[100,'duplicate',100]
    assert len(json.dumps(payload))<15000


def test_structural_rejection_does_not_send_stale_positive_eligibility():
    native={'validation_passed':True,'vectorization_decision':{'eligible':True},
        'simd_transformation_decision':{'eligible':True}}
    session={'attempts':[{'number':1,'status':'rejected',
        'revisions':[{'sha256':'candidate','code':'void f(float*a,int n){for(int i=0;i<n;++i)a[i]+=1;}'}],
        'structural_review':{'decision':'rejected','reason':'Only the literal type changed.'},'feedback':native}]}
    payload={'MODEL_INTERFACE':'cpp_dialogue_v1','SOURCE':'void f(){}',
        'PREVIOUS_CANDIDATE':{'feedback':native}}
    attach_search_feedback(payload,session)
    assert native['vectorization_decision']['eligible'] is True
    assert native['simd_transformation_decision']['eligible'] is True
    assert payload['PREVIOUS_CANDIDATE']['feedback']['vectorization_decision']['eligible'] is False
    history=payload['SEARCH_HISTORY']['candidates'][0]
    assert history['simd_transformation_decision']['eligible'] is False
    assert history['accepted'] is False and history['validation_passed'] is True
    content=GenerationClient.messages(GenerationClient.format_prompt('',payload))[-1]['content']
    assert 'structural_review_rejected' in content and 'Historical recorded native checks' in content
