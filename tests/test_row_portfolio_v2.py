from dataclasses import asdict
from pathlib import Path
import copy,hashlib,json,shutil,subprocess
import pytest
from Backend.checked_leading_vectors import analyze_leading_vectors,discover_leading_vectors_plans
from Backend.checked_row_simd import build_row_candidates,ROW_VARIANTS
from Backend.checked_transformations import PlanRejected
from Backend.row_scenario import build_row_scenario
from Backend.row_geometry_selection import geometries,select_geometry_candidates,build_geometry_dispatch,confirm_dispatch_selection,REGIMES
from Backend.row_portfolio_harness import build_harness,verification_case_count
from Backend.leading_vectors_pipeline import run_leading_vectors

ROOT=Path(__file__).resolve().parents[1]
BASE=(ROOT/'examples/e41_leading_vectors.cpp').read_text()
BINDINGS={'matrix_offset':3,'vector_offset':2,'vector_step':2}

@pytest.mark.parametrize('filename,bindings',[
    ('e41_leading_vectors.cpp',None),('e46_strided_submatrix.cpp',BINDINGS),
    ('e47_column_major_rows.cpp',None),('e48_pointer_rows.cpp',None)])
def test_explicit_ir_memory_views_and_long_row_generation(filename,bindings):
    source=(ROOT/'examples'/filename).read_text();plan,=discover_leading_vectors_plans(source)
    shape=analyze_leading_vectors(source);ir=shape.kernel_ir
    assert ir.phases==('dot','scale','update') and ir.reduction_end==ir.update_end
    scenario=build_row_scenario(shape,plan.source_sha256,bindings)
    assert scenario['contract']['integer_domain']['n'][1]>=32769
    candidates=build_row_candidates(source,plan)
    for code in candidates.values():
        assert code.index('ISAC_ROW_DOT')<code.index('ISAC_ROW_UPDATE')
        assert '8192' in code and '1048576' in code
        assert 'dot *= gamma' in code or 'scalar *= gamma' in code
    if filename=='e46_strided_submatrix.cpp':
        assert ir.matrix.offset==('parameter','matrix_offset') and ir.vector.column_stride==('parameter','vector_step')
        assert 'if (gamma == 0.0) return;' in candidates['N4']
    if filename=='e48_pointer_rows.cpp':assert ir.matrix.layout=='row_pointers'


@pytest.mark.parametrize('mutation',[
    lambda s:s.replace('current[i] -= dot','current[i+1] -= dot'),
    lambda s:s.replace('dot *= gamma;','dot *= gamma; vector_step++;'),
    lambda s:s.replace('double dot = 0.0','static double dot = 0.0'),
    lambda s:s.replace('double* current','volatile double* current'),
    lambda s:s.replace('if (gamma == 0.0) return;','if (++rows == 0) return;'),
    lambda s:s.replace('i * vector_step','i * row'),
])
def test_extended_near_matches_fail_closed(mutation):
    source=(ROOT/'examples/e46_strided_submatrix.cpp').read_text()
    with pytest.raises(PlanRejected):discover_leading_vectors_plans(mutation(source))


def measurements(shape):
    records=[]
    for g in geometries(shape):
        for c in ('GCC','Clang'):
            for regime in REGIMES:
                for variant in ROW_VARIANTS:
                    winner='N1' if g[1]<8193 else 'N4'
                    speed=1.5 if variant==winner else .8
                    records.append(dict(compiler=c,regime=regime,variant=variant,rows=g[0],n=g[1],lda=g[2],start=g[3],offset=g[4],
                        valid=True,original_samples_us=[20.]*31,optimized_samples_us=[20./speed]*31,sample_batch_us=[20000.]*31,
                        llc_bytes=32*1024**2,working_set_bytes=(128 if regime=='beyond_llc' else 8)*1024**2,allocated_batch_bytes=(128 if regime=='beyond_llc' else 8)*1024**2,independent_inputs=True))
    return records


