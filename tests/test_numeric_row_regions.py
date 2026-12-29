from pathlib import Path
import shutil,subprocess
import pytest
from Backend.numeric_discovery import CompilationContext,discover_numeric_loops
from Backend.numeric_row_regions import discover_row_regions,region_candidate
from Backend.numeric_harness import select_harness_function,build_function_harness,compare_observables
from Backend.numeric_row_profile import streaming_row_profile

ROOT=Path(__file__).resolve().parents[1]
BASE=(ROOT/'examples/e41_leading_vectors.cpp').read_text()
CONTEXT=CompilationContext(('-x','c++','-std=c++17'),'.','test')

def discover(tmp_path,source):
    path=tmp_path/'input.cpp';path.write_text(source)
    return path,discover_row_regions(path,CONTEXT)

def test_real_compilation_directory_resolves_relative_includes(tmp_path):
    project=tmp_path/'project';(project/'include').mkdir(parents=True);(project/'src').mkdir()
    (project/'include'/'types.hpp').write_text('using Numeric = double;\n')
    path=project/'src'/'kernel.cpp';path.write_text('#include "types.hpp"\n'+BASE.replace('double','Numeric'))
    context=CompilationContext(('-x','c++','-std=c++17','-Iinclude'),str(project),'compile_commands')
    regions,refusals=discover_row_regions(path,context)
    assert len(regions)==1,refusals

def test_whole_translation_unit_surrounding_calls_namespace_return_preserved(tmp_path):
    source='int prepare(int x){return x;}\nnamespace n {\n'+BASE.replace('void apply_householder','int apply_householder')+'\n}\n'
    # Actual function name is immaterial; replace its return type and tail.
    source=source.replace('void householder_rows','int householder_rows')
    pos=source.rfind('}') # namespace closing; insert return before function closing
    before=source[:pos];end=before.rfind('}');source=before[:end]+'return prepare(rows);\n'+before[end:]+source[pos:]
    path,(regions,refusals)=discover(tmp_path,source)
    assert len(regions)==1,refusals
    shape=regions[0]['shape']
    raw=source.encode()
    for variant in ('N1','N4','MVV'):
        code=region_candidate(source,regions[0],variant)
        assert raw[:shape.loop_offset] in code and raw[shape.end_offset:] in code
        assert b'return prepare(rows);' in code and b'ISAC_NUMERIC_ORIGINAL' in code

def test_boundary_locals_are_captured_at_entry_not_recomputed(tmp_path):
    source='int prepare(int x){return x;}\n'+BASE.replace('for (int row = 0;', 'const int count=prepare(rows);\n    for (int row = 0;').replace('row < rows','row < count')
    _,(regions,refusals)=discover(tmp_path,source)
    assert len(regions)==1,refusals
    assert dict(regions[0]['shape'].role_expressions)['rows']==('parameter','count')
    code=region_candidate(source,regions[0],'N4')
    assert code.count(b'const int count=prepare(rows);')==1

def test_literal_start_and_square_geometry_without_independent_dimensions(tmp_path):
    source=BASE.replace('int i = start','int i = 0').replace('row < rows','row < n')
    _,(regions,refusals)=discover(tmp_path,source)
    assert len(regions)==1,refusals
    assert regions[0]['shape'].kernel_ir.reduction_start==('constant',0)
    assert dict(regions[0]['shape'].role_expressions)['rows']==('parameter','n')

def test_mutable_global_pointer_is_not_treated_as_an_automatic_boundary(tmp_path):
    source='double* global_matrix;\n'+BASE.replace('matrix[row * lda + i]','global_matrix[row * lda + i]')
    _,(regions,_)=discover(tmp_path,source)
    assert not regions

@pytest.mark.parametrize('preparation',[
    'matrix = other;','double*& escaped=matrix; escaped=other;','double* local=matrix; matrix=other;'
])
def test_redirected_parameter_cannot_inflate_owned_streaming_working_set(tmp_path,preparation):
    source=BASE.replace('double gamma)', 'double gamma, double* other)').replace('for (int row = 0;',preparation+'\nfor (int row = 0;')
    _,(regions,refusals)=discover(tmp_path,source)
    assert len(regions)==1,refusals
    assert not regions[0]['owned_parameter_roots']

def test_proved_inner_row_pointer_keeps_public_owned_root(tmp_path):
    source=BASE.replace('double scalar = 0.0;', 'double* current=matrix+row*lda;\n        double scalar=0.0;').replace('matrix[row * lda + i]','current[i]')
    _,(regions,refusals)=discover(tmp_path,source)
    assert len(regions)==1,refusals
    assert regions[0]['owned_parameter_roots'] and regions[0]['shape'].kernel_ir.matrix.parameter=='matrix'

