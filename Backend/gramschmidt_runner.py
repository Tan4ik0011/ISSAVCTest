"""Gram-Schmidt-specific harness on the existing isolated execution/statistics path."""
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys
import tempfile
from .checked_gramschmidt import GSContext,ROOT,POLY,sha,discover_gramschmidt_plan,build_gramschmidt_candidate,analyze_gramschmidt
from .leading_vectors_conditions import comparison
from eval.run_row_study import quiet_window,cgroup

FLAGS=['-O3','-mavx2','-ffp-contract=off']
SAN=['-O1','-mavx2','-ffp-contract=off','-fsanitize=address,undefined','-fno-sanitize-recover=all','-fno-omit-frame-pointer','-fno-pie','-no-pie']

def wrapper(kind,instrument=False,forced=False,source=None,context=None):
    shape=analyze_gramschmidt(source,context) if source is not None else None
    pre='static int isac_gs_fast_hits=0,isac_gs_fallback_hits=0;\n' if kind=='candidate' else ''
    if instrument: pre+='#define ISAC_GS_VERIFY 1\n'
    if forced: pre+='#define ISAC_GS_FORCE_FALLBACK 1\n'
    if shape: pre+=f'#define {shape.function.spelling} isac_gs_{kind}_kernel\n'
    pre+=f'#define main isac_gs_{kind}_polybench_main\n#include "{kind}.c"\n#undef main\n'
    if source is None:
        function='kernel_gramschmidt';arguments='m,n,(DATA_TYPE(*)[N+POLYBENCH_PADDING_FACTOR])a,(DATA_TYPE(*)[N+POLYBENCH_PADDING_FACTOR])r,(DATA_TYPE(*)[N+POLYBENCH_PADDING_FACTOR])q'
        scalar='DATA_TYPE'
    else:
        scalar=context.scalar_type;function=f'isac_gs_{kind}_kernel'
        bindings={shape.rows.spelling:'m',shape.columns.spelling:'n'}
        for role,name in shape.matrices.items():
            target=role.lower()
            bindings[name]=f'({scalar}(*)[{context.n_capacity+context.padding}]){target}' if shape.layout=='2d' else target
        for name in shape.strides.values(): bindings[name]=str(context.n_capacity+context.padding)
        arguments=','.join(bindings[p.spelling] for p in shape.parameters)
    pre+=f'__attribute__((noinline)) void gs_{kind}(int m,int n,{scalar}* a,{scalar}* r,{scalar}* q) {{ {function}({arguments}); }}\n'
    if kind=='original':
        if source is None or ('void init_array(' in source and 'POLYBENCH_2D' in source):
            pre+='void gs_init(int m,int n,DATA_TYPE* a,DATA_TYPE* r,DATA_TYPE* q) {init_array(m,n,(DATA_TYPE(*)[N+POLYBENCH_PADDING_FACTOR])a,(DATA_TYPE(*)[N+POLYBENCH_PADDING_FACTOR])r,(DATA_TYPE(*)[N+POLYBENCH_PADDING_FACTOR])q);}\n'
        else:
            ld=context.n_capacity+context.padding
            pre+=f'void gs_init(int m,int n,{scalar}* a,{scalar}* r,{scalar}* q) {{for(int i=0;i<m;++i)for(int j=0;j<n;++j){{a[i*{ld}+j]=((({scalar})((i*j)%m)/m)*100)+10;q[i*{ld}+j]=0;}}for(int i=0;i<n;++i)for(int j=0;j<n;++j)r[i*{ld}+j]=0;}}\n'
    else: pre+='int gs_fast_hits(void){return isac_gs_fast_hits;} int gs_fallback_hits(void){return isac_gs_fallback_hits;}\n'
    return pre

