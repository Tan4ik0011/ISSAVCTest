from pathlib import Path
from types import SimpleNamespace
import subprocess
import pytest
from Backend.numeric_discovery import CompilationContext,discover_numeric_loops
from Backend.numeric_kernel_patterns import discover_kernel_patterns
from Backend.numeric_phase_codegen import prepare_phase,generate_phase_candidate
from Backend.numeric_phase_batch import streaming_phase_profile
from Backend.numeric_harness import select_harness_function
from Backend.numeric_row_batch import build_streaming_verifier

SOURCE='''#include <array>
double moments(std::array<double,33>&x,const std::array<double,33>&y,int n){
 double sx=1,sy=2,sxy=3,sxx=4;
 for(int i=0;i<n;++i){sx+=x[i];sy+=y[i];sxy+=x[i]*y[i];sxx+=x[i]*x[i];}
 for(int i=0;i<n;++i)x[i]-=0.5*y[i];
 return sx+sy+sxy+sxx;
}
'''


def experiment(tmp_path,source=SOURCE):
    path=tmp_path/'input.cpp';path.write_text(source)
    ctx=CompilationContext(('-x','c++','-std=c++17'),str(tmp_path))
    inventory=discover_numeric_loops(path,ctx);fn=select_harness_function(inventory,'c++')
    patterns=discover_kernel_patterns(path,ctx)['patterns']
    plans=[prepare_phase(p,source) for p in patterns]
    return SimpleNamespace(raw=source.encode(),fn=fn,phase_plans=plans,inventory=inventory,
                          language='c++',row_regions=[],directory=tmp_path,original_path=path)


def test_counts_distinct_referenced_elements_not_repeated_passes(tmp_path,monkeypatch):
    exp=experiment(tmp_path)
    monkeypatch.setattr('Backend.numeric_phase_batch.llc_size_bytes',lambda:32*1024**2)
    profile,plan=streaming_phase_profile(exp,{'n':33,'seed':1,'offset':0,'alias':0},{})
    assert profile,plan
    assert plan['touched_bytes_per_input_lower_bound']==2*33*8
    assert plan['touched_bytes_lower_bound']>=4*32*1024**2
    assert plan['allocated_bytes_lower_bound']<512*1024**2


@pytest.mark.parametrize('mutation',[
    lambda s:s.replace('double sx=1','if(n<20)return 0; double sx=1'),
    lambda s:s.replace('double sx=1','int bump=n++; double sx=1'),
    lambda s:s.replace('sx+=x[i]','if(i!=3)sx+=x[i]'),
    lambda s:s.replace('i<n','i<n-1'),
])
def test_conditional_mutating_or_partial_footprints_do_not_claim_full_n(tmp_path,mutation):
    exp=experiment(tmp_path,mutation(SOURCE))
    assert streaming_phase_profile(exp,{'n':33,'seed':1,'offset':0,'alias':0},{})[0] is None


@pytest.mark.parametrize('variant',['N1','N4','MVV'])
def test_native_whole_function_checks_all_storage_including_written_arrays(tmp_path,variant):
    exp=experiment(tmp_path)
    profile,plan=streaming_phase_profile(exp,{'n':33,'seed':1,'offset':0,'alias':0},{})
    assert profile,plan
    profile={**profile,'batch_count':3}
    raw=generate_phase_candidate(SOURCE,exp.phase_plans,variant)
    code,_=build_streaming_verifier(exp,raw,profile,'phases_'+variant)
    path=tmp_path/'paired.cpp';path.write_text(code);exe=tmp_path/'paired'
    for forced in (False,True):
        body=code
        if forced:
            import re
            body=re.sub(r'if\(isac_numeric_owned_\w*fast<\d+\)return 88;','',body)
        path.write_text(body)
        cmd=['g++','-std=c++17','-O1','-mavx2','-ffp-contract=off','-fsanitize=address,undefined','-fno-pie','-no-pie',str(path),'-o',str(exe)]
        if forced:cmd.insert(1,'-DISAC_NUMERIC_ORIGINAL=1')
        run=subprocess.run(cmd,capture_output=True,text=True);assert run.returncode==0,run.stderr
        run=subprocess.run([str(exe)],capture_output=True,text=True);assert run.returncode==0,run.stderr+run.stdout
        assert 'ISAC_STREAM_VERIFIED:3:' in run.stdout