def test_volatile_typedef_reduction_is_rejected(tmp_path):
    source='using Sum=volatile double;\n'+BASE.replace('double scalar','Sum scalar')
    _,(regions,_)=discover(tmp_path,source)
    assert not regions

@pytest.mark.parametrize('mutation',[
    lambda s:s.replace('scalar *= gamma;','scalar *= gamma; gamma += 1;'),
    lambda s:s.replace('double scalar = 0.0;','static double scalar = 0.0;'),
    lambda s:s.replace('scalar *= gamma;','scalar *= gamma; unknown();'),
    lambda s:s.replace('row * lda + i','row * lda + i + row * i'),
])
def test_region_dependence_near_matches_refused(tmp_path,mutation):
    _,(regions,_)=discover(tmp_path,mutation(BASE))
    assert not regions

@pytest.mark.skipif(not shutil.which('g++'),reason='native compiler unavailable')
def test_whole_function_observation_and_windows_all_banks_executed(tmp_path):
    source='int prepare(int x){return x;}\nnamespace actual {\n'+BASE+'\n}\n'
    path,(regions,refusals)=discover(tmp_path,source);assert len(regions)==1,refusals
    inventory=discover_numeric_loops(path,CONTEXT);fn=select_harness_function(inventory,'c++')
    harness,_=build_function_harness(str(path),fn,'c++');hp=tmp_path/'harness.cpp';hp.write_text(harness)
    outputs={}
    for label,raw in [('original',source.encode()),('N4',region_candidate(source,regions[0],'N4'))]:
        path.write_bytes(raw);exe=tmp_path/label
        subprocess.run(['g++','-std=c++17','-O3','-mavx2','-ffp-contract=off',str(hp),'-o',str(exe)],check=True,capture_output=True)
        def run(window=None):
            args=['33','1','0','0','5','verify_batch']+(['-1',*map(str,window)] if window else [])
            return subprocess.run([str(exe),*args],check=True,capture_output=True,text=True).stdout
        full=run();a=run((0,2));b=run((2,3))
        assert 'BANK:4' in full and 'BANK:4' in b and 'BANK:4' not in a
        outputs[label]=(a,b)
    assert all(compare_observables(a,b)['correct'] for a,b in zip(outputs['original'],outputs['N4']))

def test_streaming_plan_uses_touched_distinct_elements_not_padding(tmp_path,monkeypatch):
    path,(regions,_)=discover(tmp_path,BASE)
    inventory=discover_numeric_loops(path,CONTEXT);fn=select_harness_function(inventory,'c++')
    class Experiment: pass
    exp=Experiment();exp.fn=fn;exp.row_regions=regions;exp.inventory=inventory
    monkeypatch.setattr('Backend.numeric_row_profile.llc_size_bytes',lambda:32*1024**2)
    profile,plan=streaming_row_profile(exp,{'n':33,'offset':0,'alias':0,'seed':1},200000,{'batch_count':2})
    assert profile is not None,plan
    assert plan['touched_bytes_lower_bound']>=4*plan['llc_bytes']
    assert plan['touched_bytes_per_input_lower_bound']==(33+1)*33*8
    exp.fn={**fn,'program_harness':True}
    assert streaming_row_profile(exp,{'n':33},1,{})[0] is None

def test_opaque_surrounding_call_needs_separate_streaming_observer(tmp_path,monkeypatch):
    path,(regions,_)=discover(tmp_path,BASE)
    inventory=discover_numeric_loops(path,CONTEXT);fn=select_harness_function(inventory,'c++')
    class Experiment:pass
    exp=Experiment();exp.fn={**fn,'callees':['opaque']};exp.row_regions=regions
    exp.inventory={**inventory,'function_records':[exp.fn]}
    profile,plan=streaming_row_profile(exp,{'n':33,'offset':0,'alias':0,'seed':1},1,{'batch_count':2})
    assert profile is None and plan['reason']=='opaque_call_requires_streaming_observer'

def test_const_pointer_does_not_prove_deep_global_storage_immutable(tmp_path):
    source='double global_data[2048];\ndouble* const constant_pointer=global_data;\nvoid prepare(double* p){constant_pointer[0]+=p[0];}\n'+BASE.replace('for (int row = 0;', 'prepare(matrix);\nfor (int row = 0;')
    path,(regions,refusals)=discover(tmp_path,source);assert len(regions)==1,refusals
    inventory=discover_numeric_loops(path,CONTEXT);fn=select_harness_function(inventory,'c++')
    helper=next(f for f in inventory['function_records'] if f['name']=='prepare')
    assert not helper['streaming_state_safe']
    class Experiment:pass
    exp=Experiment();exp.fn=fn;exp.inventory=inventory;exp.row_regions=regions
    profile,plan=streaming_row_profile(exp,{'n':33,'offset':0,'alias':0,'seed':1},1,{'batch_count':2})
    assert profile is None and plan['reason']=='stateful_call_requires_streaming_observer'