def select_contexts(report,protocol):
    expected_checks={(dtype,pad,c,mode) for dtype in protocol['scalar_types'] for pad in protocol['verification']['padding']
        for c in ('GCC','Clang') for mode in ('optimized','asan_ubsan','forced_fallback')}
    checks=report.get('verification',[])
    try:
        actual=[(r['context']['scalar_type'],r['context']['padding'],r['compiler'],r['mode']) for r in checks]
        verified=(len(actual)==len(expected_checks) and set(actual)==expected_checks and all(r['verified'] is True
            and r['context']['m_capacity']==32 and r['context']['n_capacity']==33 and r['cases']==4704 and r['fallback_cases']>0
            and (r['fast_cases']==0 if r['mode']=='forced_fallback' else r['fast_cases']>0) for r in checks))
    except (KeyError,TypeError): verified=False
    results=[]
    for dtype in protocol['scalar_types']:
        for m,n,pad in protocol['benchmarks']:
            rows=[r for r in report['measurements'] if r['scalar_type']==dtype and r['m_capacity']==m and r['n_capacity']==n and r['padding']==pad]
            expected={(c,i,p,s) for c in ('GCC','Clang') for i in range(protocol['runs']) for p in (0,1) for s in ('whole_function','allocation_init_function_free')}
            keys=[(r['compiler'],r['run_index'],r['profile'],r['scope']) for r in rows]
            complete=len(keys)==len(expected) and set(keys)==expected
            eligible=report.get('validation_passed') is True and verified and complete and all(r['load_control']['valid'] and r['comparison']['status']=='confirmed_gain' for r in rows)
            results.append({'context':asdict(GSContext(dtype,m,n,pad)),'selected_variant':'columns_avx2' if eligible else 'original',
                            'decision':'confirmed_gain' if eligible else 'keep_original','complete':complete,
                            'statuses':{status:sum(r['comparison']['status']==status for r in rows) for status in sorted({r['comparison']['status'] for r in rows})},
                            'scope':'measured full-function calls at m=M,n=N, two input families; not all runtime sizes or data'})
    return results

