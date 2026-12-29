"""Regressions for actual failure transport and function identity."""
import copy
import json

import pytest

from Backend.candidate_patch import digest, function_digest, duplicate_candidate
from Backend.config import Settings
from Backend.generation_client import GenerationClient, GenerationError, REPAIR_SYSTEM_PROMPT
from Backend.repair_context import checked_feedback, prepare_task, previous_candidate
from Backend.verification_feedback import execution_failure


SOURCE = 'void f(double* out,const double* src,int count){for(int k=0;k<count;++k)out[k]=src[k];}'
WRONG = SOURCE.replace('out[k]=src[k]', 'out[k]=src[k]+1')


def feedback():
    return {'validation_passed':False,'failure_stage':'sanitizer_correctness',
        'execution_failure':None,'failed_cases':[{'case_id':'shift','valid':False,
            'counterexample':{'first_buffer':'out','first_index':'2','first_expected':'1','first_actual':'2',
                             'parameter_locations':[{'parameter':'out','index_from_pointer':1}]},
            'replay':{'version':'input_snapshot_v1','parameters':{'count':'9'},
                'pointers':{'out':{'buffer_id':'out','offset_elements':1},'src':{'buffer_id':'out','offset_elements':0}},
                'buffers':{'out':{'length_elements':10,'element_type':'double','values':list(map(str,range(10))),
                    'object_bytes_hex':['00']*10,'truncated':False}},'harness_controls':{}}}]}


def payload():
    return {'SOURCE':SOURCE,'CONTRACT':{'floating_point_policy':'exact'},'target':'AVX2',
        'prompt_strategy':'qwen-input-evidence-v3','generation_seed':1001,'allowed_headers':['cstdint'],
        'PREVIOUS_CANDIDATE':{'candidate':'#include <cstdint>\n'+WRONG,'feedback':feedback()}}


def test_repair_task_has_actual_pointer_relation_and_first_diff_with_bounded_data():
    data=payload()
    original=copy.deepcopy(data['PREVIOUS_CANDIDATE']['feedback'])
    instruction=prepare_task(data)
    assert data['TASK']=='repair_failed_candidate' and 'Repair the actual C++ code' in instruction
    assert data['FAILURE_FOCUS']['pointer_relations']==['src = out - 1 elements']
    assert data['FAILURE_FOCUS']['first_difference']['first_expected']=='1'
    replay=data['PREVIOUS_CANDIDATE']['feedback']['failed_cases'][0]['replay']
    assert 'object_bytes_hex' not in str(replay)
    assert replay['initial_values']['out']['partial'] is True
    assert original['failed_cases'][0]['replay']['buffers']['out']['object_bytes_hex']==['00']*10


def test_repair_transport_is_real_dialogue_and_context_check_sees_same_messages():
    data=payload()
    instruction=prepare_task(data)
    prompt=instruction+' Return only the required JSON object.\n'+json.dumps(data)
    messages=GenerationClient.messages(prompt)
    assert [m['role'] for m in messages]==['system','user','assistant','user']
    assert messages[0]['content']==REPAIR_SYSTEM_PROMPT
    assert SOURCE in messages[1]['content']
    rejected=json.loads(messages[2]['content'])
    assert rejected['replacement_function']==WRONG and rejected['explanation']==''
    assert rejected['required_headers']==['cstdint']
    assert 'replacement_function' not in messages[-1]['content']
    assert 'src = out - 1 elements' in messages[-1]['content']
    assert 'object_bytes_hex' not in str(messages)
    client=GenerationClient(Settings(llm_enabled=True,llm_provider='llama_cpp',llm_api_url='http://local/v1/chat/completions'))
    requests=[]
    def fake(url,request):
        requests.append((url,request))
        if url.endswith('/apply-template'):
            return {'prompt': '\n'.join(message['content'] for message in request['messages'])}
        return {'tokens':[1]*20} if url.endswith('/tokenize') else {'choices':[{'message':{'content':'{}'},'finish_reason':'stop'}]}
    client._json=fake
    assert client.check_context(prompt)==20
    client.generate(prompt)
    assert requests[0][1]['messages'] == messages
    assert requests[2][1]['messages']==messages
    assert requests[2][1]['temperature']==.15 and requests[2][1]['seed']==1001


