"""Recognition, generation and fail-closed portfolio selection."""
import copy
import hashlib
from pathlib import Path

import pytest

from Backend.checked_leading_vectors import analyze_leading_vectors, discover_leading_vectors_plans, numeric_config
from Backend.checked_row_simd import build_row_candidates, build_row_simd_candidate, ROW_VARIANTS
from Backend.checked_transformations import PlanRejected
from Backend.leading_vectors_pipeline import run_leading_vectors
from Backend.leading_vectors_runner import _harness
from Backend.row_simd_selection import COMPILERS, ROW_BENCH_GEOMETRIES, select_row_candidate

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT/'examples/e41_leading_vectors.cpp').read_text()
ALIASES = (ROOT/'examples/e42_row_pointer.cpp').read_text()


def portfolio(source=SOURCE):
    plan, = discover_leading_vectors_plans(source)
    candidates = build_row_candidates(source,plan)
    case_count = numeric_config(analyze_leading_vectors(source,loop_offset=plan.loop_offset).scalar_type)["cases"]
    result = dict(success=True,validation_passed=True,source_sha256=plan.source_sha256,
                  candidate_hashes={v:hashlib.sha256(c.encode()).hexdigest() for v,c in candidates.items()},
                  verification=[],performance=[])
    for compiler in COMPILERS:
        for variant, speed in zip(ROW_VARIANTS,(1.5,2.0,1.25)):
            coverage=dict(verified=True,cases=case_count,fast_cases=100,fallback_cases=100)
            result['verification'].append(dict(compiler=compiler,variant=variant,optimized=coverage,asan_ubsan=coverage))
            for rows,n,lda,start in ROW_BENCH_GEOMETRIES:
                result['performance'].append(dict(compiler=compiler,variant=variant,rows=rows,n=n,lda=lda,start=start,
                    valid=True,original_samples_us=[20.0]*15,optimized_samples_us=[20.0/speed]*15))
    result['selection']=select_row_candidate(result['performance'],ROW_VARIANTS)
    return result


@pytest.mark.parametrize('source',[
    ALIASES,
    ALIASES.replace('&matrix[offset]','matrix + offset'),
    ALIASES.replace('&matrix[offset]','offset + matrix'),
    ALIASES.replace('matrix[i + offset]','row_data[i]'),
    SOURCE.replace('row * lda + i','(i + (lda * row) + 0)'),
    SOURCE.replace('scalar += matrix[row * lda + i] * vector[i]',
                   'scalar = scalar + vector[i] * matrix[i + lda * row]'),
])
def test_equivalent_forms_discovered_and_preserve_fallback(source):
    shape=analyze_leading_vectors(source)
    assert (shape.matrix,shape.vector,shape.rows,shape.lda,shape.start,shape.upper)==('matrix','vector','rows','lda','start','n')
    plan, = discover_leading_vectors_plans(source)
    candidates=build_row_candidates(source,plan)
    original_loop=source.encode()[shape.loop_offset:shape.end_offset].decode()
    assert set(candidates)==set(ROW_VARIANTS)
    for variant,code in candidates.items():
        assert original_loop in code
        assert code==build_row_candidates(source,plan)[variant]
        assert '_mm256_mul_pd' in code and '_mm256_sub_pd' in code
    assert '_mm256_loadu_pd' in candidates['N1'] and 'Pleaders' not in candidates['N4']


@pytest.mark.parametrize('source',[
    ALIASES.replace('const int first = start','volatile int first = start'),
    ALIASES.replace('scalar = gamma * scalar;','scalar = gamma * scalar; first++;'),
    ALIASES.replace('scalar = gamma * scalar;','scalar = gamma * scalar; row_data++;'),
    ALIASES.replace('&matrix[offset]','&matrix[offset + 1]'),
    ALIASES.replace('matrix[i + offset]','matrix[i + offset + 1]'),
    ALIASES.replace('last = n','last = lda'),
    ALIASES.replace('offset = lda * row','offset = start * row'),
    ALIASES.replace('double* row_data','volatile double* row_data'),
    ALIASES.replace('const int row_count = rows;','const int row_count = rows; matrix[0]=0;'),
])
def test_alias_near_matches_rejected(source):
    with pytest.raises(PlanRejected):
        discover_leading_vectors_plans(source)


def test_native_generator_revalidates_and_does_not_rewrite_names():
    source=SOURCE.replace('matrix','NROLE0').replace('vector','NORIGINAL').replace('scalar','Pbase')
    plan, = discover_leading_vectors_plans(source)
    candidate=build_row_simd_candidate(source,plan,'N4')
    assert 'Pbase += NROLE0[row * lda + i] * NORIGINAL[i]' in candidate
    with pytest.raises(PlanRejected):
        build_row_simd_candidate(source+'\n',plan,'N4')
    with pytest.raises(PlanRejected):
        build_row_simd_candidate(source,plan,'N8')