@pytest.mark.skipif(not hasattr(__import__('os'),'chown'),reason='runner-only experiment')
def test_row_function_priority_and_frozen_function_override(tmp_path):
    from Backend.egunov_optimizer import NumericExperiment
    distract='double distract(double*x,int n){'+''.join('for(int i=0;i<n;++i){x[i]*=0.9;}' for _ in range(5))+'return x[0];}\n'
    path,_=discover(tmp_path,distract+BASE)
    inventory=discover_numeric_loops(path,CONTEXT)
    fn=next(f for f in inventory['function_records'] if f['name']=='distract')
    exp=NumericExperiment(path,CONTEXT,tmp_path/'automatic')
    assert exp.fn['name']=='householder_rows' and exp.row_regions
    frozen=NumericExperiment(path,CONTEXT,tmp_path/'frozen',function_usr=fn['usr'])
    assert frozen.fn['name']=='distract' and not frozen.row_regions

@pytest.mark.skipif(not shutil.which('g++'),reason='native compiler unavailable')
def test_native_streaming_observer_checks_inactive_storage_and_fast_execution(tmp_path,monkeypatch):
    from Backend.numeric_row_batch import build_streaming_verifier
    path,(regions,_)=discover(tmp_path,BASE)
    fn=select_harness_function(discover_numeric_loops(path,CONTEXT),'c++')
    class Experiment:pass
    exp=Experiment();exp.fn=fn;exp.row_regions=regions;exp.raw=BASE.encode();exp.directory=tmp_path;exp.original_path=path;exp.inventory=discover_numeric_loops(path,CONTEXT)
    monkeypatch.setattr('Backend.numeric_row_profile.llc_size_bytes',lambda:32*1024**2)
    profile,_=streaming_row_profile(exp,{'n':33,'offset':0,'alias':0,'seed':1},200000,{'batch_count':2})
    profile={**profile,'batch_count':3}
    raw=region_candidate(BASE,regions[0],'N4',profile=profile)
    for damaged in (False,True):
        modified=raw
        if damaged:
            end=modified.rfind(b'}');modified=modified[:end]+b'\nmatrix[1370]=0.0;\n'+modified[end:]
        code,_=build_streaming_verifier(exp,modified,profile,'rows_N4_test')
        hp=tmp_path/'verify.cpp';hp.write_text(code);exe=tmp_path/'verify'
        subprocess.run(['g++','-std=c++17','-O3','-mavx2','-ffp-contract=off',str(hp),'-o',str(exe)],check=True,capture_output=True)
        trial=subprocess.run([str(exe)],capture_output=True,text=True)
        if damaged:assert trial.returncode==84
        else:assert trial.returncode==0 and 'ISAC_STREAM_VERIFIED:3:3:0' in trial.stdout

@pytest.mark.skipif(not shutil.which('g++'),reason='native compiler unavailable')
def test_multiple_regions_measure_and_observe_the_selected_memory_profile(tmp_path,monkeypatch):
    from Backend.egunov_optimizer import NumericExperiment
    from Backend.numeric_row_batch import build_streaming_verifier
    _,(regions,_)=discover(tmp_path,BASE)
    shape=regions[0]['shape'];raw=BASE.encode()
    loop=raw[shape.loop_offset:shape.end_offset].decode()
    source=raw[:shape.loop_offset].decode()+loop.replace('row < rows','row < 2')+'\n'+loop+raw[shape.end_offset:].decode()
    path=tmp_path/'two.cpp';path.write_text(source)
    exp=NumericExperiment(path,CONTEXT,tmp_path/'experiment')
    assert len(exp.row_regions)==2
    monkeypatch.setattr('Backend.numeric_row_profile.llc_size_bytes',lambda:1024)
    profile,plan=streaming_row_profile(exp,{'n':33,'offset':0,'alias':0,'seed':1},1000,{})
    assert profile is not None,plan
    assert profile['region_offset']==exp.row_regions[1]['shape'].loop_offset
    offered=list(exp.candidate_portfolio(profile))
    assert len(offered)==3 and all(label.endswith('_'+str(profile['region_offset'])) for label,_ in offered)
    label,generate=offered[0];code,_=build_streaming_verifier(exp,generate(),profile,label)
    hp=tmp_path/'paired.cpp';hp.write_text(code);exe=tmp_path/'paired'
    subprocess.run(['g++','-std=c++17','-O2','-mavx2','-ffp-contract=off',str(hp),'-o',str(exe)],check=True,capture_output=True)
    trial=subprocess.run([str(exe)],capture_output=True,text=True)
    assert trial.returncode==0,trial.stderr
    assert f'ISAC_STREAM_VERIFIED:{profile["batch_count"]}:{profile["batch_count"]}:0' in trial.stdout