def test_restart_does_not_reintroduce_rejected_code_in_assistant_turn():
    data=payload()
    data['RESTART']={'failures':[]}
    data['PREVIOUS_CANDIDATE']['candidate']=None
    prepare_task(data)
    messages=GenerationClient.messages('Return only the required JSON object.\n'+json.dumps(data))
    assert data['TASK']=='restart_from_source' and len(messages)==2
    assert WRONG not in str(messages)


def test_identity_ignores_only_comments_whitespace_and_headers():
    changed='#include <cstdint>\n'+WRONG.replace('out[k]', 'out [ k ]').replace('{for', '{/* format */ for')
    assert function_digest(changed)==function_digest(WRONG)
    assert function_digest(SOURCE)!=function_digest(WRONG)
    assert function_digest(WRONG.replace('+1','+2'))!=function_digest(WRONG)


def test_source_only_format_changes_are_duplicate():
    assert duplicate_candidate(SOURCE,'#include <cstdint>\n'+SOURCE,[])['reason']=='same_as_source'


def test_compile_failure_allows_header_repair_but_runtime_failure_does_not():
    first={'number':1,'checked_revision':1,'feedback':{'validation_passed':False,'failure_stage':'compile'},
        'revisions':[{'number':1,'code':WRONG,'sha256':digest(WRONG)}]}
    changed='#include <cstdint>\n'+WRONG
    assert duplicate_candidate(SOURCE,changed,[first]) is None
    first['feedback']['failure_stage']='sanitizer_correctness'
    assert duplicate_candidate(SOURCE,changed,[first])['attempt']==1


def test_normalized_repeat_keeps_failed_diagnostic_without_inheriting_a_check():
    changed='#include <cstdint>\n'+WRONG
    first={'number':1,'status':'checked','checked_revision':1,'feedback':feedback(),
        'revisions':[{'number':1,'code':WRONG,'sha256':digest(WRONG)}]}
    repeat={'number':2,'status':'duplicate','revisions':[{'number':1,'code':changed,'sha256':digest(changed)}]}
    session={'attempts':[first,repeat]}
    assert checked_feedback(session,repeat)==first['feedback']
    assert 'checked_revision' not in repeat and 'feedback' not in repeat
    repeat['status']='awaiting_review'
    assert checked_feedback(session,repeat) is None


def test_literal_content_is_not_normalized_away():
    left='void f(double* out,int count){const char* label="a b"; for(int k=0;k<count;++k)out[k]=1;}'
    right=left.replace('"a b"','"ab"')
    assert function_digest(left)!=function_digest(right)


def test_sanitizer_location_is_exact_and_raw_input_does_not_hide_the_error():
    failure=execution_failure('ERROR: AddressSanitizer: stack-buffer-overflow\nREAD of size 4\n#0 transformed::kernel at candidate.cpp:12:3\n')
    assert failure['source_location']=={'file':'candidate.cpp','line':12,'column':3}
    data=payload()
    data['PREVIOUS_CANDIDATE']['candidate']='\n'.join('line '+str(i) for i in range(1,15))
    data['PREVIOUS_CANDIDATE']['feedback']={'validation_passed':False,'failure_stage':'sanitizer','execution_failure':failure}
    prepare_task(data)
    assert data['FAILURE_FOCUS']['candidate_lines']==[{'line':11,'code':'line 11'},{'line':12,'code':'line 12'},{'line':13,'code':'line 13'}]


def test_automatic_repair_applies_only_model_edits_and_new_allowed_headers():
    reply={'raw_response':json.dumps({'explanation':'wrong addition',
        'edits':[{'search':'+1','replacement':'+2'}],'required_headers':['cstdint']}),
        'finish_reason':'stop','usage':{}}
    parsed=GenerationClient.parse_automatic_repair(reply,WRONG)
    assert parsed.function==WRONG.replace('+1','+2') and parsed.headers==['cstdint']
    assert parsed.patch_edits==[{'search':'+1','replacement':'+2'}]
    assert parsed.raw_response==reply['raw_response']


@pytest.mark.parametrize('edits',[[],[{'search':'+1','replacement':'+1'}],
    [{'search':'+1','replacement':'+ /* claim fixed */ 1'}]])
def test_automatic_repair_rejects_empty_and_comment_only_corrections(edits):
    reply={'raw_response':json.dumps({'explanation':'fixed','edits':edits,'required_headers':[]}),
        'finish_reason':'stop','usage':{}}
    with pytest.raises(GenerationError):GenerationClient.parse_automatic_repair(reply,WRONG)


