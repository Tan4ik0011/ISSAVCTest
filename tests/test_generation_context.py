import copy
import json

import pytest

from Backend.generation_context import apply_restart, restart_pending, semantic_contract
from Backend.generation_client import GenerationClient
from Backend.verification_feedback import input_context, locate_difference


def document():
    return {'source':'complete original', 'max_attempts':5,
        'generation_policy':{'max_restarts':1},
        'attempts':[{'number':1,'status':'checked','checked_revision':1,
            'revisions':[{'number':1,'sha256':'failed','code':'failed implementation'}],
            'feedback':{'validation_passed':False,'failure_stage':'sanitizer_correctness'}},
            {'number':2,'status':'duplicate','revisions':[{'number':1,'sha256':'failed','code':'failed implementation'}]}]}


def test_restart_retains_failures_without_candidate_body_or_sampling_change():
    doc = document()
    before = copy.deepcopy(doc)
    payload = {'prompt_strategy':'qwen-input-evidence-v2','generation_seed':1001,
               'SOURCE':doc['source'],'PREVIOUS_CANDIDATE':{'candidate':'failed implementation'}}
    apply_restart(payload, doc, lambda f:f)
    assert payload['SOURCE'] == doc['source']
    assert payload['PREVIOUS_CANDIDATE']['candidate'] is None
    assert payload['RESTART']['failures'][0]['feedback']['failure_stage'] == 'sanitizer_correctness'
    assert doc == before
    prompt = 'Return only the required JSON object.\n'+json.dumps(payload)
    assert GenerationClient.request_parameters(prompt) == {'temperature':.15,'seed':1001}


@pytest.mark.parametrize('change', ['legacy','budget','used','not_duplicate'])
def test_restart_is_bounded_and_legacy_sessions_keep_their_policy(change):
    doc = document()
    if change == 'legacy': del doc['generation_policy']
    if change == 'budget': doc['max_attempts'] = 2
    if change == 'used': doc['attempts'][0]['restart_from_source'] = True
    if change == 'not_duplicate': doc['attempts'][-1]['status'] = 'checked'
    assert not restart_pending(doc)


def test_restart_excludes_stale_manual_revision_and_bounds_history():
    doc = document()
    first = doc['attempts'][0]
    for number in range(3,8):
        doc['attempts'].insert(-1,{**copy.deepcopy(first),'number':number})
    doc['max_attempts'] = 20
    doc['attempts'][0]['revisions'].append({'number':2,'sha256':'manual','code':'unchecked'})
    payload = {}
    apply_restart(payload,doc,lambda f:f)
    assert len(payload['RESTART']['failures']) == 3
    assert payload['RESTART']['omitted_failure_count'] == 2
    assert all(f['sha256'] != 'manual' for f in payload['RESTART']['failures'])


def test_contract_preserves_qualifiers_without_assuming_disjoint_const_pointer():
    contract = semantic_contract({'signature':['f','void',[['src','const double *']]],'floating_point_policy':'exact'})
    assert 'const does not imply disjoint' in contract['alias_policy']
    assert 'explicit SOURCE qualifiers' in contract['alias_policy']


def test_legacy_alias_offsets_map_backing_index_to_each_pointer_without_fake_data():
    contract = {'size_parameter':'length','pointers':[['double','dst'],['double','src']], 'scalars':[['double','factor']]}
    context = input_context(contract,['9','5','0'])
    assert context['parameters'] == {'length':'9','factor':None}
    assert context['pointers'] == {'dst':{'buffer_id':'dst','offset_elements':1},
                                   'src':{'buffer_id':'dst','offset_elements':0}}
    assert context['initial_buffers_recorded'] is False
    counter = locate_difference({'first_buffer':'dst','first_index':'2'},context)
    assert counter['parameter_locations'] == [{'parameter':'dst','index_from_pointer':1},
                                              {'parameter':'src','index_from_pointer':2}]


def test_matrix_legacy_input_uses_original_roles_and_explicit_unknown_gamma():
    roles = {'matrix':'a','vector':'v','rows':'count','lda':'stride','start':'begin','n':'end','gamma':'gain'}
    context = input_context({'kind':'matrix_dot_update','roles':roles},['1','2','0','1','1','0','0','2','0'])
    assert context['parameters'] == {'count':'1','stride':'2','begin':'0','end':'1','gain':None}
    assert context['pointers']['a']['offset_elements'] == 1
    assert context['pointers']['v'] == {'buffer_id':'v','offset_elements':2}
