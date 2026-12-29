"""Extra runtime-stride validation after the frozen primary campaign.

No detector, primary harness, source or acceptance rule is changed here.
"""
from dataclasses import asdict
import json,os,sys,tempfile
from pathlib import Path
from Backend.checked_gramschmidt import ROOT,GSContext,analyze_gramschmidt,discover_gramschmidt_plan,build_gramschmidt_candidate
from Backend.gramschmidt_runner import wrapper,FLAGS,SAN
from Backend.benchmarker import BenchmarkEngine
from eval.evaluate_gramschmidt_coverage import validate_frozen

def main():
    if not Path('/.dockerenv').exists():raise RuntimeError('isolated runner required')
    manifest,_=validate_frozen();engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002)
    result=[]
    with tempfile.TemporaryDirectory(prefix='isac-gs-stride-') as directory:
        cwd=Path(directory);os.chown(cwd,10002,10002)
        (cwd/'harness.cpp').write_text((ROOT/'eval/gramschmidt_stride_harness.cpp').read_text())
        def run(cmd,san=False):
            r=engine._run_process(cmd,cwd=cwd,timeout=180,memory_limit=None if san else 1536*1024*1024,cpu_limit=180)
            if r.returncode:raise RuntimeError(r.stderr[-4000:])
            return r.stdout
        for rec in manifest['records']:
            if rec['id'] not in ('polybench_flat_adapter','independent_flat'):continue
            source=(ROOT/rec['path']).read_text();(cwd/'original.c').write_text(source)
            for dtype in ('double','float'):
                context=GSContext(dtype,32,33,0);shape=analyze_gramschmidt(source,context)
                candidate=build_gramschmidt_candidate(source,discover_gramschmidt_plan(source,context),context)
                (cwd/'candidate.c').write_text(candidate)
                binds={shape.rows.spelling:'m',shape.columns.spelling:'n',**{name:role.lower() for role,name in shape.matrices.items()},**{name:'pitch' for name in shape.strides.values()}}
                args=','.join(binds[p.spelling] for p in shape.parameters)
                for compiler_name,compiler in (('GCC','gcc'),('Clang','clang++')):
                    for mode,san,forced in (('optimized',False,False),('asan_ubsan',True,False),('forced_fallback',True,True)):
                        flags=SAN if san else FLAGS
                        for kind in ('original','candidate'):
                            text=wrapper(kind,instrument=(kind=='candidate'),forced=forced,source=source,context=context)
                            text+=f'__attribute__((noinline)) void gs_{kind}_stride(int m,int n,int pitch,{dtype}* a,{dtype}* r,{dtype}* q){{isac_gs_{kind}_kernel({args});}}\n'
                            path=cwd/(kind+'wrapper.c');path.write_text(text)
                            run([compiler,*flags,*context.flags(),'-c',str(path),'-o',str(cwd/(kind+'.o'))])
                        hf=['-DGS_FLOAT'] if dtype=='float' else []
                        if forced:hf+=['-DGS_FORCE_TEST']
                        exe=cwd/'verify'
                        run([compiler,*flags,*context.flags(),'-x','c++','-std=c++17',*hf,'-c',str(cwd/'harness.cpp'),'-o',str(cwd/'harness.o')])
                        run([compiler,*flags,str(cwd/'harness.o'),str(cwd/'original.o'),str(cwd/'candidate.o'),'-lm','-lstdc++','-o',str(exe)])
                        decoded=json.loads(run([str(exe)],san=san))
                        if decoded['cases']!=1134 or not decoded['verified']:raise ValueError('incomplete stride checks')
                        result.append({'id':rec['id'],'context':asdict(context),'compiler':compiler_name,'mode':mode,**decoded})
                        print(json.dumps({'stage':'stride_verification','id':rec['id'],'type':dtype,'compiler':compiler_name,'mode':mode}),file=sys.stderr,flush=True)
    print(json.dumps({'rule_unchanged':True,'verification':result,'numeric_cases':sum(r['cases'] for r in result)},indent=2))
if __name__=='__main__':main()