def test_header_only_repair_is_limited_to_compilation_failure():
    reply={'raw_response':json.dumps({'explanation':'missing declaration','edits':[],
                                    'required_headers':['cstdint']}),'finish_reason':'stop','usage':{}}
    with pytest.raises(GenerationError):GenerationClient.parse_automatic_repair(reply,WRONG)
    parsed=GenerationClient.parse_automatic_repair(reply,WRONG,allow_header_only=True)
    assert parsed.function==WRONG and parsed.headers==['cstdint']


def test_invalid_patch_keeps_last_checked_failure_for_next_request():
    checked={'number':1,'status':'checked','checked_revision':1,'feedback':feedback(),
        'revisions':[{'number':1,'code':WRONG,'sha256':digest(WRONG)}]}
    invalid={'number':2,'status':'invalid_response','error':'search not unique','revisions':[]}
    session={'attempts':[checked,invalid]}
    assert previous_candidate(session) is checked
    assert checked_feedback(session,previous_candidate(session))==checked['feedback']


def test_readable_failure_names_actual_output_not_simd_definitions():
    data=payload()
    text=prepare_task(data)
    assert 'Actual pointer relationships: src = out - 1 elements.' in text
    assert 'First wrong output at out[1]: expected 1, got 2.' in text


def test_memory_extent_fact_uses_reported_access_and_allocation():
    log='ERROR: AddressSanitizer: unknown-crash on address 0x380\nREAD of size 32\n216-byte region [0x2c0,0x398)\n'
    result=execution_failure(log)
    assert result['allocation_bytes']==216 and result['access_offset_bytes']==192
    assert result['overrun_bytes']==8


def test_prompt_preserves_dependence_kind_and_level_as_source_facts():
    from Backend.loop_evidence import compact_loop
    compact=compact_loop({'dependencies':[{'kind':1,'source_var':'x','sink_var':'x','distance':3,
        'loop_level':2,'is_loop_carried':True,'is_scalar':False}]})
    assert compact['dependencies'][0]['kind']=='FLOW'
    assert compact['dependencies'][0]['distance']==3 and compact['dependencies'][0]['loop_level']==2


def test_line_repair_targets_one_of_two_identical_loop_headers():
    base='''#include <cstdint>
void f(double* out,const double* src,int count){
 for(int k=0;k<count;k+=4){out[k]=src[k];}
 for(int k=0;k<count;k+=4){out[k]+=src[k];}
}
'''
    reply={'raw_response':json.dumps({'explanation':'change only second loop',
        'edits':[{'start_line':3,'end_line':3,'replacement':' for(int k=0;k<count;++k){out[k]+=src[k];}'}],
        'required_headers':[]}), 'finish_reason':'stop','usage':{}}
    parsed=GenerationClient.parse_line_repair(reply,base)
    assert 'for(int k=0;k<count;k+=4){out[k]=src[k];}' in parsed.function
    assert 'for(int k=0;k<count;++k){out[k]+=src[k];}' in parsed.function
    assert parsed.function.startswith('#include <cstdint>')


@pytest.mark.parametrize('ranges',[[(0,1)],[(1,100)],[(2,1)],[(1,1),(1,1)],[(1,2),(2,2)]])
def test_line_repair_rejects_outside_reversed_and_overlapping_ranges(ranges):
    reply={'raw_response':json.dumps({'explanation':'invalid ranges','edits':[
        {'start_line':begin,'end_line':end,'replacement':'out[k]=0;'} for begin,end in ranges],
        'required_headers':[]}), 'finish_reason':'stop','usage':{}}
    with pytest.raises(GenerationError):GenerationClient.parse_line_repair(reply,WRONG)


def test_line_coordinates_bind_to_exact_text_version_not_token_identity():
    first=payload()
    second=payload()
    second['PREVIOUS_CANDIDATE']['candidate']=second['PREVIOUS_CANDIDATE']['candidate'].replace('{for','{\nfor')
    prepare_task(first);prepare_task(second)
    assert function_digest(first['PREVIOUS_CANDIDATE']['candidate'])==function_digest(second['PREVIOUS_CANDIDATE']['candidate'])
    assert first['candidate_version']!=second['candidate_version']
    assert first['candidate_version']==digest(first['PREVIOUS_CANDIDATE']['candidate'])
