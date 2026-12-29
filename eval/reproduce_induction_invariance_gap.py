"""Own post-assessment scope/invariance counterexample; not external source."""
import json,os,tempfile
from pathlib import Path
from Backend.checked_gramschmidt import ROOT,GSContext,sha
from Backend.checked_typed_projection import discover_typed_plan,build_typed_candidate
from Backend.benchmarker import BenchmarkEngine
from Backend.gramschmidt_runner import FLAGS
from eval.typed_projection_development import SIMPLE
SOURCE=SIMPLE.replace('  dot=seed;','  dot=seed+(DATA_TYPE)j;')
def main():
    if not Path('/.dockerenv').exists():raise RuntimeError('isolated runner required')
    ctx=GSContext();plan=discover_typed_plan(SOURCE,ctx);candidate=build_typed_candidate(SOURCE,plan,ctx)
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002);checks=[]
    with tempfile.TemporaryDirectory(prefix='isac-induction-gap-') as directory:
        cwd=Path(directory);os.chown(cwd,10002,10002)
        for kind,text in (('original',SOURCE),('candidate',candidate)):
            path=cwd/(kind+'.c');path.write_text(text)
            for name,compiler in (('GCC','gcc'),('Clang','clang++')):
                result=engine._run_process([compiler,*FLAGS,*ctx.flags(),'-c',str(path),'-o',str(cwd/(kind+'.o'))],cwd=cwd,timeout=30,cpu_limit=30,memory_limit=1024*1024*1024)
                checks.append({'kind':kind,'compiler':name,'compiled':result.returncode==0,'diagnostic':result.stderr})
    if not all(r['compiled']==(r['kind']=='original') for r in checks):raise ValueError('counterexample changed')
    print(json.dumps({'own_control':True,'external_corpus_member':False,'source_sha256':sha(SOURCE.encode()),'accepted_by_previous_typed_rule':True,'original':SOURCE,'candidate':candidate,'checks':checks},indent=2))
if __name__=='__main__':main()
