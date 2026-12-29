from pathlib import Path
import shutil,subprocess
import pytest
from Backend.numeric_discovery import CompilationContext,discover_numeric_loops
from Backend.numeric_row_regions import discover_row_regions,region_candidate
from Backend.numeric_harness import select_harness_function,build_function_harness,compare_observables
from Backend.numeric_row_profile import streaming_row_profile

CONTEXT=CompilationContext(('-x','c++','-std=c++17'),'.','test')
SOURCE='''#include <array>
namespace numerical {
double dot(const std::array<double,33>& x,const std::array<double,33>& y,const int& n){
 double sum=0; for(int i=0;i<n;++i){sum+=x[i]*y[i];} return sum;
}
}
'''

def discover(tmp_path,source=SOURCE):
    path=tmp_path/'input.cpp';path.write_text(source)
    regions,refusals=discover_row_regions(path,CONTEXT)
    return path,regions,refusals

@pytest.mark.parametrize('dtype',['float','double'])
def test_typed_dot_phase_and_surrounding_translation_unit_preserved(tmp_path,dtype):
    source=SOURCE.replace('double',dtype)
    _,regions,refusals=discover(tmp_path,source)
    assert len(regions)==1,refusals
    region=regions[0];shape=region['shape']
    assert region['family']=='dot' and region['owned_parameter_roots']
    assert shape.scalar_type==dtype and shape.kernel_ir.phases==('dot',)
    for variant in ('N1','N4','MVV'):
        code=region_candidate(source,region,variant)
        assert source.encode()[:shape.loop_offset] in code
        assert source.encode()[shape.end_offset:] in code
        assert b'ISAC_DOT_PHASE' in code

@pytest.mark.parametrize('mutation',[
    lambda s:s.replace('sum+=x[i]*y[i];','sum+=x[i]*y[i]; sum+=1;'),
    lambda s:s.replace('return sum;','return sum+1;'),
    lambda s:s.replace('double sum=0;','static double sum=0;'),
    lambda s:s.replace('i<n','i<=n'),
    lambda s:s.replace('x[i]*y[i]','x[i]*x[i]'),
    lambda s:s.replace('const int& n','volatile int& n'),
    lambda s:s.replace('sum+=x[i]*y[i]','sum+=x[i+1]*y[i]'),
])
def test_effects_and_unproved_dot_near_matches_refused(tmp_path,mutation):
    assert not discover(tmp_path,mutation(SOURCE))[1]

def test_streaming_fixed_arrays_count_only_referenced_elements(tmp_path,monkeypatch):
    path,regions,_=discover(tmp_path)
    inventory=discover_numeric_loops(path,CONTEXT);fn=select_harness_function(inventory,'c++')
    class Experiment:pass
    exp=Experiment();exp.fn=fn;exp.inventory=inventory;exp.row_regions=regions
    monkeypatch.setattr('Backend.numeric_row_profile.llc_size_bytes',lambda:8*1024**2)
    profile,plan=streaming_row_profile(exp,{'n':10,'seed':1,'offset':0,'alias':0},1000,{})
    assert profile is not None,plan
    assert plan['touched_bytes_per_input_lower_bound']==160
    assert plan['batch_count']==209716
    assert plan['touched_bytes_lower_bound']>=4*plan['llc_bytes']
    assert plan['allocated_bytes_lower_bound']>plan['touched_bytes_lower_bound']
    harness,meta=build_function_harness(str(path),fn,'c++',consume_return=True)
    assert 'consume_result(invoke(bank[b]->arg0' in harness
    assert meta['return_consumed_in_timing']

def test_user_specialization_is_not_a_standard_library_memory_proof(tmp_path):
    special='''namespace std {template<>struct array<double,33>{
 double values[33]; const double& operator[](unsigned long i)const{return values[i];}
 const double* data()const{return values;}
};}
'''
    source=SOURCE.replace('namespace numerical {',special+'namespace numerical {')
    assert not discover(tmp_path,source)[1]

@pytest.mark.skipif(not shutil.which('g++'),reason='native compiler unavailable')
@pytest.mark.parametrize('dtype',['float','double'])
def test_native_all_variants_bounds_and_array_storage(tmp_path,monkeypatch,dtype):
    from Backend.numeric_row_batch import build_streaming_verifier
    source=SOURCE.replace('double',dtype);path,regions,_=discover(tmp_path,source)
    inventory=discover_numeric_loops(path,CONTEXT);fn=select_harness_function(inventory,'c++')
    class Experiment:pass
    exp=Experiment();exp.fn=fn;exp.inventory=inventory;exp.row_regions=regions;exp.raw=source.encode();exp.directory=tmp_path;exp.original_path=path
    monkeypatch.setattr('Backend.numeric_row_profile.llc_size_bytes',lambda:1024)
    for variant in ('N1','N4','MVV'):
        original_harness,_=build_function_harness(str(path),fn,'c++')
        hp=tmp_path/'original.cpp';hp.write_text(original_harness);original_exe=tmp_path/'original'
        subprocess.run(['g++','-std=c++17','-O2','-mavx2',str(hp),'-o',str(original_exe)],check=True,capture_output=True)
        references={n:subprocess.run([str(original_exe),str(n),'1'],capture_output=True,text=True,check=True).stdout for n in (0,1,7,8,9,16,31,32,33)}
        candidate=region_candidate(source,regions[0],variant)
        path.write_bytes(candidate);exe=tmp_path/'candidate'
        subprocess.run(['g++','-std=c++17','-O2','-mavx2','-ffp-contract=off','-fsanitize=address,undefined','-fno-pie','-no-pie',str(hp),'-o',str(exe)],check=True,capture_output=True)
        for n in (0,1,7,8,9,16,31,32,33):
            trial=subprocess.run([str(exe),str(n),'1'],capture_output=True,text=True,check=True)
            assert compare_observables(references[n],trial.stdout)['correct']
        path.write_text(source)
        profile,_=streaming_row_profile(exp,{'n':33,'seed':1,'offset':0,'alias':0},1000,{})
        profile={**profile,'batch_count':3}
        raw=region_candidate(source,regions[0],variant,profile=profile)
        code,_=build_streaming_verifier(exp,raw,profile,'rows_'+variant)
        hp=tmp_path/'paired.cpp';hp.write_text(code);exe=tmp_path/'paired'
        subprocess.run(['g++','-std=c++17','-O2','-mavx2','-ffp-contract=off',str(hp),'-o',str(exe)],check=True,capture_output=True)
        trial=subprocess.run([str(exe)],capture_output=True,text=True)
        assert trial.returncode==0,trial.stderr
        assert 'ISAC_STREAM_VERIFIED:3:3:0' in trial.stdout