def test_different_winners_per_geometry_and_unmeasured_fallback():
    shape=analyze_leading_vectors(BASE);records=measurements(shape)
    selected=select_geometry_candidates(records,shape)
    assert selected['selected_variant']=='adaptive'
    assert {c['variant'] for c in selected['geometry_choices']}=={'N1','N4'}
    plan,=discover_leading_vectors_plans(BASE)
    code=build_geometry_dispatch(BASE,plan,selected)
    assert 'ISAC_MVV_FALLBACK' in code and '==32769' in code and '%32' in code
    # A bogus cache-only row may not qualify a streaming decision.
    next(r for r in records if r['regime']=='beyond_llc')['working_set_bytes']=1024
    rejected=select_geometry_candidates(records,shape)
    assert rejected['geometry_choices'][0]['variant']=='original'


@pytest.mark.parametrize('bad',['duplicate','missing','noise','no_streaming','tiny_batch'])
def test_geometry_evidence_cannot_hide_missing_or_bad_measurements(bad):
    shape=analyze_leading_vectors(BASE);records=measurements(shape)
    target=next(r for r in records if r['variant']=='N1')
    if bad=='duplicate':records.append(copy.deepcopy(target))
    elif bad=='missing':records.remove(target)
    elif bad=='noise':target['optimized_samples_us']=[1.,30.]*15+[2.]
    elif bad=='no_streaming':next(r for r in records if r['regime']=='beyond_llc' and r['variant']=='N1')['independent_inputs']=False
    else:target['sample_batch_us']=[.5]*31
    assert select_geometry_candidates(records,shape)['geometry_choices'][0]['variant']=='original'


def test_pipeline_requires_dispatcher_identity_and_sanitizers():
    shape=analyze_leading_vectors(BASE);plan,=discover_leading_vectors_plans(BASE)
    candidates=build_row_candidates(BASE,plan);scenario=build_row_scenario(shape,plan.source_sha256)
    records=measurements(shape);selection=select_geometry_candidates(records,shape)
    dispatcher_records=[{**r,'variant':'adaptive'} for r in records if r['variant']==('N1' if r['n']<8193 else 'N4')]
    selection=confirm_dispatch_selection(selection,dispatcher_records)
    dispatcher=build_geometry_dispatch(BASE,plan,selection)
    coverage=dict(verified=True,cases=verification_case_count(4),fast_cases=20,fallback_cases=20)
    report=dict(schema_version=3,success=True,validation_passed=True,source_sha256=plan.source_sha256,
        candidate_hashes={k:hashlib.sha256(v.encode()).hexdigest() for k,v in candidates.items()},
        kernel_ir=json.loads(json.dumps(asdict(shape.kernel_ir))),scenario=scenario['contract'],scenario_sha256=scenario['sha256'],
        verification=[dict(compiler=c,variant=v,optimized=coverage,asan_ubsan=coverage) for c in ('GCC','Clang') for v in ROW_VARIANTS],
        dispatcher_verification=[dict(compiler=c,variant='adaptive',optimized=coverage,asan_ubsan=coverage) for c in ('GCC','Clang')],
        dispatcher_sha256=hashlib.sha256(dispatcher.encode()).hexdigest(),selection=selection,performance=records,dispatcher_performance=dispatcher_records,context={},toolchain={})
    report['dispatcher_attempts']=[{'source_sha256':report['dispatcher_sha256'],'performance':dispatcher_records,'verification':report['dispatcher_verification']}]
    class Queue:
        def leading_vectors(self,*args,**kwargs):return report
    assert run_leading_vectors(BASE,Queue(),allow_numeric_tolerance=True)['candidate_code']==dispatcher
    score=next(iter(report['selection']['candidates'].values()))['N1']
    saved=score['geometric_mean_speedup']
    score['geometric_mean_speedup']=saved+2e-16
    assert run_leading_vectors(BASE,Queue(),allow_numeric_tolerance=True)['status']=='verified'
    score['geometric_mean_speedup']=saved+0.001
    assert run_leading_vectors(BASE,Queue(),allow_numeric_tolerance=True)['reason_code']=='selection_mismatch'
    score['geometric_mean_speedup']=saved
    report['dispatcher_verification']=[]
    assert run_leading_vectors(BASE,Queue(),allow_numeric_tolerance=True)['reason_code']=='dispatcher_verification'


