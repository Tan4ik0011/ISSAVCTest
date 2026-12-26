"""Whole-procedure evaluation with SIMD left updates and independent profiling."""
from __future__ import annotations
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
from statistics import median
import sys
import tempfile
from .benchmarker import BenchmarkStageError
from .checked_compiler_feedback import _version
from .checked_leading_vectors import analyze_leading_vectors,discover_leading_vectors_plans,numeric_config
from .checked_row_simd import build_row_candidates
from .householder_eval import KERNEL
from .leading_vectors_runner import FLAGS,_rename_kernel
from .leading_vectors_conditions import comparison

VARIANTS=('original','N1','N4','MVV','left_SIMD','SIMD_N1','SIMD_N4','SIMD_MVV')
GEOMETRIES=tuple((n,n+pad,offset) for n in (32,64,128,192) for pad in (0,1) for offset in (0,1))
PHASES=('initialization','reflector','left','right','q','cleanup')


def procedure_policy(scalar_type):
    if scalar_type not in {'float','double'}: raise ValueError('float/double required')
    eps=2.0**(-23 if scalar_type=='float' else -52)
    return {'epsilon':eps,'quality_cap':1e-5 if scalar_type=='float' else 1e-10,'scaled_stability_threshold':30,
        'residual':'||A Q - Q H||F / ||A||F <= min(quality_cap, 30*n*epsilon)',
        'orthogonality':'||Q^T Q - I||F / n <= min(quality_cap, 30*epsilon)',
        'hessenberg':'||H below first subdiagonal||F / ||A||F <= min(quality_cap, 30*n*epsilon)',
        'before_cleanup':'max removed entry / ||A||F <= min(quality_cap, 30*epsilon)',
        'interpretation':'engineering stability and relative quality checks; not a theorem for all inputs; independent of kernel atol/rtol',
        'norms':'Frobenius norms computed in long double; H/Q reference differences are diagnostic only',
        'reference':'https://nhigham.com/wp-content/uploads/2023/10/high97t.pdf'}


def build_householder_phases_source(scalar_type='double',samples=15):
    policy=procedure_policy(scalar_type)
    if type(samples) is not int or samples<9 or samples>51 or samples%2==0: raise ValueError('odd samples 9..51 required')
    source=KERNEL.replace('double',scalar_type).replace('0.0;','0.0f;' if scalar_type=='float' else '0.0;')
    plan,=discover_leading_vectors_plans(source)
    shape=analyze_leading_vectors(source)
    codes={'original':source,**build_row_candidates(source,plan)}
    kernels='\n'.join(_rename_kernel(code,source,shape,'hh_'+name) for name,code in codes.items())
    suffix='ps' if scalar_type=='float' else 'pd'
    template=(Path(__file__).resolve().parents[1]/'eval/householder_phases.cpp').read_text(encoding='utf-8')
    replacements={'@@TYPE@@':scalar_type,'@@VEC@@':'__m256' if scalar_type=='float' else '__m256d',
        '@@WIDTH@@':str(numeric_config(scalar_type)['width']),'@@QUALITY_CAP@@':repr(policy['quality_cap']),
        '@@KERNELS@@':kernels,'@@SAMPLES@@':str(samples),
        '@@LARGE@@':'1e20' if scalar_type=='float' else '1e100',
        '@@SMALL@@':'1e-20' if scalar_type=='float' else '1e-100',
        '@@PERTURBATION@@':'1e-5' if scalar_type=='float' else '1e-9',
        **{'@@'+name+'@@':'_mm256_'+intrinsic+'_'+suffix for name,intrinsic in (
            ('ZERO','setzero'),('ADD','add'),('MUL','mul'),('BROADCAST','set1'),('LOAD','loadu'),('STORE','storeu'),('SUB','sub'))}}
    return re.sub('|'.join(re.escape(k) for k in replacements),lambda m:replacements[m.group()],template)


def select_procedure_candidate(measurements,verified_variants):
    expected={(compiler,*geometry) for compiler in ('GCC','Clang') for geometry in GEOMETRIES}
    reasons=[]
    keys=[(m.get('compiler'),m.get('n'),m.get('lda'),m.get('offset')) for m in measurements]
    if len(keys)!=len(expected) or any(not isinstance(k[0],str) or any(type(v) is not int for v in k[1:]) for k in keys) or set(keys)!=expected:
        reasons.append('incomplete_measurements')
    decisions={};eligible=[]
    for variant in VARIANTS[1:]:
        why=list(reasons);scores=[]
        if variant not in verified_variants: why.append('verification_missing')
        for m in measurements:
            samples=m.get('samples_us',{})
            pair=comparison(samples.get('original',[]),samples.get(variant,[]))
            if pair['status']!='confirmed_gain': why.append(pair['status'])
            if pair.get('speedup'): scores.append(pair['speedup'])
        score=math.exp(sum(math.log(s) for s in scores)/len(scores)) if scores else None
        passes=not why and len(scores)==len(expected)
        decisions[variant]={'eligible':passes,'reasons':sorted(set(why)),'geometric_mean_speedup':score}
        if passes: eligible.append((score,-VARIANTS.index(variant),variant))
    return {'selected_variant':max(eligible)[2] if eligible else 'original','candidates':decisions,
            'scope':'32 whole-procedure configurations, both compilers; no generalization to unmeasured inputs'}


def _environment():
    cpu=Path('/proc/cpuinfo');quota=Path('/sys/fs/cgroup/cpu.max')
    model=re.search(r'^model name\s*:\s*(.+)$',cpu.read_text(),re.M) if cpu.exists() else None
    return {'cpu_model':model.group(1) if model else None,'affinity':sorted(os.sched_getaffinity(0)) if hasattr(os,'sched_getaffinity') else None,
            'cpu_quota':quota.read_text().strip() if quota.exists() else None}


