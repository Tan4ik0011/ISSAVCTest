from Backend.candidate_qualification import transformation_scope
from Backend.alias_witness import source_alias_witnesses
from Backend.generation_client import GenerationClient
from Backend.benchmarker import BenchmarkEngine
from Backend.vector_verification_matrix import default_vector_verification_matrix, VerificationInputCase, OverlapMode

SOURCE = 'void f(double*a,const double*b,int n){for(int i=0;i<n;i++)a[i]=b[i];}'


def test_guard_and_comments_do_not_qualify_unchanged_loops():
    assert transformation_scope(SOURCE, SOURCE+' // comment') == 'source_copy'
    assert transformation_scope(SOURCE, SOURCE.replace('{for', '{if(n<=0)return;for')) == 'unchanged_loops'
    changed=SOURCE.replace('for(int i=0;i<n;i++)a[i]=b[i];',
        'int i=0;for(;i<n-1;i+=2){a[i]=b[i];a[i+1]=b[i+1];}for(;i<n;i++)a[i]=b[i];')
    assert transformation_scope(SOURCE, changed) == 'changed_loop_code'


def test_bound_aliases_and_induction_renames_do_not_qualify():
    source=SOURCE.replace('i<n','i<n/2')
    alias=source.replace('{for','{int k=n/2; const int limit=k; for').replace('i<n/2','i<limit')
    assert transformation_scope(source,alias)=='unchanged_loop_expressions'
    import re
    assert transformation_scope(SOURCE,re.sub(r'\bi\b','j',SOURCE))=='unchanged_loop_expressions'


def test_integer_formula_restating_is_screened_without_fp_reassociation():
    from pathlib import Path
    source=Path('eval/tsvc151/sources/s141.cpp').read_text()
    old='(i+1) * ((i+1) - 1) / 2 + (i+1)-1'
    assert old in source
    for replacement in ('(i+1)*i/2+i','i*(i+1)/2+i'):
        assert transformation_scope(source,source.replace(old,replacement))=='unchanged_integer_algebra'
    fp='void f(float*a,const float*b,int n){for(int i=0;i<n;++i)a[i]=(b[i]+1.0f)+2.0f;}'
    assert transformation_scope(fp,fp.replace('(b[i]+1.0f)+2.0f','b[i]+(1.0f+2.0f)'))=='changed_loop_code'
    division=SOURCE.replace('a[i]=b[i]','a[i]=b[(i/2)*2]')
    assert transformation_scope(division,division.replace('(i/2)*2','i'))=='changed_loop_code'


def test_one_use_memory_temporaries_do_not_qualify_but_changed_load_position_does():
    source='void f(float*a,float*b,int n){for(int i=0;i<n;++i)a[i]=b[i]*a[i];}'
    candidate=source.replace('a[i]=b[i]*a[i];','{float value=b[i];a[i]=value*a[i];}')
    assert transformation_scope(source,candidate)=='unchanged_pointwise_dataflow'
    changed='void f(float*a,float*b,int n){for(int i=0;i<n;++i){float value=b[i];b[i]=a[i];a[i]=value*a[i];}}'
    assert transformation_scope(source,changed)=='changed_loop_code'


def test_bound_alias_used_in_array_index_remains_read_only():
    source='void f(float*a,const float*b,int n){int k=n/2;for(int i=0;i<n/2;i++){a[i+k]=a[i]+b[i];}}'
    candidate=source.replace('int k=n/2;','int k=n/2;int limit=k;').replace('i<n/2','i<limit')
    assert transformation_scope(source,candidate)=='unchanged_loop_expressions'


def test_filter_keeps_memory_hoists_mutable_bounds_and_real_unrolling():
    source='void f(float*a,const float*b,int n){for(int i=0;i<n;i++)a[i]+=b[0];}'
    memory=source.replace('{for','{float value=b[0]; for').replace('a[i]+=b[0]','a[i]+=value')
    assert transformation_scope(source,memory)=='changed_loop_code'
    mutable=SOURCE.replace('a[i]=b[i];','{a[i]=b[i];n--;}')
    changed=mutable.replace('{for','{int limit=n; for').replace('i<n','i<limit')
    assert transformation_scope(mutable,changed)=='changed_loop_code'


