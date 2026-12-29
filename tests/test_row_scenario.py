from dataclasses import asdict
import json
from pathlib import Path
import pytest
from Backend.checked_leading_vectors import analyze_leading_vectors,discover_leading_vectors_plans
from Backend.checked_transformations import PlanRejected
from Backend.checked_row_simd import build_row_candidates
from Backend.row_scenario import build_row_scenario
from Backend.leading_vectors_runner import _harness
from Backend.leading_vectors_pipeline import run_leading_vectors
from tests.test_row_simd import portfolio

SOURCE=(Path(__file__).resolve().parents[1]/'examples/e45_row_scenario.cpp').read_text()
BINDINGS=dict(pitch_extra=3,origin_shift=2,end_trim=1,damping=.5)


def test_computed_bound_recognition_and_preservation():
    shape=analyze_leading_vectors(SOURCE)
    plan,=discover_leading_vectors_plans(SOURCE)
    assert len(shape.parameter_order)==11 and (shape.lda,shape.start,shape.upper)==('lda','first','last')
    for code in build_row_candidates(SOURCE,plan).values():
        assert 'const int first = begin + origin_shift;' in code
        assert 'matrix[row * lda + i] *= gain;' in code
        assert 'matrix[row * lda + i] += gain * vector[i];' in code
    scenario=build_row_scenario(shape,plan.source_sha256,BINDINGS)
    assert scenario['contract']==json.loads(json.dumps(scenario['contract']))
    harness=_harness(SOURCE,build_row_candidates(SOURCE,plan)['MVV'],shape,15,scalar_bindings=BINDINGS)
    assert 'mvv_original('+scenario['args']+');' in harness


def test_scenario_is_required_before_queue_and_provenance_is_rechecked():
    class Queue:
        def leading_vectors(self,*args,**kwargs): raise AssertionError('no scenario, no execution')
    assert run_leading_vectors(SOURCE,Queue(),allow_numeric_tolerance=True)['status']=='scenario_required'
    plan,=discover_leading_vectors_plans(SOURCE)
    scenario=build_row_scenario(analyze_leading_vectors(SOURCE),plan.source_sha256,BINDINGS)
    report=portfolio(SOURCE)
    report['kernel_verification']=report['verification']
    class VerifiedQueue:
        def leading_vectors(self,*args,**kwargs):
            assert kwargs['scalar_bindings']==BINDINGS
            return report
    assert run_leading_vectors(SOURCE,VerifiedQueue(),allow_numeric_tolerance=True,scalar_bindings=BINDINGS)['reason_code']=='scenario_identity'
    report.update(scenario=scenario['contract'],scenario_sha256=scenario['sha256'])
    assert run_leading_vectors(SOURCE,VerifiedQueue(),allow_numeric_tolerance=True,scalar_bindings=BINDINGS)['status']=='verified'
    report['scenario']['scalar_bindings']['damping']=.9
    assert run_leading_vectors(SOURCE,VerifiedQueue(),allow_numeric_tolerance=True,scalar_bindings=BINDINGS)['reason_code']=='scenario_identity'


@pytest.mark.parametrize('bindings',[
    {**BINDINGS,'matrix':0},{**BINDINGS,'unknown':1},{**BINDINGS,'origin_shift':True},
    {**BINDINGS,'origin_shift':1.0},{**BINDINGS,'origin_shift':100000},{**BINDINGS,'origin_shift':10**400},
    {**BINDINGS,'damping':float('nan')},{**BINDINGS,'damping':'system("bad")'},
    {**BINDINGS,'rows':64},
])
def test_invalid_or_nonvarying_scenarios_are_refused(bindings):
    plan,=discover_leading_vectors_plans(SOURCE)
    with pytest.raises(PlanRejected): build_row_scenario(analyze_leading_vectors(SOURCE),plan.source_sha256,bindings)


@pytest.mark.parametrize('expression',['begin + 2147483647 - 2147483647','begin * 2 + origin_shift','begin - 2147483647'])
def test_owned_domain_does_not_execute_overflowing_or_unrepresentable_bindings(expression):
    source=SOURCE.replace('begin + origin_shift',expression)
    shape=analyze_leading_vectors(source)
    plan,=discover_leading_vectors_plans(source)
    with pytest.raises(PlanRejected): build_row_scenario(shape,plan.source_sha256,BINDINGS)


def test_integer_declarations_after_the_kernel_are_also_proved_before_execution():
    before,after=SOURCE.rsplit('    for (int row',1)
    source=before+'    const int post_limit = begin + 2147483647;\n    for (int row'+after
    plan,=discover_leading_vectors_plans(source)
    with pytest.raises(PlanRejected,match='integer intermediate'):
        build_row_scenario(analyze_leading_vectors(source),plan.source_sha256,BINDINGS)


@pytest.mark.parametrize('expression',['begin++','++begin','begin = origin_shift','begin / origin_shift'])
def test_side_effects_and_unsupported_integer_expressions_rejected(expression):
    with pytest.raises(PlanRejected): discover_leading_vectors_plans(SOURCE.replace('begin + origin_shift',expression))
