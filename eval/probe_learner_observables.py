"""Supplemental harness: original std::array output is passed by value.

The downloaded file stays byte-identical; only the harness entry point differs.
No replacement or mathematical repair is attempted.
"""
import json,os,tempfile
from pathlib import Path
from Backend.benchmarker import BenchmarkEngine
from Backend.checked_gramschmidt import ROOT,sha
def main():
    if not Path('/.dockerenv').exists():raise RuntimeError('isolated runner required')
    data=ROOT/'eval/learner_numeric_corpus';manifest=json.loads((data/'manifest.json').read_text())
    record=next(r for r in manifest['records'] if r['repo']=='TheAlgorithms/C-Plus-Plus')
    raw=(data/record['path']).read_bytes()
    if sha(raw)!=record['sha256']:raise ValueError('source changed')
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002);checks=[]
    with tempfile.TemporaryDirectory(prefix='isac-observable-') as directory:
        cwd=Path(directory);os.chown(cwd,10002,10002);(cwd/'verbatim.cpp').write_bytes(raw)
        harness='''#define main upstream_main
#include "verbatim.cpp"
#undef main
int main(){
 std::array<std::array<double,10>,20>A{{{{3,1}},{{2,2}}}},B{};
 numerical_methods::gram_schmidt::gram_schmidt(2,2,A,B);
 bool zero=true;for(const auto&row:B)for(double value:row)zero=zero&&value==0.0;
 std::cout<<"CALLER_OUTPUT_UNCHANGED="<<zero<<"\\n";
 return zero?0:2;
}
'''
        (cwd/'harness.cpp').write_text(harness)
        for name,compiler in (('GCC','g++'),('Clang','clang++')):
            for mode in ('optimized','asan_ubsan'):
                flags=['-O3'] if mode=='optimized' else ['-O1','-g','-fsanitize=address,undefined','-fno-pie','-no-pie','-fno-sanitize-recover=all']
                exe=cwd/'probe';compiled=engine._run_process([compiler,*flags,'-std=c++17',str(cwd/'harness.cpp'),'-o',str(exe)],cwd=cwd,timeout=45,cpu_limit=45,memory_limit=1536*1024*1024)
                if compiled.returncode:raise RuntimeError(compiled.stderr[-3000:])
                ran=engine._run_process([str(exe)],cwd=cwd,timeout=5,cpu_limit=5,memory_limit=None if mode=='asan_ubsan' else 1024*1024*1024)
                if ran.returncode or 'CALLER_OUTPUT_UNCHANGED=1' not in ran.stdout:raise ValueError('observable baseline contract changed')
                checks.append({'compiler':name,'mode':mode,'source_sha256':sha(raw),'output':ran.stdout,'caller_B_all_zero':True,'replacement':False})
    # A domain-valid second input is a harness variation, not a source repair.
    # Preserve the frozen 0..1 run (f(x)=1/x), but distinguish its singular
    # endpoint from a transformer or source-memory failure.
    simpson=next(r for r in manifest['records'] if r['upstream_path']=='simpsons-one-third.c')
    raw=(data/simpson['path']).read_bytes();extra=[]
    if sha(raw)!=simpson['sha256']:raise ValueError('source changed')
    with tempfile.TemporaryDirectory(prefix='isac-domain-probe-') as directory:
        cwd=Path(directory);os.chown(cwd,10002,10002);(cwd/'verbatim.c').write_bytes(raw)
        (cwd/'valid-input.txt').write_text('1 2\n12\n')
        (cwd/'harness.c').write_text('#define main upstream_main\n#include "verbatim.c"\n#undef main\nint main(void){if(!freopen("valid-input.txt","r",stdin))return 3;return upstream_main();}\n')
        for name,compiler in (('GCC','gcc'),('Clang','clang++')):
            for mode in ('optimized','asan_ubsan'):
                flags=['-O3'] if mode=='optimized' else ['-O1','-g','-fsanitize=address,undefined','-fno-pie','-no-pie','-fno-sanitize-recover=all']
                exe=cwd/'probe';compiled=engine._run_process([compiler,*flags,'-x','c','-std=c99',str(cwd/'harness.c'),'-o',str(exe)],cwd=cwd,timeout=45,cpu_limit=45,memory_limit=1536*1024*1024)
                if compiled.returncode:raise RuntimeError(compiled.stderr[-3000:])
                ran=engine._run_process([str(exe)],cwd=cwd,timeout=5,cpu_limit=5,memory_limit=None if mode=='asan_ubsan' else 1024*1024*1024)
                import re,math
                match=re.search(r'integration is\s*:\s*([^\s]+)',ran.stdout)
                if ran.returncode or not match or not math.isfinite(float(match[1])):raise ValueError('domain-valid baseline did not produce finite output')
                extra.append({'compiler':name,'mode':mode,'source_sha256':sha(raw),'input':'1 2\n12\n','output':ran.stdout,'finite':True,'replacement':False})
    print(json.dumps({'source_id':record['id'],'verbatim_source':True,'harness_only':True,'checks':checks,
        'supplemental_domain_probe':{'source_id':simpson['id'],'frozen_input_preserved':True,'checks':extra}},indent=2))
if __name__=='__main__':main()
