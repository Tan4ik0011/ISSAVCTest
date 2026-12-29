import json
from pathlib import Path
import pytest
from Backend.candidate_patch import validate_candidate, harness_contract, function_contract, apply_response
from Backend.generated_tsvc import argument_code, verification_cases, build_wrapper
from Backend.tsvc_context import catalog, source_case
from Backend.benchmarker import BenchmarkEngine, CompilerConfig
from Backend.generated_runner import FLAGS, compiler_evidence

ROOT=Path(__file__).resolve().parents[1]
def source(name):
    case=next(c for c in catalog()['cases'] if c['id']==name)
    return (ROOT/case['source']).read_text(encoding='utf-8')

def test_all_upstream_entries_and_v_family_included():
    cases=catalog()['cases']
    assert len(cases)==len({c['id'] for c in cases})==151
    assert sum(c['id'].startswith('v') for c in cases)==13
    assert sum(c['compiler_stratum']=='missed_both' for c in cases)==44


def test_observed_global_output_cannot_be_shadowed_by_candidate():
    code=source('va')
    candidate=apply_response(code,'float va(int n,void* arg_info){float tsvc_observed_scalar=0;for(int i=0;i<n;++i)a[i]=b[i];return 0;}',[],validate=False)
    with pytest.raises(ValueError,match='скрывать'):
        validate_candidate(code,candidate)


def test_no_allocation_contract_rejects_variable_length_scratch_array():
    code=source('s452')
    candidate=apply_response(code,'float s452(int n,void* arg_info){float temp[n];for(int i=0;i<n;++i){temp[i]=float(i+1);a[i]=b[i]+c[i]*temp[i];}tsvc_observed_scalar=0;return 0;}',[],validate=False)
    with pytest.raises(ValueError,match='массив'):
        validate_candidate(code,candidate)


def test_original_storage_wrapper_preserves_numeric_bodies_and_detects_wrong_store():
    from Backend.tsvc_storage import wrapper_with_globals
    code=source('va');case=source_case(code)
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002)
    bad=apply_response(code,'float va(int n,void* arg_info){for(int i=0;i<n;++i)a[i]=b[i]+1;tsvc_observed_scalar=0;return 0;}',[])
    wrapper=wrapper_with_globals(code,bad,case,engine)
    assert 'alignas(64) real_t a[32000]' in wrapper
    assert 'reference::a=s.arrays[0]' not in wrapper
    assert wrapper.index('load_candidate(s,n,offset);else load_reference(s,n,offset);') < wrapper.index('auto begin=std::chrono')
    config=CompilerConfig('GCC','g++',FLAGS)
    result=engine._compile_and_run(wrapper,config,'g++',run_arguments=[['40','0','17','0','0']],run_case_ids=['global_fault'],measure_performance=False)
    assert not result['valid'] and result['mismatches']>0


def test_legacy_kernel_global_storage_bridge_checks_original_function_outputs():
    from Backend.tsvc_storage import legacy_wrapper_with_globals
    code='void copy(float* __restrict a,float* __restrict b,int n){for(int i=0;i<n;++i)a[i]=b[i];}'
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002)
    config=CompilerConfig('GCC','g++',FLAGS)
    for candidate,valid in [(code,True),(code.replace('a[i]=b[i]','a[i]=b[i]+1'),False)]:
        wrapper=legacy_wrapper_with_globals(code,candidate,source('s212'),engine)
        assert code in wrapper and candidate in wrapper
        result=engine._compile_and_run(wrapper,config,'g++',run_arguments=[['40','0','17','0','0']],run_case_ids=['legacy_global'],measure_performance=False)
        assert result['valid'] is valid


@pytest.mark.parametrize('name,mutation,buffer',[
    ('s1421',lambda code:code.replace('xx = &b[n/2];','real_t* xx = &b[n/2];'),'global_xx'),
    ('va',lambda code:code.replace('tsvc_observed_scalar = 0.;',''),'dummy_scalar')])
def test_verifier_observes_global_alias_and_missing_scalar_assignment(name,mutation,buffer):
    code=source(name);candidate=mutation(code)
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002)
    wrapper=build_wrapper(code,candidate,source_case(code),engine)
    result=engine._compile_and_run(wrapper,CompilerConfig('GCC','g++',FLAGS),'g++',
        run_arguments=[['40','0','17','0','0']],run_case_ids=['global_state_fault'],measure_performance=False)
    assert result['valid'] is False
    assert result['cases'][0]['counterexample']['first_buffer']==buffer

