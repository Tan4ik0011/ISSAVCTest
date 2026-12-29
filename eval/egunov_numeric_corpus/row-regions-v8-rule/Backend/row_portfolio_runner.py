"""Isolated execution of the geometry-adaptive row portfolio."""
from __future__ import annotations
from dataclasses import asdict
import hashlib,json,os,re,shutil,tempfile
from pathlib import Path
from .benchmarker import BenchmarkStageError
from .benchmark_stats import summarize_paired_timings
from .checked_leading_vectors import analyze_leading_vectors,numeric_config
from .checked_row_simd import build_row_candidates,ROW_VARIANTS
from .checked_compiler_feedback import _version
from .row_portfolio_harness import build_harness,llc_size_bytes,verification_case_count
from .row_geometry_selection import select_geometry_candidates,build_geometry_dispatch,confirm_dispatch_selection,finish_dispatch_selection
from .row_scenario import build_row_scenario

FLAGS=("-O3","-mavx2","-std=c++17","-ffp-contract=off")


def run_row_portfolio(engine,source,plan,scalar_bindings=None,*,cached_result=None):
    previous=os.sched_getaffinity(0) if hasattr(os,'sched_getaffinity') else None
    try:
        if previous:os.sched_setaffinity(0,{max(previous)})
        return _run_row_portfolio(engine,source,plan,scalar_bindings,cached_result=cached_result)
    finally:
        if previous:os.sched_setaffinity(0,previous)


