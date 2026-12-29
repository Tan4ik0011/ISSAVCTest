"""Full-procedure decisions and invariant checks, including the new left SIMD path."""
import os
from pathlib import Path
import shutil
import pytest
from Backend.benchmarker import BenchmarkEngine
from Backend.householder_phases import GEOMETRIES,VARIANTS,build_householder_phases_source,procedure_policy,select_procedure_candidate
from Backend.leading_vectors_runner import FLAGS


def measurements():
    return [dict(compiler=compiler,n=n,lda=lda,offset=offset,
                 samples_us={v:[20 if v=='original' else 10 if v=='SIMD_N4' else 15]*15 for v in VARIANTS})
            for compiler in ('GCC','Clang') for n,lda,offset in GEOMETRIES]


def test_selection_requires_every_configuration_and_verification():
    rows=measurements()
    assert select_procedure_candidate(rows,VARIANTS)['selected_variant']=='SIMD_N4'
    assert select_procedure_candidate(rows[:-1],VARIANTS)['selected_variant']=='original'
    assert select_procedure_candidate(rows+rows[:1],VARIANTS)['selected_variant']=='original'
    assert select_procedure_candidate(rows,())['selected_variant']=='original'
    for candidate in VARIANTS[1:]: rows[-1]['samples_us'][candidate]=[30]*15
    assert select_procedure_candidate(rows,VARIANTS)['selected_variant']=='original'


def test_timer_limited_or_unstable_results_do_not_select():
    rows=measurements()
    for variant in VARIANTS[1:]: rows[0]['samples_us'][variant]=[.5]*15
    assert select_procedure_candidate(rows,VARIANTS)['selected_variant']=='original'
    for variant in VARIANTS[1:]: rows[0]['samples_us'][variant]=list(range(5,20))
    assert select_procedure_candidate(rows,VARIANTS)['selected_variant']=='original'


@pytest.mark.parametrize('scalar_type,epsilon,cap',[('float',2**-23,1e-5),('double',2**-52,1e-10)])
def test_procedure_policy_is_scaled_and_separate_from_elementwise_kernel_tolerance(scalar_type,epsilon,cap):
    policy=procedure_policy(scalar_type)
    assert policy['epsilon']==epsilon and policy['quality_cap']==cap
    source=build_householder_phases_source(scalar_type,9)
    assert '@@' not in source
    assert f'using T={scalar_type};' in source
    assert 'hh_left_simd' in source and 'reduce<false>' in source and 'reduce<true>' in source


@pytest.mark.skipif(not shutil.which('g++'),reason='GCC required; run inside isolated benchmark runner')
@pytest.mark.parametrize('scalar_type,damage',[('float','left'),('float','right'),('float','q'),('double','left')])
def test_new_procedure_rejects_broken_phases(tmp_path,scalar_type,damage):
    source=build_householder_phases_source(scalar_type,9)
    if damage=='left':
        intrinsic='_mm256_sub_ps' if scalar_type=='float' else '_mm256_sub_pd'
        begin=source.index('extern "C" __attribute__((noinline)) void hh_left_simd')
        end=source.index('static void left_scalar',begin)
        left=source[begin:end]
        assert intrinsic in left
        source=source[:begin]+left.replace(intrinsic,intrinsic.replace('_sub_','_add_'))+source[end:]
    elif damage=='right':
        source=source.replace('kernels[variant%4](a,v.data(),n,lda,start,n,T(2));',';')
    else:
        source=source.replace('kernels[variant%4](q,v.data(),n,lda,start,n,T(2));',';')
    uid=int(os.environ['BENCHMARK_SANDBOX_UID']) if 'BENCHMARK_SANDBOX_UID' in os.environ else None
    engine=BenchmarkEngine(sandbox_uid=uid,sandbox_gid=uid)
    if uid is not None and os.name=='posix':
        os.chown(tmp_path,uid,uid)
        for parent in tmp_path.parents:
            if str(parent)=='/tmp': break
            parent.chmod(parent.stat().st_mode|0o111)
    src=tmp_path/'broken.cpp';src.write_text(source,encoding='utf-8')
    exe=tmp_path/'broken'
    compiled=engine._run_process(['g++',*FLAGS,str(src),'-o',str(exe)],cwd=tmp_path,timeout=60,memory_limit=1024*1024*1024,cpu_limit=60)
    assert compiled.returncode==0,compiled.stderr
    result=engine._run_process([str(exe)],cwd=tmp_path,timeout=30,memory_limit=1024*1024*1024,cpu_limit=30)
    assert result.returncode==2 and ('invariant failure' in result.stderr or 'scalar/SIMD left mismatch' in result.stderr)