@pytest.mark.parametrize('name',['s119','s151','s161','s242','s4116','s481','va','vbor'])
def test_context_contract_and_headers_preserve_exact_target(name):
    code=source(name)
    assert validate_candidate(code,code)==[]
    _,fn,_=function_contract(code)
    assert fn.spelling==name
    assert harness_contract(code)['kind']=='tsvc_context'
    candidate=apply_response(code,code.split('// ISAC_TSVC_KERNEL_BEGIN\n')[1],['immintrin.h'])
    assert function_contract(candidate)[1].spelling==name

def test_context_and_reference_cannot_be_mutated():
    code=source('s151')
    with pytest.raises(ValueError):validate_candidate(code,code.replace('tsvc_n-1','tsvc_n-2'))
    with pytest.raises(ValueError):harness_contract(code.replace('s151s(a, b,  1)','s151s(a, b,  2)'))
    with pytest.raises(ValueError):validate_candidate(code,code+'\nint another(){return 1;}')

def test_argument_objects_use_the_same_cpp_record_type():
    case=source_case(source('s242'))
    declaration,_=argument_code(case,'reference')
    assert 'reference::tsvc_args_s242' in declaration
    assert 'struct Args' not in declaration
    assert '1.0f, 2.0f' in declaration
    case=source_case(source('s272'))
    assert 'std::memcpy' in argument_code(case,'reference')[0]

def test_prefix_initialization_and_original_return_are_preserved():
    code=source('s315')
    assert 'a[i] = (i * 7) % n' in code
    assert 'tsvc_observed_scalar = chksum;' in code
    assert 'return index + x + 1;' in code
    assert source_case(code)['legacy_adapter_equivalent'] is False

def test_fresh_inputs_are_reproducible_and_respect_source_domain():
    case=source_case(source('s4116'))
    a=verification_cases(case,256)
    assert a==verification_cases(case,256)
    assert a!=verification_cases(case,256,9)
    assert len(a)==256
    assert all(280<=int(args[0])<=32000 and int(args[0])%40==0 for _,args in a)
    assert {args[3] for _,args in a}=={str(i) for i in range(6)}

def test_native_verifier_detects_missing_output_and_overread():
    code=source('va');case=source_case(code)
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002)
    config=CompilerConfig('GCC -O3','g++',FLAGS)
    candidate=apply_response(code,'float va(int n, void* arg_info) {return 0.0f;}',[])
    wrapper=build_wrapper(code,candidate,case,engine)
    result=engine._compile_and_run(wrapper,config,'g++',run_arguments=[['40','0','17','0','0']],run_case_ids=['missing_output'],measure_performance=False)
    assert result['valid'] is False
    assert result['mismatches']>0
    # Deliberate verifier fault-injection, never supplied as a model candidate.
    candidate=apply_response(code,'float va(int n, void* arg_info) { a[n]=b[n]; return 0.0f; }',[])
    wrapper=build_wrapper(code,candidate,case,engine)
    from Backend.benchmarker import BenchmarkStageError
    asan=CompilerConfig('g++ ASan','g++',('-O1','-std=c++17','-mavx2','-fsanitize=address','-fno-pie','-no-pie'))
    with pytest.raises(BenchmarkStageError,match='execution failed'):
        engine._compile_and_run(wrapper,asan,'g++',run_arguments=[['40','0','17','0','0']],run_case_ids=['overread'],measure_performance=False)

def test_simd_evidence_excludes_unrelated_immutable_helper():
    code=source('s151')
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002)
    evidence=compiler_evidence(engine,code)
    assert evidence['assembly_compile_ok']
    assert 'immutable helpers excluded' in evidence['scope']


