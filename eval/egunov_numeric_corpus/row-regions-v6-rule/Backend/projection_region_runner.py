"""Whole-function region verification on existing isolation and statistics."""
from dataclasses import asdict
import json,os,sys,tempfile
from pathlib import Path
from .benchmarker import BenchmarkEngine
from .checked_gramschmidt import ROOT,GSContext,sha
from .checked_projection_region import analyze_projection_region,discover_projection_plan,build_projection_candidate
from .gramschmidt_runner import FLAGS,SAN
from .leading_vectors_conditions import comparison
from eval.run_row_study import quiet_window,cgroup

CASES=14976
def bridge(source,context,kind,*,forced=False,timing=False):
    b=analyze_projection_region(source,context);ir=b.ir;dtype=context.scalar_type
    bindings={ir.rows[1]:'m',ir.last_column[1]:'n'}
    if ir.first_column[0]=='parameter':bindings[ir.first_column[1]]='first'
    if ir.matrix.row_stride[0]!='parameter':raise ValueError('owned bridge requires parameter stride')
    bindings[ir.matrix.row_stride[1]]='pitch'
    bindings.update({ir.matrix.base_parameter:'buffers[0]',ir.vector.base_parameter:'buffers[1]',ir.coefficient.base_parameter:'buffers[2]'})
    from .gramschmidt_ast import T
    args=[];aux=[]
    for p in b.parameters:
        if p.spelling in bindings:value=bindings[p.spelling]
        elif p.type.get_canonical().kind==T.POINTER:value='buffers[3]';aux.append(p.spelling)
        elif p.type.get_canonical().kind==T.INT:value='view'
        else:value=f'({dtype})0.25'
        args.append(value)
    pre='static int isac_pr_fast_hits=0,isac_pr_fallback_hits=0;\n' if kind=='candidate' else ''
    if kind=='candidate' and not timing:pre+='#define ISAC_PR_VERIFY 1\n'
    if forced:pre+='#define ISAC_PR_FORCE_FALLBACK 1\n'
    pre+=f'#define {b.function.spelling} isac_pr_{kind}_kernel\n#define main isac_pr_{kind}_main\n#include "{kind}.c"\n#undef main\n'
    pre+=f'__attribute__((noinline)) void pr_{kind}(int m,int n,int pitch,int first,int view,{dtype}**buffers){{isac_pr_{kind}_kernel('+','.join(args)+');}\n'
    if kind=='candidate':pre+='int pr_fast_hits(void){return isac_pr_fast_hits;}int pr_fallback_hits(void){return isac_pr_fallback_hits;}\n'
    return pre,b,aux

def select_region_contexts(report,protocol):
    expected_checks={(t,p,c,mode) for t in protocol['scalar_types'] for p in protocol['verification']['padding'] for c in ('GCC','Clang') for mode in ('optimized','asan_ubsan','forced_fallback')}
    checks=report.get('verification',[])
    keys=[(r['context']['scalar_type'],r['context']['padding'],r['compiler'],r['mode']) for r in checks]
    verified=(len(keys)==len(expected_checks) and set(keys)==expected_checks and all(r['verified'] is True and r['cases']==CASES
        and r['context']['m_capacity']==32 and r['context']['n_capacity']==33 and r['fallback_cases']>0
        and (r['fast_cases']==0 if r['mode']=='forced_fallback' else r['fast_cases']>0) for r in checks))
    selected=[]
    for dtype in protocol['scalar_types']:
        for m,n,p in protocol['benchmarks']:
            ctx=asdict(GSContext(dtype,m,n,p));rows=[r for r in report['measurements'] if all(r[k]==v for k,v in ctx.items())]
            expected={(c,i,profile,scope) for c in ('GCC','Clang') for i in range(3) for profile in (0,1) for scope in ('whole_function','allocation_init_function_free')}
            actual=[(r['compiler'],r['run_index'],r['profile'],r['scope']) for r in rows]
            complete=len(actual)==24 and set(actual)==expected
            accepted=verified and report.get('success') is True and report.get('validation_passed') is True and report.get('mutation_controls')==16 and complete and all(r['load_control']['valid'] and r['comparison']['status']=='confirmed_gain' for r in rows)
            selected.append({'context':ctx,'selected_variant':'columns_avx2' if accepted else 'original','complete':complete,
                'statuses':{k:sum(r['comparison']['status']==k for r in rows) for k in sorted({r['comparison']['status'] for r in rows})}})
    return selected