def run_gramschmidt_job(engine,source,protocol):
    if os.name!='posix' or not Path('/.dockerenv').exists(): raise RuntimeError('isolated Docker runner required')
    if protocol['samples']!=31 or protocol['runs']!=3: raise ValueError('owned measurement protocol required')
    os.sched_setaffinity(0,{protocol['cpu']})
    report={'success':False,'validation_passed':False,'source_sha256':sha(source.encode()),'protocol':protocol,
            'verification':[],'measurements':[],'candidates':{},'environment':{'affinity':sorted(os.sched_getaffinity(0)),'cgroup':cgroup()},
            'timing_protocol':{'paired_samples':31,'warmups':3,'calls_per_channel_per_sample':1,'order':'alternate pair order',
                'includes':'entire original function, all normalization/projection phases, alias guard, vector tail; second scope includes allocation/init/free',
                'preparation':'no packing or workspace introduced','baseline_auto_vectorization':True}}
    with tempfile.TemporaryDirectory(prefix='isac-gs-') as directory:
        cwd=Path(directory);os.chown(cwd,engine.sandbox_uid,engine.sandbox_gid)
        (cwd/'original.c').write_text(source)
        harness=(ROOT/'eval/gramschmidt_checked_harness.cpp').read_text();(cwd/'harness.cpp').write_text(harness)
        def run(command,memory=1536*1024*1024):
            completed=engine._run_process(command,cwd=cwd,timeout=180,memory_limit=memory,cpu_limit=180)
            if completed.returncode: raise RuntimeError((completed.stderr or completed.stdout)[-3000:])
            return completed.stdout
        def prepare(context):
            plan=discover_gramschmidt_plan(source,context);candidate=build_gramschmidt_candidate(source,plan,context)
            (cwd/'candidate.c').write_text(candidate)
            key=json.dumps(asdict(context),sort_keys=True)
            report['candidates'][key]={'plan':asdict(plan),'candidate_sha256':sha(candidate.encode()),'code':candidate}
            return key,candidate
        def compile_all(context,compiler,tag,*,san=False,forced=False,timing=False):
            key,candidate=prepare(context);flags=SAN if san else FLAGS
            for kind in ('original','candidate'):
                path=cwd/(tag+kind+'.c');path.write_text(wrapper(kind,instrument=(kind=='candidate' and not timing),forced=forced,source=source,context=context))
                run([compiler,*flags,*context.flags(),'-c',str(path),'-o',str(cwd/(tag+kind+'.o'))])
            # Both original and candidate use the actual release instrumentation dependencies.
            util=cwd/(tag+'util.o');run([compiler,*flags,*context.flags(),'-c',str(POLY/'utilities/polybench.c'),'-o',str(util)])
            hobj=cwd/(tag+'harness.o')
            hflags=['-DGS_FLOAT'] if context.scalar_type=='float' else []
            if forced:hflags+=['-DGS_FORCE_TEST']
            if timing:hflags+=['-DGS_TIMING']
            run([compiler,*flags,*context.flags(),'-x','c++','-std=c++17',*hflags,'-c',str(cwd/'harness.cpp'),'-o',str(hobj)])
            exe=cwd/tag;run([compiler,*flags,str(hobj),str(cwd/(tag+'original.o')),str(cwd/(tag+'candidate.o')),str(util),'-lm','-lstdc++','-o',str(exe)])
            return exe,key
        # CPU feature probe uses the same privilege-dropping process path.
        probe=cwd/'cpu.c';probe.write_text('int main(){return __builtin_cpu_supports("avx2")?0:1;}')
        run(['gcc',str(probe),'-o',str(cwd/'cpu')]);run([str(cwd/'cpu')])
        for dtype in protocol['scalar_types']:
            for pad in protocol['verification']['padding']:
                context=GSContext(dtype,32,33,pad)
                for name,compiler in (('GCC','gcc'),('Clang','clang++')):
                    for mode,san,forced in (('optimized',False,False),('asan_ubsan',True,False),('forced_fallback',True,True)):
                        tag=f'check-{dtype}-{pad}-{name}-{mode}';exe,key=compile_all(context,compiler,tag,san=san,forced=forced)
                        decoded=json.loads(run([str(exe)],memory=None if san else 1536*1024*1024))
                        if not decoded['verified'] or decoded['cases']!=protocol['verification']['cases_per_build'] or decoded['fallback_cases']<=0 or (not forced and decoded['fast_cases']<=0): raise RuntimeError('incomplete numerical coverage')
                        report['verification'].append({'context':asdict(context),'compiler':name,'mode':mode,**decoded})
                        print(json.dumps({'stage':'verification','type':dtype,'pad':pad,'compiler':name,'mode':mode,'cases':decoded['cases']}),file=sys.stderr,flush=True)
                        if mode=='optimized' and pad==0:
                            for mutation in ('1','2','3'):
                                result=engine._run_process([str(exe),mutation],cwd=cwd,timeout=30,memory_limit=1024*1024*1024,cpu_limit=30)
                                if result.returncode!=2 or 'array mismatch' not in result.stderr: raise RuntimeError('output mutation escaped verifier')
        report['validation_passed']=True
        binaries=[]
        for dtype in protocol['scalar_types']:
            for m,n,pad in protocol['benchmarks']:
                context=GSContext(dtype,m,n,pad)
                for name,compiler in (('GCC','gcc'),('Clang','clang++')):
                    tag=f'time-{dtype}-{m}-{n}-{pad}-{name}';exe,key=compile_all(context,compiler,tag,timing=True)
                    binaries.append((context,name,exe,sha(exe.read_bytes()),run([compiler,'--version']).splitlines()[0]))
        # No inference, compilations or other study work runs concurrently here.
        for index in range(protocol['runs']):
            for context,name,exe,binary_sha,version in (binaries if index%2==0 else list(reversed(binaries))):
                load=quiet_window(protocol);measurements=json.loads(run([str(exe),'bench']))
                for measurement in measurements:
                    report['measurements'].append({'run_index':index,'compiler':name,**asdict(context),'binary_sha256':binary_sha,'compiler_version':version,
                        'load_control':load,**measurement,'comparison':comparison(measurement['original_samples_us'],measurement['candidate_samples_us'])})
                print(json.dumps({'stage':'measure','context':asdict(context),'compiler':name,'run':index,'quiet':load['valid']}),file=sys.stderr,flush=True)
    report['success']=True;report['selection']=select_contexts(report,protocol)
    return report