def test_matrix_storage_has_real_row_objects_and_checks_last_cell():
    code=source('s231');case=source_case(code)
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002)
    wrapper=build_wrapper(code,code,case,engine)
    assert 'struct MatrixBlock {float rows[256][256];}' in wrapper
    assert 'reference::aa=s.matrices[0].data->rows;' in wrapper
    assert 'reinterpret_cast<float(*)[256]>' not in wrapper
    args=[['280','7','17','0','0']]
    for config in [CompilerConfig('ASan','g++',('-O1','-mavx2','-std=c++17','-fsanitize=address','-fno-pie','-no-pie')),
                   CompilerConfig('UBSan','g++',('-O1','-mavx2','-std=c++17','-fsanitize=undefined','-fno-sanitize-recover=all'))]:
        result=engine._compile_and_run(wrapper,config,'g++',run_arguments=args,run_case_ids=['typed_matrix_skew'],measure_performance=False)
        assert result['valid']
    # Verifier fault injection, never a model candidate or transformation.
    mutated=code.replace('return 0.;','aa[255][255] += 1.0f; return 0.;')
    result=engine._compile_and_run(build_wrapper(code,mutated,case,engine),CompilerConfig('GCC','g++',FLAGS),'g++',
        run_arguments=args,run_case_ids=['last_matrix_cell'],measure_performance=False)
    assert not result['valid'] and result['mismatches']>0

def test_simd_objective_uses_vector_generation_contract():
    from Backend.generation_client import GenerationClient, CPP_VECTOR_SYSTEM_PROMPT, CPP_PROMPT_MARKER
    prompt=CPP_PROMPT_MARKER+json.dumps({'MODEL_INTERFACE':'cpp_dialogue_v1','SEARCH_OBJECTIVE':'simd_transformation'})
    assert GenerationClient.system_prompt(prompt)==CPP_VECTOR_SYSTEM_PROMPT

def test_standard_gather_macro_is_allowed_without_arbitrary_builtins():
    code='void f(float* a,const float* b,const int* indices,int n) {for(int i=0;i<n;++i)a[i]=b[indices[i]];}'
    candidate='#include <immintrin.h>\nvoid f(float* a,const float* b,const int* indices,int n) {for(int i=0;i+8<=n;i+=8){__m256i k=_mm256_loadu_si256((const __m256i*)(indices+i));__m256 v=_mm256_i32gather_ps(b,k,4);_mm256_storeu_ps(a+i,v);}}'
    assert validate_candidate(code,candidate)==[]
    with pytest.raises(ValueError):validate_candidate(code,candidate.replace('_mm256_i32gather_ps(b,k,4)','__builtin_assume_aligned(b,32)'))

def test_context_prompt_separates_replacement_from_immutable_environment():
    from Backend.generation_client import GenerationClient, CPP_PROMPT_MARKER
    from Backend.evidence_study import study_prompt
    code=source('s242')
    session={'source':code,'evidence':{'loops':[{'id':'loop_1','function':'s242','line':50}]},
        'selected_loop':'loop_1','harness_contract':harness_contract(code),'attempts':[],
        'max_attempts':20,'study_seed':1001,'success_objective':'simd_transformation'}
    prompt=study_prompt(session,'code_counterexample')
    data=GenerationClient.prompt_data(prompt)
    assert data['SOURCE'].startswith('float s242(')
    assert 'void s151s' not in data['SOURCE']
    assert 'void s151s' in data['IMMUTABLE_ENVIRONMENT']
    assert 'never redeclare' in GenerationClient.system_prompt(prompt)
    content=GenerationClient.messages(prompt)[1]['content']
    assert 'only this function is replaced' in content

def test_whole_tu_reply_can_only_copy_immutable_declarations():
    from Backend.generation_client import GenerationClient
    original=source('s451')
    raw=original.replace('// ISAC_TSVC_CONTEXT_V1: immutable environment; arrays are bound by the runner.\n','').replace('// ISAC_TSVC_KERNEL_BEGIN\n','')
    reply={'raw_response':'```cpp\n#include <immintrin.h>\n'+raw+'```','finish_reason':'stop','usage':{}}
    parsed=GenerationClient.parse_cpp(reply,original)
    assert parsed.function==original.split('// ISAC_TSVC_KERNEL_BEGIN\n')[1].strip()
    assert parsed.headers==['immintrin.h']
    with pytest.raises(ValueError):GenerationClient.parse_cpp({**reply,'raw_response':reply['raw_response'].replace('return a*b','return a+b')},original)
    with pytest.raises(ValueError):GenerationClient.parse_cpp({**reply,'raw_response':reply['raw_response'].replace('float s451','int forbidden_global;\nfloat s451')},original)