def test_dispatcher_pruning_never_retries_a_failed_geometry():
    shape=analyze_leading_vectors(BASE);initial=select_geometry_candidates(measurements(shape),shape)
    records=[{**r,'variant':'adaptive'} for r in measurements(shape) if r['variant']==('N1' if r['n']<8193 else 'N4')]
    next(r for r in records if r['n']==64)['optimized_samples_us']=[40.]*31
    pruned=confirm_dispatch_selection(initial,records)
    assert pruned['selected_variant']=='adaptive' and pruned['dispatcher_confirmed'] is False
    assert pruned['geometry_choices'][0]['variant']=='original'
    good=[{**r,'variant':'adaptive'} for r in measurements(shape) if r['variant']==('N1' if r['n']<8193 else 'N4')]
    final=confirm_dispatch_selection(pruned,good)
    assert final['dispatcher_confirmed'] and final['geometry_choices'][0]['variant']=='original'
    rejected=confirm_dispatch_selection(initial,[])
    assert rejected['selected_variant']=='original' and 'исходник сохранён' in rejected['reason']


def test_float_scenario_dispatch_uses_the_actual_parameter_precision():
    source=BASE.replace('double','float').replace('float gamma)','float gamma, float extra)')
    shape=analyze_leading_vectors(source);plan,=discover_leading_vectors_plans(source)
    selection={'geometry_choices':[{'geometry':list(geometries(shape)[0]),'variant':'N4'}]}
    code=build_geometry_dispatch(source,plan,selection,{'extra':0.13})
    assert 'extra==static_cast<float>(0.13)' in code


def test_pointer_geometry_repetitions_agree_and_dispatch_checks_physical_pitch():
    source=(ROOT/'examples/e48_pointer_rows.cpp').read_text();shape=analyze_leading_vectors(source)
    records=measurements(shape)
    selected=select_geometry_candidates(records,shape)
    assert selected['geometry_choices'][0]['variant']=='N1'
    next(r for r in records if r['n']==64 and r['lda']==65 and r['variant']=='N1')['optimized_samples_us']=[40.]*31
    assert all(c['variant']=='original' for c in select_geometry_candidates(records,shape)['geometry_choices'][:2])
    plan,=discover_leading_vectors_plans(source)
    code=build_geometry_dispatch(source,plan,selected)
    assert 'check_row' in code and '8LL' in code and 'return false' in code


def test_reduction_and_write_ranges_are_independent_and_bound_separately():
    source=(ROOT/'examples/e49_independent_update_range.cpp').read_text();shape=analyze_leading_vectors(source)
    assert shape.kernel_ir.reduction_end==('parameter','n')
    assert shape.kernel_ir.update_end==('parameter','write_last')
    plan,=discover_leading_vectors_plans(source)
    build_row_scenario(shape,plan.source_sha256,dict(write_first=1,write_last=512))
    for code in build_row_candidates(source,plan).values():
        assert 'Puend' not in code and 'write_last' in code
        assert '_ustart' in code and '_accessend' in code


def test_guards_and_surrounding_passes_are_preserved_together():
    source=(ROOT/'examples/e45_row_scenario.cpp').read_text()
    source=source.replace('    for (int row', '    if (gamma == 0.0) return;\n    for (int row',1)
    shape=analyze_leading_vectors(source)
    assert shape.context_loops==2
    plan,=discover_leading_vectors_plans(source)
    for code in build_row_candidates(source,plan).values():
        assert 'if (gamma == 0.0) return;' in code and 'matrix[row * lda + i] *= gain' in code
        assert 'matrix[row * lda + i] += gain * vector[i]' in code


@pytest.mark.parametrize('mutation',[
    lambda s:s.replace('double scalar = 0.0','static double scalar = 0.0'),
    lambda s:s.replace('double scalar = 0.0','thread_local double scalar = 0.0'),
    lambda s:s.replace('for (int row','for (static int row'),
    lambda s:s.replace('for (int i','for (static int i'),
])
def test_persistent_reduction_or_induction_state_is_rejected(mutation):
    with pytest.raises(PlanRejected):discover_leading_vectors_plans(mutation(BASE))


