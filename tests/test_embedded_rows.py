from dataclasses import asdict
from pathlib import Path
import pytest

from Backend.checked_leading_vectors import analyze_leading_vectors,discover_leading_vectors_plans,extract_leading_kernel
from Backend.checked_row_simd import build_row_candidates
from Backend.checked_transformations import PlanRejected
from Backend.leading_vectors_pipeline import run_leading_vectors
from tests.test_row_simd import portfolio

SOURCE=(Path(__file__).resolve().parents[1]/'examples/e43_embedded_rows.cpp').read_text()


def test_embedded_kernel_splices_only_its_loop_and_extracts_isolated_copy():
    plan,=discover_leading_vectors_plans(SOURCE)
    shape=analyze_leading_vectors(SOURCE)
    assert shape.embedded and shape.context_loops==2
    for code in build_row_candidates(SOURCE,plan).values():
        assert 'matrix[row * lda + i] *= 0.5' in code
        assert 'matrix[i + lda * row] += 0.001 * vector[i]' in code
        assert code.endswith('    return;\n}\n')
    isolated=extract_leading_kernel(SOURCE,plan)
    assert '*= 0.5' not in isolated and '+= 0.001' not in isolated
    assert not analyze_leading_vectors(isolated).embedded


@pytest.mark.parametrize('source',[
    SOURCE.replace('matrix[row * lda + i] *= 0.5','gamma *= 0.5'),
    SOURCE.replace('matrix[row * lda + i] *= 0.5','matrix[row * lda + i + 1] *= 0.5'),
    SOURCE.replace('matrix[row * lda + i] *= 0.5','matrix[row * lda + i] = vector[i+1]'),
    SOURCE.replace('matrix[row * lda + i] *= 0.5','first++'),
    SOURCE.replace('matrix[row * lda + i] *= 0.5','matrix[row * lda + i] = matrix[row * lda + i++]'),
    SOURCE.replace('matrix[row * lda + i] *= 0.5','matrix[row * lda + i] = *vector'),
    SOURCE.replace('matrix[row * lda + i] *= 0.5','matrix[row * lda + i] *= ++gamma'),
    SOURCE.replace('matrix[row * lda + i] *= 0.5','matrix[row * lda + i] *= --gamma'),
    SOURCE.replace('matrix[row * lda + i] *= 0.5','matrix[row * lda + i] = ++matrix[row * lda + i]'),
    SOURCE.replace('int i = first; i < last','int i = first; i < lda',1),
    SOURCE.replace('    return;','    matrix[0] = 0.0; return;'),
])
def test_unsafe_context_rejected(source):
    with pytest.raises(PlanRejected): discover_leading_vectors_plans(source)


def test_multiple_cores_require_explicit_selection():
    plan,=discover_leading_vectors_plans(SOURCE)
    shape=analyze_leading_vectors(SOURCE)
    fragment=SOURCE.encode()[shape.loop_offset:shape.end_offset].decode()
    source=SOURCE.replace('    return;',fragment+'\n    return;')
    plans=discover_leading_vectors_plans(source)
    assert len(plans)==2
    with pytest.raises(PlanRejected): analyze_leading_vectors(source)
    class Queue:
        def leading_vectors(self,*args,**kwargs): raise AssertionError('selection required')
    result=run_leading_vectors(source,Queue(),allow_numeric_tolerance=True)
    assert result['status']=='ambiguous_loop' and len(result['offered_plans'])==2
    for p in plans:
        assert analyze_leading_vectors(source,loop_offset=p.loop_offset).context_loops==3
        assert len(build_row_candidates(source,p))==3


def test_pipeline_requires_both_isolated_and_whole_function_proofs():
    report=portfolio(SOURCE)
    class Queue:
        def leading_vectors(self,*args,**kwargs): return report
    assert run_leading_vectors(SOURCE,Queue(),allow_numeric_tolerance=True)['reason_code']=='portfolio_verification'
    report['kernel_verification']=report['verification']
    result=run_leading_vectors(SOURCE,Queue(),allow_numeric_tolerance=True)
    assert result['status']=='verified' and result['context']['timing_scope']=='whole_function'
