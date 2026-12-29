import shutil
import subprocess
import pytest
from Backend.numeric_discovery import CompilationContext
from Backend.numeric_kernel_patterns import discover_kernel_patterns
from Backend.numeric_phase_codegen import generate_phase
from eval.measure_phase_kernels import lower_pattern,build_harness,touched_elements


def kernel(tmp_path,source):
    path=tmp_path/'input.c';path.write_text(source)
    p=discover_kernel_patterns(path,CompilationContext(('-x','c','-std=c99'),str(tmp_path)))['patterns'][0]
    p['reduction_order']='original scalar chain; SIMD terms'
    return lower_pattern(p,source,33)


def test_mask_and_repeated_inputs_count_only_distinct_used_values(tmp_path):
    k=kernel(tmp_path,'double f(double*x,int n,int row){double s=0;for(int i=0;i<n;i++)if(i!=row)s+=x[i]*x[i];return s;}')
    assert len(k['layout'])==1
    assert k['layout'][0]['stride']==1
    assert touched_elements(k)==32


def test_column_stride_is_retained_and_independent_banks_interleave_disjoint_cells(tmp_path):
    k=kernel(tmp_path,'double f(double A[20][51],double*x,int n,int col){double s=0;for(int i=0;i<n;i++)s+=A[i][col]*x[i];return s;}')
    assert [x['stride'] for x in k['layout']]==[51,1]
    n=33;stride=51;seen=set()
    for case in range(105):
        addresses={(case//stride)*n*stride+case%stride+i*stride for i in range(n)}
        assert not addresses&seen
        seen|=addresses
    assert len(seen)==105*n


def test_parts_do_not_change_the_production_candidate(tmp_path):
    k=kernel(tmp_path,'double f(double*x,double*y,int n){double s=1;for(int i=0;i<n;i++)s+=x[i]*y[i];return s;}')
    plain=generate_phase(k['loop'],k['plan'],'MVV');parts={}
    assert generate_phase(k['loop'],k['plan'],'MVV',parts=parts)==plain
    assert '_mm_malloc' in parts['preparation']
    assert '_mm_free' in parts['release']
    assert '_mm_malloc' not in parts['compute']


def test_dynamic_column_stride_is_an_explicit_benchmark_geometry(tmp_path):
    source='double f(double**A,double*x,int n,int col){double s=0;for(int i=0;i<n;i++)s+=A[i][col]*x[i];return s;}'
    path=tmp_path/'input.c';path.write_text(source)
    p=discover_kernel_patterns(path,CompilationContext(('-x','c','-std=c99'),str(tmp_path)))['patterns'][0]
    k=lower_pattern(p,source,33,column_stride=4096)
    assert [x['stride'] for x in k['layout']]==[4096,1]
    assert touched_elements(k)==66


@pytest.mark.skipif(not shutil.which('g++'),reason='native compiler required')
@pytest.mark.parametrize('source',[
    'double f(double*x,double*y,int n){double s=1;for(int i=0;i<n;i++)s+=x[i]*y[i];return s;}',
    'void f(float*x,float*y,int n){for(int i=0;i<n;i++)x[i]-=0.5f*y[i];}',
])
def test_mvv_core_and_total_observe_the_same_update_or_reduction(tmp_path,source):
    k=kernel(tmp_path,source);path=tmp_path/'kernel.cpp';path.write_text(build_harness(k));exe=tmp_path/'test'
    built=subprocess.run(['g++','-std=c++17','-O1','-mavx2','-ffp-contract=off','-fsanitize=address,undefined','-fno-pie','-no-pie',str(path),'-o',str(exe)],capture_output=True,text=True)
    assert built.returncode==0,built.stderr
    for variant in (1,2,3,4):
        run=subprocess.run([str(exe),'33','7',str(variant),'verify','1'],capture_output=True,text=True)
        assert run.returncode==0,run.stdout+run.stderr


@pytest.mark.skipif(not shutil.which('g++'),reason='native compiler required')
@pytest.mark.parametrize('fault',['negative_zero','unchanged_input'])
def test_validator_rejects_signed_zero_and_small_readonly_corruption(tmp_path,fault):
    k=kernel(tmp_path,'void f(double*x,double*y,int n){for(int i=0;i<n;i++)y[i]=-x[i];}')
    body=build_harness(k)
    if fault=='negative_zero':
        # Make an actual written zero and corrupt only its sign after N1.
        body=body.replace('funcs[which](banks[k],n);','banks[k].v[0][0]=reference[k].v[0][0]=0;kb_original(reference[k],n);funcs[which](banks[k],n);banks[k].v[1][0]=0;')
    else:
        # Below the relative tolerance, but an input that was never written
        # by the original kernel must remain bit-for-bit unchanged.
        body=body.replace('funcs[which](banks[k],n);','funcs[which](banks[k],n);uint64_t damaged;memcpy(&damaged,banks[k].v[0],8);damaged^=1;memcpy(banks[k].v[0],&damaged,8);')
    path=tmp_path/'fault.cpp';path.write_text(body);exe=tmp_path/'fault'
    built=subprocess.run(['g++','-std=c++17','-O2','-mavx2','-ffp-contract=off',str(path),'-o',str(exe)],capture_output=True,text=True)
    assert built.returncode==0,built.stderr
    run=subprocess.run([str(exe),'33','7','1','verify','1'],capture_output=True,text=True)
    assert run.returncode==6,run.stdout+run.stderr
    assert 'MEMORY_FAIL' in run.stdout