def run_region_job(engine,source,protocol):
    if not Path('/.dockerenv').exists():raise RuntimeError('isolated runner required')
    if protocol['samples']!=31 or protocol['runs']!=3:raise ValueError('owned measurement protocol')
    os.sched_setaffinity(0,{protocol['cpu']})
    report={'source_sha256':sha(source.encode()),'success':False,'validation_passed':False,'verification':[],'measurements':[],
        'candidates':{},'environment':{'affinity':sorted(os.sched_getaffinity(0)),'cgroup':cgroup()},'mutation_controls':0}
    with tempfile.TemporaryDirectory(prefix='isac-region-') as directory:
        cwd=Path(directory);os.chown(cwd,10002,10002)
        (cwd/'original.c').write_text(source);(cwd/'harness.cpp').write_text((ROOT/'eval/projection_region_harness.cpp').read_text())
        def run(cmd,san=False):
            r=engine._run_process(cmd,cwd=cwd,timeout=180,memory_limit=None if san else 1536*1024*1024,cpu_limit=180)
            if r.returncode:raise RuntimeError(r.stderr[-4000:])
            return r.stdout
        def compile_job(ctx,compiler,tag,*,san=False,forced=False,timing=False):
            plan=discover_projection_plan(source,ctx);candidate=build_projection_candidate(source,plan,ctx)
            b=analyze_projection_region(source,ctx);key=json.dumps(asdict(ctx),sort_keys=True)
            report['candidates'][key]={'plan':asdict(plan),'ir':asdict(b.ir),'code':candidate,'candidate_sha256':sha(candidate.encode()),
                'region':{'start':plan.start_offset,'end':plan.end_offset,'before_reads':b.before_reads,'before_writes':b.before_writes,'after_reads':b.after_reads,'after_writes':b.after_writes,'pointer_bindings':b.pointer_bindings}}
            (cwd/'candidate.c').write_text(candidate);flags=SAN if san else FLAGS
            for kind in ('original','candidate'):
                path=cwd/(tag+kind+'.c');text,_,_=bridge(source,ctx,kind,forced=forced,timing=timing);path.write_text(text)
                run([compiler,*flags,*ctx.flags(),'-c',str(path),'-o',str(cwd/(tag+kind+'.o'))])
            vs=ctx.n_capacity+ctx.padding if b.ir.vector.row_stride[0]=='parameter' else 1
            hf=[f'-DPR_VECTOR_STRIDE={vs}']
            if ctx.scalar_type=='float':hf+=['-DGS_FLOAT']
            if forced:hf+=['-DPR_FORCE_TEST']
            if timing:hf+=['-DPR_TIMING']
            hobj=cwd/(tag+'h.o');run([compiler,*flags,*ctx.flags(),'-x','c++','-std=c++17',*hf,'-c',str(cwd/'harness.cpp'),'-o',str(hobj)])
            exe=cwd/tag;run([compiler,*flags,str(hobj),str(cwd/(tag+'original.o')),str(cwd/(tag+'candidate.o')),'-lm','-lstdc++','-o',str(exe)])
            return exe
        probe=cwd/'cpu.c';probe.write_text('int main(){return __builtin_cpu_supports("avx2")?0:1;}');run(['gcc',str(probe),'-o',str(cwd/'cpu')]);run([str(cwd/'cpu')])
        for dtype in protocol['scalar_types']:
            for pad in protocol['verification']['padding']:
                ctx=GSContext(dtype,32,33,pad)
                for name,compiler in (('GCC','gcc'),('Clang','clang++')):
                    for mode,san,forced in (('optimized',False,False),('asan_ubsan',True,False),('forced_fallback',True,True)):
                        exe=compile_job(ctx,compiler,f'check-{dtype}-{pad}-{name}-{mode}',san=san,forced=forced)
                        decoded=json.loads(run([str(exe)],san=san))
                        if decoded['cases']!=CASES or decoded['fallback_cases']<=0 or not forced and decoded['fast_cases']<=0:raise ValueError('incomplete full-function proofs')
                        report['verification'].append({'context':asdict(ctx),'compiler':name,'mode':mode,**decoded})
                        print(json.dumps({'stage':'region_verification','type':dtype,'pad':pad,'compiler':name,'mode':mode}),file=sys.stderr,flush=True)
                        if mode=='optimized' and pad==0:
                            for mutation in range(4):
                                r=engine._run_process([str(exe),str(mutation)],cwd=cwd,timeout=30,memory_limit=1024*1024*1024,cpu_limit=30)
                                if r.returncode!=2 or 'array mismatch' not in r.stderr:raise ValueError('whole-output verifier missed corruption')
                                report['mutation_controls']+=1
        report['validation_passed']=True;binaries=[]
        for dtype in protocol['scalar_types']:
            for m,n,p in protocol['benchmarks']:
                ctx=GSContext(dtype,m,n,p)
                for name,compiler in (('GCC','gcc'),('Clang','clang++')):
                    exe=compile_job(ctx,compiler,f'time-{dtype}-{m}-{n}-{name}',timing=True)
                    binaries.append((ctx,name,compiler,exe,sha(exe.read_bytes()),run([compiler,'--version']).splitlines()[0]))
        for index in range(3):
            for ctx,name,compiler,exe,binary_sha,version in (binaries if index%2==0 else list(reversed(binaries))):
                load=quiet_window(protocol);rows=json.loads(run([str(exe),'bench']))
                for row in rows:report['measurements'].append({**asdict(ctx),'compiler':name,'compiler_version':version,'binary_sha256':binary_sha,'run_index':index,'load_control':load,**row,'comparison':comparison(row['original_samples_us'],row['candidate_samples_us'])})
                print(json.dumps({'stage':'region_measure','context':asdict(ctx),'compiler':name,'run':index,'quiet':load['valid']}),file=sys.stderr,flush=True)
    report['success']=True;report['selection']=select_region_contexts(report,protocol);return report
