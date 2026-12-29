import hashlib
import json
from pathlib import Path
import pytest
from eval.build_real_row_corpus import ROOT
from eval.pilot_row_retrieval import decode_regions,score_regions
from eval.run_row_study import freeze_rules,geometries,in_rule

PROTOCOL=json.loads((ROOT.parent/'row_study_protocol.json').read_text())

def test_frozen_corpus_separates_originals_and_adapters_and_keeps_provenance():
    data=(ROOT/'labels.json').read_bytes();labels=json.loads(data)
    assert hashlib.sha256(data).hexdigest()==(ROOT/'labels.sha256').read_text().strip()
    originals=[c for c in labels['cases'] if c['kind']=='original'];adapters=[c for c in labels['cases'] if c['kind']=='adapter']
    assert len(originals)==19 and len(adapters)==4
    assert sum(c['label']=='computational_match' for c in originals)==11
    assert not any(c['current_ast']['supported'] for c in originals)
    for c in labels['cases']: assert hashlib.sha256((ROOT/c['path']).read_bytes()).hexdigest()==c['source_sha256']
    for c in adapters:
        assert c['current_ast']['supported'] and c['whole_original_equivalence_claimed'] is False
        assert c['parent_sha256']==next(p['source_sha256'] for p in originals if p['id']==c['parent_id'])
    assert all(c['canonical_lf_sha256']==c['upstream_sha256'] for c in labels['local_polybench'])

@pytest.mark.parametrize('raw',[
    '{"regions":[{"first_line":true,"last_line":2,"reason":"x"}]}',
    '{"regions":[{"first_line":0,"last_line":2,"reason":"x"}]}',
    '{"regions":[{"first_line":1,"last_line":11,"reason":"x"}]}',
    '{"regions":[],"code":"run()"}',
    '```json\n{"regions":[]}\n```',
    '{"regions":[{"first_line":1,"last_line":2,"reason":"x","code":"x"}]}',
    '{"regions":[{"first_line":1,"last_line":2,"reason":"x"},{"first_line":1,"last_line":2,"reason":"x"}]}'
])
def test_model_output_is_bounded_data(raw):
    with pytest.raises(ValueError): decode_regions(raw,10,PROTOCOL['ai'])

def test_retrieval_cannot_get_duplicate_credit_or_hide_wrong_proposals():
    gold=[{'id':'a','first_line':10,'last_line':20}]
    score=score_regions([{'first_line':10,'last_line':20},{'first_line':11,'last_line':20},{'first_line':40,'last_line':45}],gold)
    assert (score['tp'],score['fp'],score['fn'])==(1,2,0)
    assert score_regions([{'first_line':1,'last_line':100}],gold)['tp']==0

def test_holdout_has_new_sizes_and_inputs_and_cannot_change_frozen_rule():
    training=geometries('train','double',PROTOCOL);holdout=geometries('holdout','double',PROTOCOL)
    assert not set(training)&set(holdout)
    assert len(training)==96 and len(holdout)==27
    assert {g[1] for g in training}.isdisjoint(g[1] for g in holdout)
    rule={'min_rows':32,'max_rows':64,'min_n':128,'max_n':1024,'variant':'N4'}
    assert not in_rule({'rows':48,'n':385,'lda':390,'start':3},rule)

def test_one_compiler_or_process_failure_prevents_rule_acceptance():
    runs=[]
    for index in range(3):
        for compiler in ('GCC','Clang'):
            runs.append({'scalar_type':'double','compiler':compiler,'run_index':index,'load_control':{'valid':True},
                'measurements':[{'rows':r,'n':n,'lda':n+pad,'start':s,'matrix_offset':a,'vector_offset':b,'profile':p,'verified':True,'comparisons':{
                    v:{'status':'confirmed_gain','speedup':2} for v in ('N1','N4')}} for r,n,pad,s,a,b,p in geometries('train','double',PROTOCOL)]})
    assert freeze_rules({'runs':runs},PROTOCOL)['double'] is not None
    for m in runs[-1]['measurements']:
        m['comparisons']['N1']['status']='unstable'
        m['comparisons']['N4']['status']='no_confirmed_difference'
    assert freeze_rules({'runs':runs},PROTOCOL)['double'] is None
    assert freeze_rules({'runs':runs[:-1]},PROTOCOL)['double'] is None
    runs[-1]['load_control']['valid']=False
    assert freeze_rules({'runs':runs},PROTOCOL)['double'] is None