def _run_row_portfolio(engine,source,plan,scalar_bindings=None,*,cached_result=None):
    shape=analyze_leading_vectors(source,loop_offset=plan.loop_offset);config=numeric_config(shape.scalar_type)
    scenario=build_row_scenario(shape,plan.source_sha256,scalar_bindings)
    candidates=build_row_candidates(source,plan);llc=llc_size_bytes();samples=max(31,engine.performance_samples)
    if samples%2==0:samples+=1
    compilers=(("GCC","g++"),("Clang","clang++"))
    if any(shutil.which(binary) is None for _,binary in compilers): raise BenchmarkStageError("compile","GCC and Clang required")
    result={"schema_version":3,"success":False,"validation_passed":False,"source_sha256":plan.source_sha256,
        "candidate_hashes":{v:hashlib.sha256(s.encode()).hexdigest() for v,s in candidates.items()},
        "scenario":scenario['contract'],"scenario_sha256":scenario['sha256'],"scalar_type":shape.scalar_type,
        "kernel_ir":asdict(shape.kernel_ir),"verification":[],"kernel_verification":[],"performance":[],"vectorization":[],"toolchain":{},
        "context":{"embedded":shape.embedded,"surrounding_loops":shape.context_loops,"timing_scope":"whole_function"},
        "timing_protocol":{"samples":samples,"warmups":2,"cache_regimes":["in_cache","beyond_llc"],
            "native_minimum_batch_us":2000,"dispatcher_minimum_batch_us":20000,
            "llc_bytes":llc,"streaming_target_bytes":4*llc,"hardware_cache_misses_measured":False,
            "order":"rotating forward/reverse","independent_inputs":True,"restore":"entire ring outside timed sweep",
        "includes":"whole function, memory guards, MVV allocation/preparation/free; row-pointer table harness setup if applicable",
        "single_cpu_affinity":True},
        "environment":{"cpu_model":None,"affinity":sorted(os.sched_getaffinity(0)) if hasattr(os,'sched_getaffinity') else None}}
    match=re.search(r'^model name\s*:\s*(.+)$',Path('/proc/cpuinfo').read_text(),re.M)
    if match:result['environment']['cpu_model']=match[1]
    with tempfile.TemporaryDirectory(prefix='isac-row-v2-') as directory:
        cwd=Path(directory)
        if engine.sandbox_uid is not None:os.chown(cwd,engine.sandbox_uid,engine.sandbox_gid or engine.sandbox_uid)
        def run(command,stage='compile',timeout=120,memory=1024*1024**2):
            p=engine._run_process(command,cwd=cwd,timeout=timeout,memory_limit=memory,cpu_limit=timeout)
            if p.returncode:raise BenchmarkStageError(stage,(p.stderr or p.stdout)[-3500:])
            return p.stdout
        probe=cwd/'cpu.cpp';probe.write_text('int main(){return __builtin_cpu_supports("avx2")?0:1;}')
        run(['g++',str(probe),'-o',str(cwd/'cpu')]);run([str(cwd/'cpu')],'cpu')
        checked=cwd/'checked.cpp';checked.write_text(build_harness(source,candidates,shape,samples,llc,scalar_bindings))
        timed=cwd/'timed.cpp';timed.write_text(build_harness(source,candidates,shape,samples,llc,scalar_bindings,instrument=False))
        def qualify(binary,name,src,expected_labels):
            reports={}
            for mode in ('optimized','asan_ubsan'):
                exe=cwd/f'{name}-{src.stem}-{mode}'
                flags=FLAGS if mode=='optimized' else ('-O1','-mavx2','-std=c++17','-ffp-contract=off','-fsanitize=address,undefined','-fno-sanitize-recover=all','-fno-omit-frame-pointer','-fno-pie','-no-pie')
                run([binary,*flags,str(src),'-o',str(exe)])
                records=json.loads(run([str(exe)],'correctness',timeout=180,memory=None if mode=='asan_ubsan' else 1024*1024**2))
                if len(records)!=len(expected_labels) or {r['variant'] for r in records}!=set(expected_labels):raise BenchmarkStageError('correctness','incomplete portfolio')
                reports[mode]={r['variant']:r['result'] for r in records}
                if any(r.get('verified') is not True or r.get('cases')!=verification_case_count(config['width']) for r in reports[mode].values()):
                    raise BenchmarkStageError('correctness','incomplete owned input coverage')
                if any(r.get('fast_cases',0)<=0 or r.get('fallback_cases',0)<=0 for r in reports[mode].values()):
                    raise BenchmarkStageError('correctness','both generated and original paths must execute')
            return [{"compiler":name,"variant":v,**{mode:reports[mode][v] for mode in reports}} for v in expected_labels]
        if cached_result is not None:
            if cached_result.get('success') is not True or cached_result.get('schema_version')!=3 or cached_result.get('source_sha256')!=plan.source_sha256 or cached_result.get('candidate_hashes')!=result['candidate_hashes'] or cached_result.get('scenario_sha256')!=scenario['sha256'] or cached_result.get('timing_protocol',{}).get('llc_bytes')!=llc:
                raise BenchmarkStageError('cache_identity','cached study does not describe these exact generators, source, scenario and LLC')
            if cached_result.get('environment')!=result['environment'] or any(
                cached_result.get('toolchain',{}).get(name,{}).get('version')!=_version(binary)
                or cached_result.get('toolchain',{}).get(name,{}).get('flags')!=list(FLAGS)
                for name,binary in compilers):
                raise BenchmarkStageError('cache_identity','cached CPU, affinity or compiler toolchain differs')
            for field in ('verification','performance','toolchain','vectorization'):
                result[field]=cached_result[field]
            result['reused_portfolio_report_sha256']=hashlib.sha256(json.dumps(cached_result,sort_keys=True).encode()).hexdigest()
        for name,binary in (() if cached_result is not None else compilers):
            result['toolchain'][name]={"version":_version(binary),"flags":list(FLAGS)}
            result['verification'].extend(qualify(binary,name,checked,ROW_VARIANTS))
            for variant in ROW_VARIANTS:
                src=cwd/f'{variant}.cpp';src.write_text(candidates[variant]);asm=cwd/f'{name}-{variant}.s'
                run([binary,*FLAGS,'-S',str(src),'-o',str(asm)])
                text=asm.read_text();suffix='ps' if shape.scalar_type=='float' else 'pd'
                operations=[op for op in ('vmul'+suffix,'vadd'+suffix,'vsub'+suffix) if re.search(r'\b'+op+r'\b[^\n]*%ymm',text)]
                if len(operations)!=3 or re.search(r'\bvfm(?:add|sub)\w*',text):raise BenchmarkStageError('simd',f'{variant}: SIMD instructions missing or FMA present')
            exe=cwd/f'{name}-bench';run([binary,*FLAGS,str(timed),'-o',str(exe)])
            measurements=json.loads(run([str(exe),'bench'],'benchmark',timeout=900))
            for measurement in measurements:
                data=measurement.pop('samples_us');elapsed=measurement.pop('batch_us')
                for variant in ROW_VARIANTS:
                    row={"compiler":name,"variant":variant,**measurement,"original_samples_us":data['original'],"optimized_samples_us":data[variant],
                        "sample_batch_us":[min(a,b) for a,b in zip(elapsed['original'],elapsed[variant])],"preparation_in_timing":variant=='MVV'}
                    try:stats=summarize_paired_timings(data['original'],data[variant])
                    except ValueError:row.update(valid=False,gain_status='invalid_samples')
                    else:row.update(valid=True,**stats,original_us=stats['original_median_us'],candidate_us=stats['optimized_median_us'],
                        gain_status='unstable' if stats['speedup_cv']>.10 else 'confirmed_gain' if stats['speedup_ci_low']>1 else 'no_confirmed_gain')
                    result['performance'].append(row)
        from .compiler_report import CompilerReportEngine
        result['vectorization']=[]
        for name,binary in compilers:
            reporter=CompilerReportEngine(sandbox_uid=engine.sandbox_uid,sandbox_gid=engine.sandbox_gid)
            remarks=('-fopt-info-vec-all',) if name=='GCC' else ('-Rpass=loop-vectorize','-Rpass-missed=loop-vectorize')
            reporter.compilers=[(name,binary,(*FLAGS,*remarks))]
            report,=reporter.analyze(source)
            if not report.compile_ok:raise BenchmarkStageError('compiler_report',report.compile_error)
            result['vectorization'].append({'compiler':name,'baseline':{'status':'see_loop_remarks','report':asdict(report)},
                'candidates':{v:{'status':'explicit_simd','width':config['width'],
                    'lane_axis':'independent_rows' if v!='MVV' and shape.kernel_ir.matrix.row_stride==('constant',1) else 'reduction_elements'} for v in ROW_VARIANTS}})
        result['selection']=select_geometry_candidates(result['performance'],shape)
        result['selection_before_dispatcher']=result['selection']
        result['dispatcher_attempts']=[]
        for attempt in range(3):
            if result['selection']['selected_variant']=='original':break
            dispatcher=build_geometry_dispatch(source,plan,result['selection'],scalar_bindings)
            dispatch_src=cwd/'adaptive.cpp';dispatch_src.write_text(build_harness(source,candidates,shape,samples,llc,scalar_bindings,dispatcher=dispatcher))
            result['dispatcher_verification']=[]
            for name,binary in compilers: result['dispatcher_verification'].extend(qualify(binary,name,dispatch_src,('adaptive',)))
            dispatch_timed=cwd/'adaptive-timed.cpp';dispatch_timed.write_text(build_harness(source,candidates,shape,samples,llc,scalar_bindings,instrument=False,dispatcher=dispatcher,minimum_batch_us=20000))
            result['dispatcher_performance']=[]
            for name,binary in compilers:
                exe=cwd/f'{name}-adaptive-bench';run([binary,*FLAGS,str(dispatch_timed),'-o',str(exe)])
                measurements=json.loads(run([str(exe),'bench'],'dispatcher_benchmark',timeout=900))
                for m in measurements:
                    data=m.pop('samples_us');elapsed=m.pop('batch_us')
                    stats=summarize_paired_timings(data['original'],data['adaptive'])
                    result['dispatcher_performance'].append({'compiler':name,'variant':'adaptive',**m,**stats,'valid':True,
                        'original_samples_us':data['original'],'optimized_samples_us':data['adaptive'],
                        'sample_batch_us':[min(a,b) for a,b in zip(elapsed['original'],elapsed['adaptive'])]})
            result['dispatcher_attempts'].append({'source_sha256':hashlib.sha256(dispatcher.encode()).hexdigest(),
                'verification':result['dispatcher_verification'],'performance':result['dispatcher_performance']})
            result['selection']=confirm_dispatch_selection(result['selection'],result['dispatcher_performance'])
            if result['selection'].get('dispatcher_confirmed'):break
        result['selection']=finish_dispatch_selection(result['selection'],len(result['dispatcher_attempts']))
        dispatcher=build_geometry_dispatch(source,plan,result['selection'],scalar_bindings)
        result['dispatcher_sha256']=hashlib.sha256(dispatcher.encode()).hexdigest()
        result.update(success=True,validation_passed=True)
    return result
