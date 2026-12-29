"""Whole-function typed-rule proofs in the existing networkless sandbox."""
from dataclasses import asdict
import argparse,hashlib,json,os,sys,tempfile
from pathlib import Path
from Backend.checked_gramschmidt import ROOT,GSContext,sha
from Backend.checked_typed_projection import analyze_typed_projection,discover_typed_plan,build_typed_candidate
from Backend.benchmarker import BenchmarkEngine
from Backend.gramschmidt_runner import FLAGS,SAN
from Backend.gramschmidt_ast import T
from eval.typed_projection_development import FIXTURES

def bridge(source,ctx,kind,forced):
    b=analyze_typed_projection(source,ctx);ir=b.ir
    bindings={ir.rows[1]:'m',ir.last_column[1]:'n',ir.first_column[1]:'first',ir.matrix.row_stride[1]:'pitch',ir.matrix.base_parameter:'buffers[0]',ir.vector.base_parameter:'buffers[1]',ir.coefficient.base_parameter:'buffers[2]'}
    fp=0;args=[]
    for p in b.parameters:
        if p.spelling in bindings:value=bindings[p.spelling]
        elif p.type.get_canonical().kind==T.POINTER:value='buffers[3]'
        elif p.type.get_canonical().kind in (T.FLOAT,T.DOUBLE):
            if fp>=2:raise ValueError('owned verifier supplies exactly two FP parameters')
            value='seed' if fp==0 else 'tau';fp+=1
        else:raise ValueError('unbound owned scalar')
        args.append(value)
    if fp!=2:raise ValueError('owned verifier supplies seed and scale')
    pre='static int isac_pr_fast_hits=0,isac_pr_fallback_hits=0;\n#define ISAC_PR_VERIFY 1\n' if kind=='candidate' else ''
    if forced:pre+='#define ISAC_PR_FORCE_FALLBACK 1\n'
    pre+=f'#define {b.function.spelling} typed_{kind}_kernel\n#include "{kind}.c"\n'
    pre+=f'void typed_{kind}(int m,int n,int pitch,int first,double seed,double tau,{ctx.scalar_type}**buffers){{typed_{kind}_kernel('+','.join(args)+');}\n'
    if kind=='candidate':pre+='int typed_fast(void){return isac_pr_fast_hits;}int typed_fallback(void){return isac_pr_fallback_hits;}\n'
    return pre

def main():
    if not Path('/.dockerenv').exists():raise RuntimeError('isolated runner required')
    parser=argparse.ArgumentParser();parser.add_argument('--manifest');args=parser.parse_args()
    fixtures=FIXTURES.copy()
    if args.manifest:
        manifest=json.loads(Path(args.manifest).read_text());fixtures={}
        freeze=json.loads((ROOT/'eval/learner_numeric_corpus/rule-freeze.json').read_text())
        for path,digest in freeze['files'].items():
            if hashlib.sha256((ROOT/path).read_bytes()).hexdigest()!=digest:raise ValueError('frozen rule changed: '+path)
        for rec in manifest['records']:
            raw=(ROOT/rec['path']).read_bytes()
            if sha(raw)!=rec['sha256']:raise ValueError('proof source changed')
            fixtures[rec['id']]=raw.decode()
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002);checks=[]
    with tempfile.TemporaryDirectory(prefix='isac-typed-proofs-') as directory:
        cwd=Path(directory);os.chown(cwd,10002,10002)
        def run(cmd,san=False):
            r=engine._run_process(cmd,cwd=cwd,timeout=180,cpu_limit=180,memory_limit=None if san else 1536*1024*1024)
            if r.returncode:raise RuntimeError(r.stderr[-5000:])
            return r.stdout
        (cwd/'harness.cpp').write_text((ROOT/'eval/typed_projection_harness.cpp').read_text())
        for name,source in fixtures.items():
            (cwd/'original.c').write_text(source)
            for dtype in ('double','float'):
                for pad in (0,1,3):
                    ctx=GSContext(dtype,32,33,pad);plan=discover_typed_plan(source,ctx);candidate=build_typed_candidate(source,plan,ctx)
                    (cwd/'candidate.c').write_text(candidate)
                    for compiler_name,compiler in (('GCC','gcc'),('Clang','clang++')):
                        for mode,san,forced in (('optimized',False,False),('asan_ubsan',True,False),('forced_fallback',True,True)):
                            flags=SAN if san else FLAGS
                            for kind in ('original','candidate'):
                                path=cwd/(kind+'wrapper.c');path.write_text(bridge(source,ctx,kind,forced))
                                run([compiler,*flags,*ctx.flags(),'-c',str(path),'-o',str(cwd/(kind+'.o'))])
                            hf=['-DGS_FLOAT'] if dtype=='float' else []
                            if forced:hf+=['-DPR_FORCE_TEST']
                            run([compiler,*flags,*ctx.flags(),'-x','c++','-std=c++17',*hf,'-c',str(cwd/'harness.cpp'),'-o',str(cwd/'harness.o')])
                            exe=cwd/'verify';run([compiler,*flags,str(cwd/'harness.o'),str(cwd/'original.o'),str(cwd/'candidate.o'),'-lm','-lstdc++','-o',str(exe)])
                            proof=json.loads(run([str(exe)],san))
                            if proof['cases']!=22464 or min(proof['empty_columns'],proof['zero_dot'],proof['both_empty'])<=0 or proof['fallback_cases']<=0 or (proof['fast_cases']!=0 if forced else proof['fast_cases']<=0):raise ValueError('incomplete typed proofs')
                            checks.append({'id':name,'context':asdict(ctx),'compiler':compiler_name,'mode':mode,'source_sha256':sha(source.encode()),'candidate_sha256':sha(candidate.encode()),'plan':asdict(plan),**proof})
                            print(json.dumps({'stage':'typed_proof','id':name,'type':dtype,'pad':pad,'compiler':compiler_name,'mode':mode}),file=sys.stderr,flush=True)
    print(json.dumps({'success':True,'verification':checks,'numeric_cases':sum(r['cases'] for r in checks)},indent=2))
if __name__=='__main__':main()
