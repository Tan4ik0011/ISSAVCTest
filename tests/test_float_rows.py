from dataclasses import replace
from pathlib import Path
import pytest

from Backend.checked_leading_vectors import LEADING_VECTORS_FLOAT,analyze_leading_vectors,discover_leading_vectors_plans
from Backend.checked_row_simd import build_row_candidates
from Backend.checked_transformations import PlanRejected
from Backend.leading_vectors_runner import _harness
from Backend.leading_vectors_pipeline import run_leading_vectors
from Backend.pattern_service import list_patterns,run_pattern
from tests.test_row_simd import portfolio

SOURCE=(Path(__file__).resolve().parents[1]/'examples/e44_float_rows.cpp').read_text()


def test_float_recognition_and_generation_use_eight_lanes_without_double_intrinsics():
    plan,=discover_leading_vectors_plans(SOURCE)
    assert plan.template_id==LEADING_VECTORS_FLOAT
    shape=analyze_leading_vectors(SOURCE)
    assert shape.scalar_type=='float'
    candidates=build_row_candidates(SOURCE,plan)
    for code in candidates.values():
        assert '_mm256_mul_ps' in code and '_mm256_sub_ps' in code
        assert '_pd(' not in code and '__m256d' not in code
        assert 'sizeof(float)' in code
    with pytest.raises(PlanRejected): build_row_candidates(SOURCE,replace(plan,template_id='leading_vectors.fp64.v1'))
    harness=_harness(SOURCE,candidates['MVV'],shape,15,alternatives={v:candidates[v] for v in ('N1','N4')})
    assert 'offset : {8,9,10,11,12,13,14,15}' in harness
    assert 'pad : {0,1,2,3,4,5,6,7}' in harness
    assert 'std::array<std::vector<double>,4> samples' in harness
    assert 'duration<double,std::micro>' in harness


@pytest.mark.parametrize('source',[
    SOURCE.replace('float gamma','double gamma'),
    SOURCE.replace('float scalar','double scalar'),
    SOURCE.replace('const float* vector','const double* vector'),
    SOURCE.replace('float* matrix','double* matrix').replace('float* row_data','double* row_data'),
])
def test_mixed_precision_is_rejected(source):
    with pytest.raises(PlanRejected): discover_leading_vectors_plans(source)


def test_float_policy_is_independent_of_double_opt_in():
    class Queue:
        def leading_vectors(self,*args,**kwargs): return portfolio(SOURCE)
    refused=run_leading_vectors(SOURCE,Queue(),allow_numeric_tolerance=True,numeric_policy_name='mvv_tolerance')
    assert refused['status']=='numeric_policy_required' and 'float_tolerance' in refused['reason']
    result=run_pattern(SOURCE,Queue(),template_id=LEADING_VECTORS_FLOAT,floating_point_policy='float_tolerance')
    assert result['status']=='verified' and result['scalar_type']=='float'
    assert result['numeric_policy']['absolute_tolerance']==1e-6
    assert result['numeric_policy']['relative_tolerance']==1e-5
    assert result['geometry']['vector_width']==8
    assert [p['template_id'] for p in list_patterns(SOURCE)['patterns'] if p['applicable']]==[LEADING_VECTORS_FLOAT]