def test_moving_adapter_observation_does_not_vectorize_an_unchanged_call():
    from pathlib import Path
    source=Path('eval/tsvc151/sources/s151.cpp').read_text()
    moved=source.replace('s151s(a, b,  1);\ntsvc_observed_scalar = 0.;',
                         'tsvc_observed_scalar = 0.;\ns151s(a, b,  1);')
    assert source!=moved
    assert transformation_scope(source,moved)=='unchanged_numerical_statements'
    # A new numerical loop remains a candidate for the existing native checks.
    expanded=source.replace('s151s(a, b,  1);','for(int i=0;i<n-1;i++)a[i]=a[i+1]+b[i];')
    assert transformation_scope(source,expanded)=='changed_loop_code'


def test_tsvc_matrix_keeps_original_size_domain_and_allocation_scope():
    from Backend.generated_runner import tsvc_verification_matrix
    matrix=tsvc_verification_matrix()
    assert all(case.size>=40 and case.size%40==0 for case in matrix.inputs)
    assert all(case.overlap is OverlapMode.NONE for case in matrix.inputs)
    assert 32000 in {case.size for case in matrix.inputs}
    assert {case.alignment_offset for case in matrix.inputs}==set(range(8))


def test_restart_messages_bound_large_replays_but_keep_failure_and_diagnostic():
    feedback={'validation_passed':False,'failure_stage':'compile','error':'missing symbol',
              'failed_cases':[{'replay':{'buffers':{'x':{'values':['huge']*5000}}}}]}
    data={'MODEL_INTERFACE':'cpp_dialogue_v1','SOURCE':SOURCE,'RESTART':{
        'failures':[{'attempt':1,'feedback':feedback}]},'PREVIOUS_CANDIDATE':{
        'diagnostic':'Policy rejected unsupported allocation'}}
    messages=GenerationClient.messages(GenerationClient.format_prompt('',data))
    content=messages[-1]['content']
    assert 'missing symbol' in content and 'unsupported allocation' in content
    assert 'huge' not in content and len(content)<5000


def test_performance_feedback_reaches_actual_model_messages():
    data={'MODEL_INTERFACE':'cpp_dialogue_v1','SOURCE':SOURCE,'PREVIOUS_CANDIDATE':{
        'candidate':SOURCE,'feedback':{'validation_passed':True,'decision':{'reason':'no_gain'},
                'results':[{'config':'Clang','speedup':.7}]}}}
    content=GenerationClient.messages(GenerationClient.format_prompt('',data))[-1]['content']
    assert 'no_gain' in content and '0.7' in content


def test_extended_alias_argument_and_snapshot_describe_real_distance():
    sig={'pointers':[('double','a'),('double','b')], 'ints':[('int','n')], 'doubles':[],
         'single_size_parameter':'n','has_restrict':False}
    from dataclasses import replace
    case=VerificationInputCase('overlap3',31,0,OverlapMode.BACKWARD,overlap_distance=3,data_seed=29)
    matrix=replace(default_vector_verification_matrix(),inputs=(case,))
    cases,skipped=BenchmarkEngine._verification_cases(sig,matrix)
    assert not skipped and cases==[('overlap3',['31','303','0','29'])]
    from Backend.verification_feedback import input_context
    context=input_context({'size_parameter':'n','pointers':sig['pointers']}, cases[0][1])
    assert context['pointers']['a']['offset_elements']==3 and context['pointers']['b']['offset_elements']==0


def test_source_alias_witness_handles_nonzero_recurrence_start():
    # Frozen real AST; fixtures are diagnostics, never candidate transformations.
    # Fixture is in work and not mounted in the test container: use the same
    # access schema, with iteration and array-index bounds intentionally different.
    loops=[{'id':'L','step':1,'induction':'i','lower':{'expr':'2','is_inclusive':True},
        'upper':{'expr':'n','is_inclusive':False},'accesses':[
        {'variable':'a','dtype':'double','access':kind,'index_ir':{'affine':True,'range_proven':True,
           'coefficient':1,'symbolic_base':base,'induction_variable':'i'}}
        for kind,base in [('WRITE','0'),('READ','-2')]]}]
    replay={'parameters':{'n':'5'},'pointers':{'a':{'buffer_id':'a','offset_elements':0}}}
    result=source_alias_witnesses(loops,replay)
    assert result[0]['write']['iteration']==2 and result[0]['later_read']['iteration']==4
    assert result[0]['write']['index']==result[0]['later_read']['index']==2
    replay['parameters']['n']='4'
    assert not source_alias_witnesses(loops,replay)
