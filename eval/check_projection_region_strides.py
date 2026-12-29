"""Extra runtime guard evidence; frozen rule/primary grid unchanged."""
from dataclasses import asdict
import json,os,sys,tempfile
from pathlib import Path
from Backend.checked_gramschmidt import ROOT,GSContext
from Backend.checked_projection_region import discover_projection_plan,build_projection_candidate
from Backend.projection_region_runner import bridge
from Backend.gramschmidt_runner import FLAGS,SAN
from Backend.benchmarker import BenchmarkEngine
from eval.evaluate_projection_regions import validate_frozen

def main():
    if not Path('/.dockerenv').exists():raise RuntimeError('isolated runner required')
    manifest,_=validate_frozen();engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002);checks=[]
    with tempfile.TemporaryDirectory(prefix='isac-pr-stride-') as directory:
        cwd=Path(directory);os.chown(cwd,10002,10002)
        (cwd/'harness.cpp').write_text((ROOT/'eval/projection_region_stride_harness.cpp').read_text())
        def run(cmd,san=False):
            r=engine._run_process(cmd,cwd=cwd,timeout=180,cpu_limit=180,memory_limit=None if san else 1536*1024*1024)
            if r.returncode:raise RuntimeError(r.stderr[-4000:])
            return r.stdout
        for rec in manifest['records']:
            if rec['id'] not in ('independent_local','independent_liveout'):continue
            source=(ROOT/rec['path']).read_text();(cwd/'original.c').write_text(source)
            for dtype in ('double','float'):
                ctx=GSContext(dtype,32,33,0)
                (cwd/'candidate.c').write_text(build_projection_candidate(source,discover_projection_plan(source,ctx),ctx))
                for name,compiler in (('GCC','gcc'),('Clang','clang++')):
                    for mode,san,forced in (('optimized',False,False),('asan_ubsan',True,False),('forced_fallback',True,True)):
                        flags=SAN if san else FLAGS
                        for kind in ('original','candidate'):
                            text,_,_=bridge(source,ctx,kind,forced=forced)
                            path=cwd/(kind+'wrapper.c');path.write_text(text)
                            run([compiler,*flags,*ctx.flags(),'-c',str(path),'-o',str(cwd/(kind+'.o'))])
                        hf=['-DGS_FLOAT'] if dtype=='float' else []
                        if forced:hf+=['-DPR_FORCE_TEST']
                        run([compiler,*flags,*ctx.flags(),'-x','c++','-std=c++17',*hf,'-c',str(cwd/'harness.cpp'),'-o',str(cwd/'harness.o')])
                        exe=cwd/'verify';run([compiler,*flags,str(cwd/'harness.o'),str(cwd/'original.o'),str(cwd/'candidate.o'),'-lm','-lstdc++','-o',str(exe)])
                        result=json.loads(run([str(exe)],san))
                        if not result['verified'] or result['cases']!=2352 or result['fallback_cases']<=0 or (result['fast_cases']!=0 if forced else result['fast_cases']<=0):raise ValueError('incomplete supplemental guard check')
                        checks.append({'id':rec['id'],'context':asdict(ctx),'compiler':name,'mode':mode,**result})
                        print(json.dumps({'stage':'supplemental_region_guard','id':rec['id'],'type':dtype,'compiler':name,'mode':mode}),file=sys.stderr,flush=True)
    validate_frozen();print(json.dumps({'success':True,'rule_unchanged':True,'verification':checks},indent=2))

if __name__=='__main__':main()
