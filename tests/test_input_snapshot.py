"""Offline snapshot parsing and wrapper syntax checks; no kernels or LLM run."""
import json
import shutil
import subprocess

import pytest

from Backend.benchmarker import BenchmarkEngine, validate_benchmark_source
from Backend.candidate_patch import harness_contract
from Backend.generated_matrix import build_wrapper
from Backend.verification_feedback import execution_failure, locate_difference, parse_replay


def snapshot():
    return {'version':'input_snapshot_v1','byte_order':'little', 'parameters':{'n':'3'},
        'pointers':{'output':{'buffer_id':'storage','offset_elements':1},
                    'input':{'buffer_id':'storage','offset_elements':0}},
        'buffers':{'storage':{'element_type':'double','length_elements':4,'truncated':False,
            'values':['0','-0','nan','1'],'object_bytes_hex':['0000000000000000','0000000000000080','000000000000f87f','000000000000f03f']}}}


def test_crash_keeps_exact_pre_execution_input_without_polluting_error_log():
    data = snapshot()
    log = '__HPC_REPLAY__ '+json.dumps(data)+'\nERROR: AddressSanitizer: heap-buffer-overflow\nREAD of size 32\n#0 in candidate::kernel\n'
    failure = execution_failure(log, 'GCC ASan','small',['3','5','0'])
    assert failure['kind'] == 'out_of_bounds' and failure['location'] == 'candidate'
    assert failure['replay'] == data
    assert '__HPC_REPLAY__' not in failure['raw_log']
    assert len(failure['replay']['buffers']['storage']['object_bytes_hex']) == 4


def test_difference_maps_to_all_aliased_parameters():
    counter = {'first_buffer':'storage','first_index':'2','first_actual':'-0'}
    result = locate_difference(counter,snapshot())
    assert result['parameter_locations'] == [{'parameter':'output','index_from_pointer':1},
                                             {'parameter':'input','index_from_pointer':2}]
    assert counter == {'first_buffer':'storage','first_index':'2','first_actual':'-0'}


def test_absent_malformed_and_oversized_snapshots_do_not_invent_inputs():
    assert parse_replay('runtime error: broken') is None
    assert parse_replay('__HPC_REPLAY__ {broken') is None
    assert parse_replay('__HPC_REPLAY__ '+json.dumps({'version':'other'})) is None
    assert parse_replay('__HPC_REPLAY__ '+ 'x'*65536) is None


def test_truncated_snapshot_remains_explicitly_incomplete():
    data = snapshot()
    data['buffers']['storage'].update(length_elements=257,truncated=True)
    restored = parse_replay('__HPC_REPLAY__ '+json.dumps(data))
    assert restored['buffers']['storage']['truncated'] is True
    assert len(restored['buffers']['storage']['values']) == 4


MATRIX = '''void f(int stride,const float* v,float gain,int count,float* a,int begin,int end){
for(int r=0;r<count;++r){float s=0.0f;for(int j=begin;j<end;++j){s+=a[j*stride+r]*v[j];}
s*=gain;for(int j=begin;j<end;++j){a[j*stride+r]-=s*v[j];}}}'''


@pytest.mark.parametrize('dtype', ['double','float','int','matrix'])
def test_snapshot_wrapper_compiles_without_executing_function(tmp_path,dtype):
    compiler = shutil.which('g++')
    if compiler is None: pytest.skip('requires compiler for syntax-only check')
    engine = BenchmarkEngine()
    if dtype == 'matrix':
        wrapper = build_wrapper(MATRIX,MATRIX,harness_contract(MATRIX),engine)
        assert wrapper.index('__HPC_REPLAY__') < wrapper.index('original_call(ref.data')
    else:
        source = f'void f({dtype}* dst,const {dtype}* src,int length){{for(int i=0;i<length;++i)dst[i]=src[i];}}'
        sig = validate_benchmark_source(source)
        sig['single_size_parameter'] = 'length'
        wrapper = engine._generate_wrapper(source,source,sig)
        assert wrapper.index('__HPC_REPLAY__') < wrapper.index('baseline::f(')
    path = tmp_path/'snapshot.cpp'
    path.write_text(wrapper,encoding='utf-8')
    result = subprocess.run([compiler,'-std=c++17','-mavx2','-fsyntax-only',str(path)],capture_output=True,text=True)
    assert result.returncode == 0, result.stderr