def test_portfolio_harness_times_production_and_verifies_every_variant():
    plan, = discover_leading_vectors_plans(ALIASES)
    candidates=build_row_candidates(ALIASES,plan)
    harness=_harness(ALIASES,candidates['MVV'],analyze_leading_vectors(ALIASES),15,instrument=False,
                     alternatives={v:candidates[v] for v in ('N1','N4')})
    assert '++mvv_fast_hits' not in harness
    assert 'samples_us' in harness and 'asm volatile' in harness
    assert 'native_N1,native_N4,transformed' in harness


def test_harness_renames_ast_identifier_instead_of_signature_comment():
    from Backend.leading_vectors_experiment import build_experiment_source
    source='// void householder_rows(double* matrix) — пример\n'+SOURCE
    plan,=discover_leading_vectors_plans(source)
    candidates=build_row_candidates(source,plan)
    harness=_harness(source,candidates['MVV'],analyze_leading_vectors(source),15,
                     alternatives={v:candidates[v] for v in ('N1','N4')})
    assert harness.count('// void householder_rows(double* matrix)')==4
    assert 'void __attribute__((noinline)) mvv_original(' in harness
    assert 'void __attribute__((noinline)) exp_original_source(' in build_experiment_source(source,quick=True)


def test_selects_fastest_only_after_every_configuration_passes():
    report=portfolio()
    assert report['selection']['selected_variant']=='N4'
    # Claimed aggregate speedup cannot hide a regression at a single geometry.
    next(p for p in report['performance'] if p['variant']=='N4' and p['compiler']=='Clang')['optimized_samples_us']=[40.0]*15
    assert select_row_candidate(report['performance'],ROW_VARIANTS)['selected_variant']=='N1'


@pytest.mark.parametrize('failure',['missing','duplicate','zero','nan','noise','short','clock','unverified','regression'])
def test_retains_original_for_incomplete_or_unconfirmed_measurements(failure):
    report=portfolio()
    rows=report['performance']
    for variant in ROW_VARIANTS:
        row=next(p for p in rows if p['variant']==variant)
        if failure=='missing': rows.remove(row)
        elif failure=='duplicate': rows.append(copy.deepcopy(row))
        elif failure=='zero': row['optimized_samples_us'][0]=0
        elif failure=='nan': row['optimized_samples_us'][0]=float('nan')
        elif failure=='noise': row['optimized_samples_us']=[2,19,4,18,6,17,8,16,10,15,12,14,13,7,5]
        elif failure=='short': row['optimized_samples_us']=row['optimized_samples_us'][:3]
        elif failure=='clock': row['optimized_samples_us']=[0.5]*15
        elif failure=='regression': row['optimized_samples_us']=[21]*15
    validated=() if failure=='unverified' else ROW_VARIANTS
    assert select_row_candidate(rows,validated)['selected_variant']=='original'


def test_pipeline_regenerates_selected_code_and_recomputes_decision():
    report=portfolio(ALIASES)
    class Queue:
        def leading_vectors(self,*args,**kwargs): return report
    result=run_leading_vectors(ALIASES,Queue(),allow_numeric_tolerance=True)
    assert result['status']=='verified' and result['selected_variant']=='N4'
    plan,=discover_leading_vectors_plans(ALIASES)
    assert result['candidate_code']==build_row_candidates(ALIASES,plan)['N4']
    assert result['geometry']['preparation_in_timing'] is False
    report['selection']['selected_variant']='MVV'
    assert run_leading_vectors(ALIASES,Queue(),allow_numeric_tolerance=True)['reason_code']=='selection_mismatch'


@pytest.mark.parametrize('field',['candidate_hashes','verification'])
def test_pipeline_rejects_incomplete_provenance(field):
    report=portfolio()
    report[field]={} if field=='candidate_hashes' else []
    class Queue:
        def leading_vectors(self,*args,**kwargs): return report
    assert run_leading_vectors(SOURCE,Queue(),allow_numeric_tolerance=True)['status']=='verification_failed'


def test_pipeline_retains_exact_original_when_gain_is_absent():
    report=portfolio()
    for row in report['performance']: row['optimized_samples_us']=[25]*15
    report['selection']=select_row_candidate(report['performance'],ROW_VARIANTS)
    class Queue:
        def leading_vectors(self,*args,**kwargs): return report
    result=run_leading_vectors(SOURCE,Queue(),allow_numeric_tolerance=True)
    assert result['status']=='original_retained' and result['candidate_code']==SOURCE and result['diff']==''


def test_malformed_geometry_or_missing_performance_does_not_select():
    report=portfolio()
    for row in report['performance']: row['rows']=[]
    assert select_row_candidate(report['performance'],ROW_VARIANTS)['selected_variant']=='original'
    assert select_row_candidate(None,ROW_VARIANTS)['selected_variant']=='original'
