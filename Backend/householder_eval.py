"""Owned full-procedure evaluation; no claim to transform arbitrary Hessenberg code."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from .benchmarker import BenchmarkStageError
from .checked_compiler_feedback import _version
from .checked_leading_vectors import analyze_leading_vectors,discover_leading_vectors_plans
from .checked_row_simd import build_row_candidates
from .leading_vectors_runner import FLAGS,_rename_kernel
from .leading_vectors_conditions import comparison

KERNEL='''void householder_rows(double* matrix,const double* vector,int rows,int lda,int start,int n,double gamma) {
    for(int row=0;row<rows;++row) {
        double scalar=0.0;
        for(int i=start;i<n;++i) { scalar+=matrix[row*lda+i]*vector[i]; }
        scalar*=gamma;
        for(int i=start;i<n;++i) { matrix[row*lda+i]-=scalar*vector[i]; }
    }
}
'''


def build_householder_source(samples=15):
    if type(samples) is not int or samples<9 or samples>51 or samples%2==0: raise ValueError('odd samples 9..51 required')
    plan,=discover_leading_vectors_plans(KERNEL)
    shape=analyze_leading_vectors(KERNEL)
    codes={'original':KERNEL,**build_row_candidates(KERNEL,plan)}
    kernels='\n'.join(_rename_kernel(code,KERNEL,shape,'hh_'+variant) for variant,code in codes.items())
    template=(Path(__file__).resolve().parents[1]/'eval/householder_hessenberg.cpp').read_text(encoding='utf-8')
    return template.replace('@@KERNELS@@',kernels).replace('@@SAMPLES@@',str(samples))


def run_householder(engine,samples=15):
    source=build_householder_source(samples)
    result={'success':False,'validation_passed':False,'procedure':'unblocked real Hessenberg reduction with explicit Q',
        'source_sha256':hashlib.sha256(source.encode()).hexdigest(),'verification':[],'measurements':[],'toolchain':{},
        'timing_scope':'vector construction, scalar left update, full row right update and Q accumulation; includes MVV preparation',
        'limits':{'residual':1e-10,'orthogonality':1e-10,'hessenberg':1e-10,'before_cleanup':1e-10},
        'kernel_numeric_policy':{'atol':1e-12,'rtol':1e-10},
        'procedure_numeric_policy':'independent normalized residual, orthogonality and structure; H/Q differences are diagnostic only',
        'samples':samples,
        'cpu_affinity':sorted(os.sched_getaffinity(0)) if hasattr(os,'sched_getaffinity') else None}
    with tempfile.TemporaryDirectory(prefix='isac-hessenberg-') as directory:
        cwd=Path(directory)
        if os.name=='posix' and engine.sandbox_uid is not None: os.chown(cwd,engine.sandbox_uid,engine.sandbox_gid or engine.sandbox_uid)
        src=cwd/'householder.cpp';src.write_text(source,encoding='utf-8')
        def run(command,stage='compile',memory=1024*1024*1024):
            process=engine._run_process(command,cwd=cwd,timeout=180,memory_limit=memory,cpu_limit=180)
            if process.returncode: raise BenchmarkStageError(stage,(process.stderr or process.stdout)[-2500:])
            return process.stdout
        for name,binary in (('GCC','g++'),('Clang','clang++')):
            if not shutil.which(binary): raise BenchmarkStageError('compile','GCC and Clang required')
            result['toolchain'][name]={'version':_version(binary),'flags':list(FLAGS)}
            checks={}
            for mode in ('optimized','asan_ubsan'):
                flags=FLAGS if mode=='optimized' else ('-O1','-mavx2','-std=c++17','-ffp-contract=off','-fsanitize=address,undefined','-fno-sanitize-recover=all','-fno-omit-frame-pointer','-fno-pie','-no-pie')
                exe=cwd/(name+'-'+mode)
                run([binary,*flags,str(src),'-o',str(exe)])
                check=json.loads(run([str(exe)],stage=mode,memory=None if mode=='asan_ubsan' else 1024*1024*1024))
                if check.get('verified') is not True or check.get('cases_per_variant')!=160 or set(check.get('variants',{}))!={'original','N1','N4','MVV'}:
                    raise BenchmarkStageError('correctness','incomplete full-procedure matrix')
                checks[mode]=check
            result['verification'].append({'compiler':name,**checks})
            timed=cwd/(name+'-optimized')
            for m in json.loads(run([str(timed),'bench'],stage='benchmark')):
                samples_us=m['samples_us']
                comparisons={f'{ref}/{variant}':comparison(samples_us[ref],samples_us[variant]) for ref in ('original','N1','N4') for variant in ('N1','N4','MVV') if ref!=variant}
                result['measurements'].append({'compiler':name,**m,'comparisons':comparisons})
    result.update(success=True,validation_passed=True)
    return result
