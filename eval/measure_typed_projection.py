"""Supplemental whole-function timings; frozen typed rule stays unchanged."""
import argparse,hashlib,json,os,sys,tempfile
from dataclasses import asdict
from pathlib import Path
from Backend.checked_gramschmidt import ROOT,GSContext,sha
from Backend.checked_typed_projection import discover_typed_plan,build_typed_candidate
from Backend.benchmarker import BenchmarkEngine
from Backend.gramschmidt_runner import FLAGS
from Backend.leading_vectors_conditions import comparison
from eval.check_typed_projection import bridge
from eval.run_row_study import quiet_window,cgroup

def select(checks,measurements,controls):
    expected={(t,p,c,mode) for t in ('double','float') for p in (0,1,3) for c in ('GCC','Clang') for mode in ('optimized','asan_ubsan','forced_fallback')}
    keys=[(r['context']['scalar_type'],r['context']['padding'],r['compiler'],r['mode']) for r in checks]
    verified=len(keys)==len(expected) and set(keys)==expected and all(r['verified'] is True and r['cases']==22464
        and r['context']['m_capacity']==32 and r['context']['n_capacity']==33
        and r['fallback_cases']>0 and (r['fast_cases']==0 if r['mode']=='forced_fallback' else r['fast_cases']>0) for r in checks)
    selections=[]
    for dtype in ('double','float'):
        for m,n,pad in ((256,192,3),(1024,512,1)):
            context=asdict(GSContext(dtype,m,n,pad));rows=[r for r in measurements if all(r[k]==v for k,v in context.items())]
            required={(c,run,profile,scope) for c in ('GCC','Clang') for run in range(3) for profile in (0,1) for scope in ('whole_function','allocation_init_function_free')}
            actual=[(r['compiler'],r['run_index'],r['profile'],r['scope']) for r in rows]
            complete=len(actual)==24 and set(actual)==required
            accepted=verified and controls==16 and complete and all(r['load_control']['valid'] and r['comparison']['status']=='confirmed_gain' for r in rows)
            selections.append({'context':context,'selected_variant':'typed_columns' if accepted else 'original','complete':complete,'verified':verified,
                'statuses':{s:sum(r['comparison']['status']==s for r in rows) for s in sorted({r['comparison']['status'] for r in rows})}})
    return selections

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--proof',required=True);parser.add_argument('--output',default='/results');args=parser.parse_args()
    if not Path('/.dockerenv').exists():raise RuntimeError('isolated runner required')
    supplemental=ROOT/'eval/typed_projection_coverage/measurement-freeze.json';freeze=json.loads(supplemental.read_text())
    for path,digest in freeze['files'].items():
        if sha((ROOT/path).read_bytes())!=digest:raise ValueError('measurement/rule freeze changed: '+path)
    rules=json.loads((ROOT/'eval/learner_numeric_corpus/rule-freeze.json').read_text())
    for path,digest in rules['files'].items():
        if sha((ROOT/path).read_bytes())!=digest:raise ValueError('typed rule changed: '+path)
    manifest=json.loads((ROOT/'eval/typed_projection_coverage/manifest.json').read_text());proof=json.loads(Path(args.proof).read_text())
    if not proof['success']:raise ValueError('successful numeric proof required')
    protocol=json.loads((ROOT/'eval/typed_projection_coverage/measurement-protocol.json').read_text())
    os.sched_setaffinity(0,{protocol['cpu']});engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002)
    output=Path(args.output);output.mkdir(exist_ok=True);reports=[]
    for record in manifest['records']:
        source=(ROOT/record['path']).read_text()
        if sha(source.encode())!=record['sha256']:raise ValueError('control source changed')
        checks=[r for r in proof['verification'] if r['id']==record['id']]
        if any(r['source_sha256']!=record['sha256'] for r in checks):raise ValueError('numeric proof identity mismatch')
        report={'id':record['id'],'source_sha256':record['sha256'],'verification':checks,'measurements':[],
            'mutation_controls':0,'environment':{'affinity':sorted(os.sched_getaffinity(0)),'cgroup':cgroup()},'candidates':{}}
        with tempfile.TemporaryDirectory(prefix='isac-typed-timer-') as directory:
            cwd=Path(directory);os.chown(cwd,10002,10002)
            (cwd/'original.c').write_text(source);(cwd/'harness.cpp').write_text((ROOT/'eval/projection_region_harness.cpp').read_text())
            def run(cmd):
                r=engine._run_process(cmd,cwd=cwd,timeout=180,cpu_limit=180,memory_limit=1536*1024*1024)
                if r.returncode:raise RuntimeError(r.stderr[-4000:])
                return r.stdout
            def compile(ctx,compiler,tag,timing):
                plan=discover_typed_plan(source,ctx);candidate=build_typed_candidate(source,plan,ctx)
                report['candidates'][json.dumps(asdict(ctx),sort_keys=True)]={'plan':asdict(plan),'candidate_sha256':sha(candidate.encode()),'code':candidate}
                (cwd/'candidate.c').write_text(candidate)
                for kind in ('original','candidate'):
                    wrapper=bridge(source,ctx,kind,False)
                    if timing:wrapper=wrapper.replace('#define ISAC_PR_VERIFY 1\n','')
                    wrapper+=f'__attribute__((noinline)) void pr_{kind}(int m,int n,int pitch,int first,int view,{ctx.scalar_type}**buffers){{typed_{kind}(m,n,pitch,first,0.25,0.25,buffers);}}\n'
                    if kind=='candidate':wrapper+='int pr_fast_hits(void){return typed_fast();}int pr_fallback_hits(void){return typed_fallback();}\n'
                    path=cwd/(tag+kind+'.c');path.write_text(wrapper)
                    run([compiler,*FLAGS,*ctx.flags(),'-c',str(path),'-o',str(cwd/(tag+kind+'.o'))])
                hf=['-DPR_VECTOR_STRIDE=1']+(['-DGS_FLOAT'] if ctx.scalar_type=='float' else [])+(['-DPR_TIMING'] if timing else [])
                run([compiler,*FLAGS,*ctx.flags(),'-x','c++','-std=c++17',*hf,'-c',str(cwd/'harness.cpp'),'-o',str(cwd/(tag+'h.o'))])
                exe=cwd/tag;run([compiler,*FLAGS,str(cwd/(tag+'h.o')),str(cwd/(tag+'original.o')),str(cwd/(tag+'candidate.o')),'-lm','-lstdc++','-o',str(exe)])
                return exe
            for dtype in ('double','float'):
                for name,compiler in (('GCC','gcc'),('Clang','clang++')):
                    exe=compile(GSContext(dtype,32,33,0),compiler,'controls-'+dtype+name,False)
                    for mutation in range(4):
                        r=engine._run_process([str(exe),str(mutation)],cwd=cwd,timeout=30,cpu_limit=30,memory_limit=1024*1024*1024)
                        if r.returncode!=2 or 'array mismatch' not in r.stderr:raise ValueError('whole-output verifier missed corruption')
                        report['mutation_controls']+=1
            binaries=[]
            for dtype in ('double','float'):
                for m,n,p in protocol['benchmarks']:
                    ctx=GSContext(dtype,m,n,p)
                    for name,compiler in (('GCC','gcc'),('Clang','clang++')):
                        exe=compile(ctx,compiler,'time-'+dtype+str(m)+name,True)
                        binaries.append((ctx,name,exe,sha(exe.read_bytes()),run([compiler,'--version']).splitlines()[0]))
            for index in range(3):
                for ctx,name,exe,digest,version in (binaries if index%2==0 else list(reversed(binaries))):
                    load=quiet_window(protocol);rows=json.loads(run([str(exe),'bench']))
                    for row in rows:report['measurements'].append({**asdict(ctx),'compiler':name,'compiler_version':version,'binary_sha256':digest,'run_index':index,'load_control':load,**row,'comparison':comparison(row['original_samples_us'],row['candidate_samples_us'])})
                    print(json.dumps({'stage':'typed_measure','id':record['id'],'type':ctx.scalar_type,'size':ctx.m_capacity,'compiler':name,'run':index,'quiet':load['valid']}),file=sys.stderr,flush=True)
        report['selection']=select(checks,report['measurements'],report['mutation_controls']);reports.append(report)
        (output/(record['id']+'.typed-measurement.json')).write_text(json.dumps(report,indent=2),encoding='utf-8')
        for selection in report['selection']:
            ctx=GSContext(**selection['context']);code=build_typed_candidate(source,discover_typed_plan(source,ctx),ctx) if selection['selected_variant']=='typed_columns' else source
            name=record['id']+'.'+ctx.scalar_type+'.'+str(ctx.m_capacity)+'.selected.c';(output/name).write_text(code,encoding='utf-8')
    (output/'typed-measurement-summary.json').write_text(json.dumps({'reports':reports,'rule_changed':False,'supplemental_protocol_sha256':sha(supplemental.read_bytes())},indent=2),encoding='utf-8')
    print(json.dumps({'sources':len(reports),'series':sum(len(r['measurements']) for r in reports),'selected_contexts':sum(s['selected_variant']=='typed_columns' for r in reports for s in r['selection'])}))
if __name__=='__main__':main()