def run_householder_phases(engine,scalar_type='double',samples=15):
    source=build_householder_phases_source(scalar_type,samples)
    policy=procedure_policy(scalar_type);config=numeric_config(scalar_type)
    result={'schema_version':1,'success':False,'validation_passed':False,'scalar_type':scalar_type,
        'source_sha256':hashlib.sha256(source.encode()).hexdigest(),'experiment_source':source,'procedure':'unblocked Hessenberg reduction with explicit Q',
        'procedure_policy':policy,'kernel_policy':{'atol':config['atol'],'rtol':config['rtol']},'environment':_environment(),
        'verification':[],'toolchain':{},'simd_evidence':[],'measurements':[],'phase_profiles':[],
        'timing_protocol':{'samples':samples,'warmups':3,'calls_per_channel_per_sample':2,
            'order':'rotating forward and reverse over eight variants','cache':'warm; restore input outside timer',
            'whole':'initialization, vector construction, left/right updates, Q, cleanup, workspace allocation/destruction and MVV preparation',
            'profiling':'separate instrumented specialization; nine samples per phase; not used for selection; clock and barrier overhead included; destructor outside phase attribution'}}
    with tempfile.TemporaryDirectory(prefix='isac-hh-phases-') as directory:
        cwd=Path(directory)
        if os.name=='posix' and engine.sandbox_uid is not None: os.chown(cwd,engine.sandbox_uid,engine.sandbox_gid or engine.sandbox_uid)
        src=cwd/'procedure.cpp';src.write_text(source,encoding='utf-8')
        def run(command,stage='compile',memory=1024*1024*1024):
            process=engine._run_process(command,cwd=cwd,timeout=240,memory_limit=memory,cpu_limit=240)
            if process.returncode: raise BenchmarkStageError(stage,(process.stderr or process.stdout)[-2500:])
            return process.stdout
        for name,binary in (('GCC','g++'),('Clang','clang++')):
            if not shutil.which(binary): raise BenchmarkStageError('compile','GCC and Clang required')
            print(f'{scalar_type}/{name}: optimized and sanitizer verification',file=sys.stderr,flush=True)
            result['toolchain'][name]={'version':_version(binary),'flags':list(FLAGS)}
            checks={}
            for mode in ('optimized','asan_ubsan'):
                flags=FLAGS if mode=='optimized' else ('-O1','-mavx2','-std=c++17','-ffp-contract=off','-fsanitize=address,undefined','-fno-sanitize-recover=all','-fno-omit-frame-pointer','-fno-pie','-no-pie')
                exe=cwd/(name+'-'+mode);run([binary,*flags,str(src),'-o',str(exe)])
                check=json.loads(run([str(exe)],stage=mode,memory=None if mode=='asan_ubsan' else 1024*1024*1024))
                if (check.get('verified') is not True or check.get('cases_per_variant')!=192
                    or check.get('left_bitwise_checks')!=192 or set(check.get('variants',{}))!=set(VARIANTS)):
                    raise BenchmarkStageError('correctness','incomplete full procedure verification matrix')
                checks[mode]=check
            result['verification'].append({'compiler':name,**checks})
            assembly=cwd/(name+'.s');run([binary,*FLAGS,'-S',str(src),'-o',str(assembly)])
            asm=assembly.read_text();body=re.search(r'^hh_left_simd:.*?\.size\s+hh_left_simd\b',asm,re.M|re.S)
            operations=[op for op in ('vmul'+('ps' if scalar_type=='float' else 'pd'),'vadd'+('ps' if scalar_type=='float' else 'pd'),'vsub'+('ps' if scalar_type=='float' else 'pd')) if body and re.search(r'\b'+op+r'\b[^\n]*%ymm',body.group())]
            if len(operations)!=3 or re.search(r'\bvfm(?:add|sub)\w*',asm): raise BenchmarkStageError('simd','left SIMD instructions missing or FMA found')
            result['simd_evidence'].append({'compiler':name,'function':'hh_left_simd','operations':operations,'width':config['width']})
            exe=cwd/(name+'-optimized')
            print(f'{scalar_type}/{name}: whole-procedure paired timing',file=sys.stderr,flush=True)
            for measurement in json.loads(run([str(exe),'bench'],stage='benchmark')):
                channels=measurement['samples_us']
                pairs={f'{a}/{b}':comparison(channels[a],channels[b]) for a,b in (
                    *(( 'original',v) for v in VARIANTS[1:]),('N1','MVV'),('N4','MVV'),
                    ('SIMD_N1','SIMD_MVV'),('SIMD_N4','SIMD_MVV'),('N1','SIMD_N1'),('N4','SIMD_N4'),('MVV','SIMD_MVV'))}
                result['measurements'].append({'compiler':name,**measurement,'comparisons':pairs})
            print(f'{scalar_type}/{name}: separate phase profiles',file=sys.stderr,flush=True)
            for profile in json.loads(run([str(exe),'profile'],stage='profiling')):
                channels=profile['phase_samples_us']
                if set(channels)!=set(PHASES) or any(len(series)!=9 or any(type(v) not in {int,float} or not math.isfinite(v) or v<0 for v in series) for series in channels.values()):
                    raise BenchmarkStageError('profiling','invalid phase samples')
                medians={p:median(channels[p]) for p in PHASES};total=sum(medians.values())
                result['phase_profiles'].append({'compiler':name,**profile,'medians_us':medians,
                    'fractions_of_profiled_sum':{p:t/total if total>0 else None for p,t in medians.items()},'used_for_selection':False})
    result['selection']=select_procedure_candidate(result['measurements'],VARIANTS)
    result.update(success=True,validation_passed=True)
    return result