def test_user_marker_comments_and_counter_names_are_not_instrumented():
    source='// /* ISAC_ROW_SIMD_FAST_PATH */\n'+BASE.replace('double gamma)','double gamma, int fast_hits)')
    shape=analyze_leading_vectors(source);plan,=discover_leading_vectors_plans(source)
    text=build_harness(source,build_row_candidates(source,plan),shape,31,32*1024**2,dict(fast_hits=1))
    assert text.count('// /* ISAC_ROW_SIMD_FAST_PATH */')==4
    assert '++::fast_hits' in text and '++::fallback_hits' in text
    assert '// /* ISAC_ROW_SIMD_FAST_PATH */ ++' not in text


@pytest.mark.skipif(not shutil.which('g++'),reason='Linux GCC toolchain required')
@pytest.mark.parametrize('filename,expected_fast',[('e41_leading_vectors.cpp',3),('e48_pointer_rows.cpp',6)])
def test_compiled_dispatcher_covers_fast_and_unmeasured_original_paths(tmp_path,filename,expected_fast):
    source=(ROOT/'examples'/filename).read_text()
    shape=analyze_leading_vectors(source);plan,=discover_leading_vectors_plans(source)
    selection={'geometry_choices':[{'geometry':list(geometries(shape)[0]),'variant':'N4'}]}
    dispatcher=build_geometry_dispatch(source,plan,selection)
    text=build_harness(source,build_row_candidates(source,plan),shape,31,32*1024**2,dispatcher=dispatcher)
    path=tmp_path/'dispatch.cpp';path.write_text(text);exe=tmp_path/'dispatch'
    subprocess.run(['g++','-O3','-mavx2','-std=c++17','-ffp-contract=off',str(path),'-o',str(exe)],check=True,capture_output=True)
    records=json.loads(subprocess.run([str(exe)],check=True,capture_output=True,text=True).stdout)
    result,=records
    assert result['variant']=='adaptive'
    assert result['result']['verified'] and result['result']['fast_cases']==expected_fast
    assert result['result']['fallback_cases']==verification_case_count(4)-expected_fast


@pytest.mark.skipif(not shutil.which('g++'),reason='Linux GCC toolchain required')
def test_pointer_dispatcher_rejects_unmeasured_physical_row_spacing(tmp_path):
    source=(ROOT/'examples/e48_pointer_rows.cpp').read_text()
    shape=analyze_leading_vectors(source);plan,=discover_leading_vectors_plans(source)
    selection={'geometry_choices':[{'geometry':list(geometries(shape)[0]),'variant':'N4'}]}
    dispatcher=build_geometry_dispatch(source,plan,selection)
    text=build_harness(source,build_row_candidates(source,plan),shape,31,32*1024**2,dispatcher=dispatcher)
    signature='static long long memory_rs(int rows,int lda,int start,int n) { return '
    assert text.count(signature)==1
    text=text.replace(signature,signature+'1+')
    path=tmp_path/'spacing.cpp';path.write_text(text);exe=tmp_path/'spacing'
    subprocess.run(['g++','-O3','-mavx2','-std=c++17','-ffp-contract=off',str(path),'-o',str(exe)],check=True,capture_output=True)
    record,=json.loads(subprocess.run([str(exe)],check=True,capture_output=True,text=True).stdout)
    assert record['result']['verified'] and record['result']['fast_cases']==0
    assert record['result']['fallback_cases']==verification_case_count(4)


@pytest.mark.skipif(not shutil.which('g++'),reason='Linux GCC toolchain required')
@pytest.mark.parametrize('precision',['double','float'])
def test_compiled_fast_paths_with_nonfinite_inputs(tmp_path,precision):
    source=BASE if precision=='double' else BASE.replace('double','float').replace('0.0;','0.0f;')
    shape=analyze_leading_vectors(source);plan,=discover_leading_vectors_plans(source)
    text=build_harness(source,build_row_candidates(source,plan),shape,31,32*1024**2)
    text=text.replace('profile:{0,1,2}','profile:{0,1,3}')
    path=tmp_path/'nonfinite.cpp';path.write_text(text);exe=tmp_path/'nonfinite'
    subprocess.run(['g++','-O1','-mavx2','-std=c++17','-ffp-contract=off','-fsanitize=address,undefined','-fno-pie','-no-pie',str(path),'-o',str(exe)],check=True,capture_output=True)
    records=json.loads(subprocess.run([str(exe)],check=True,capture_output=True,text=True).stdout)
    assert all(r['result']['verified'] and r['result']['fast_cases']>0 for r in records)


@pytest.mark.skipif(not shutil.which('g++'),reason='Linux GCC toolchain required')
def test_pointer_table_with_overlapping_rows_uses_exact_original_path(tmp_path):
    from Backend.leading_vectors_runner import _rename_kernel
    source=(ROOT/'examples/e48_pointer_rows.cpp').read_text();shape=analyze_leading_vectors(source)
    plan,=discover_leading_vectors_plans(source);candidates=build_row_candidates(source,plan)
    code='#include <cstring>\nstatic int fast=0,fallback=0;\n'+_rename_kernel(source,source,shape,'reference')
    code+=_rename_kernel(candidates['N4'],source,shape,'candidate').replace('/* ISAC_ROW_SIMD_FAST_PATH */','++fast;').replace('/* ISAC_ROW_SIMD_FALLBACK */','++fallback;')
    code+='\nint main(){double a[48],b[48],v[16];for(int i=0;i<48;++i)a[i]=b[i]=i*.03125;for(int i=0;i<16;++i)v[i]=.5;double* x[]={a,a};double* y[]={b,b};reference(x,v,2,1,12,.13);candidate(y,v,2,1,12,.13);return fast!=0 || fallback!=1 || std::memcmp(a,b,sizeof(a));}'
    path=tmp_path/'overlap.cpp';path.write_text(code);exe=tmp_path/'overlap'
    subprocess.run(['g++','-O1','-mavx2','-std=c++17','-ffp-contract=off','-fsanitize=address,undefined','-fno-pie','-no-pie',str(path),'-o',str(exe)],check=True,capture_output=True)
    subprocess.run([str(exe)],check=True,capture_output=True)


@pytest.mark.skipif(not shutil.which('g++'),reason='Linux GCC toolchain required')
@pytest.mark.parametrize('filename,bindings,precision',[
    ('e41_leading_vectors.cpp',None,'double'),('e41_leading_vectors.cpp',None,'float'),
    ('e46_strided_submatrix.cpp',BINDINGS,'double'),('e47_column_major_rows.cpp',None,'double'),
    ('e48_pointer_rows.cpp',None,'double'),
    ('e49_independent_update_range.cpp',dict(write_first=1,write_last=512),'double')])
def test_compiled_portfolio_full_buffers_long_rows_and_aliases(tmp_path,filename,bindings,precision):
    if not shutil.which('g++'):pytest.skip('Linux GCC toolchain required')
    source=(ROOT/'examples'/filename).read_text()
    if precision=='float':source=source.replace('double','float').replace('0.0;','0.0f;')
    shape=analyze_leading_vectors(source);plan,=discover_leading_vectors_plans(source)
    text=build_harness(source,build_row_candidates(source,plan),shape,31,32*1024**2,bindings)
    path=tmp_path/'check.cpp';path.write_text(text);exe=tmp_path/'check'
    subprocess.run(['g++','-O3','-mavx2','-std=c++17','-ffp-contract=off',str(path),'-o',str(exe)],check=True,capture_output=True)
    result=subprocess.run([str(exe)],check=True,capture_output=True,text=True)
    records=json.loads(result.stdout)
    assert {r['variant'] for r in records}==set(ROW_VARIANTS)
    assert all(r['result']['cases']==verification_case_count(8 if precision=='float' else 4) and r['result']['fast_cases']>0 and r['result']['fallback_cases']>0 for r in records)
