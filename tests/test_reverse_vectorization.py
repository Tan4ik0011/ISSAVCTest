"""Focused regression tests for symbolic reverse access and AVX2 lowering."""

from __future__ import annotations

from dataclasses import replace
import tempfile
from pathlib import Path

import pytest

from Backend.analyzer import setup_clang
from Backend.ast.data_flow import DataFlowAnalyzer
from Backend.ast.extractor import LoopIRExtractor
from Backend.llm_eval import _evidence_for_case, load_eval_corpus
from Backend.llm_plan import trusted_strategies
from Backend.polybench_candidate_generator import lower_ordered_region_source
from Backend.vector_generators import (
    constant_stride_plan,
    make_plan,
    reverse_reduction_plan,
)
from Backend.vector_plan_validation import (
    PlanIssueCode,
    validate_memory_vector_plan,
)
from Backend.vectorization_ir import (
    AccessPatternIR,
    AlignmentState,
    IndexExpressionIR,
    VectorAccessKind,
    access_patterns_from_loop,
)


def _extract_loop(index: str, *, lower: str = "0", upper: str = "k"):
    code = f"""double kernel(const double* r, const double* y, int k) {{
  double sum = 0.0;
  for (int i = {lower}; i < {upper}; ++i) sum += r[{index}] * y[i];
  return sum;
}}
"""
    with tempfile.NamedTemporaryFile(
        suffix=".cpp", mode="w", delete=False, encoding="utf-8"
    ) as stream:
        stream.write(code)
        path = Path(stream.name)
    setup_clang()
    try:
        unit = LoopIRExtractor(path).extract()
    finally:
        path.unlink(missing_ok=True)
    return unit.functions["kernel"], unit.functions["kernel"].loops[0], code


def _reverse_case():
    case = next(item for item in load_eval_corpus() if item.case_id == "reverse_reduction")
    source, evidence = _evidence_for_case(case)
    return source, evidence


def _strided_access(stride: int, *, proven: bool = True) -> AccessPatternIR:
    return AccessPatternIR(
        ref=f"stride:{stride}", variable="a", access="READ",
        index_expression=f"{stride} * i", dtype="float",
        kind=VectorAccessKind.CONSTANT_STRIDE, inner_stride=stride,
        block_stride=None, alignment=4,
        alignment_state=AlignmentState.ALIGNED, first_element_offset=0,
        first_block_offset=None, leading_dimension=None, affine=True,
        vectorized_dimension="i", element_offset_range=("0", f"{stride} * (n - 1)"),
        index_ir=IndexExpressionIR(
            raw=f"{stride} * i", induction_variable="i", coefficient=stride,
            symbolic_base=None, lower_bound="0", upper_bound=f"{stride} * (n - 1)",
            range_proven=proven, proof="test_affine_bound" if proven else "",
            affine=True,
        ),
        region_extent=f"{stride} * n",
    )


def test_extractor_proves_canonical_symbolic_reverse_range() -> None:
    _function, loop, _code = _extract_loop("k - i - 1")
    access = next(item for item in loop.memory_accesses if item.variable == "r")

    assert access.affine.coefficient == "-1"
    assert access.affine.offset.replace(" ", "") == "k-1"
    assert access.offset_range == ("0", "k - 1")
    assert access.index_range_proven is True
    assert access.index_range_proof == "affine_reverse_exclusive_bound"


def test_extractor_proves_commuted_symbolic_reverse_base() -> None:
    _function, loop, _code = _extract_loop("k - 1 - i")
    access = next(item for item in loop.memory_accesses if item.variable == "r")

    assert access.affine.coefficient == "-1"
    assert access.offset_range == ("0", "k - 1")
    assert access.index_range_proven is True


@pytest.mark.parametrize(
    ("index", "lower"),
    (("k - i", "0"), ("k - i - 1", "1")),
)
def test_extractor_does_not_overprove_noncanonical_reverse_ranges(
    index: str, lower: str,
) -> None:
    _function, loop, _code = _extract_loop(index, lower=lower)
    access = next(item for item in loop.memory_accesses if item.variable == "r")

    assert access.index_range_proven is False
    assert access.offset_range is None


def test_access_pattern_ir_preserves_symbolic_base_and_range_proof() -> None:
    _function, loop, _code = _extract_loop("k - i - 1")
    access = next(
        item for item in access_patterns_from_loop(loop) if item.variable == "r"
    )

    assert access.kind is VectorAccessKind.REVERSE
    assert access.inner_stride == -1
    assert access.index_ir is not None
    assert access.index_ir.symbolic_base.replace(" ", "") == "k-1"
    assert access.index_ir.coefficient == -1
    assert access.index_ir.lower_bound == "0"
    assert access.index_ir.upper_bound == "k - 1"
    assert access.index_ir.range_proven is True


def test_reverse_plan_accepts_only_proven_reverse_access() -> None:
    _function, loop, _code = _extract_loop("k - i - 1")
    accesses = access_patterns_from_loop(loop)
    base = make_plan(
        strategy_id="base", level=3, family="reduction", backend="avx2",
        accesses=accesses, reduction_operator="+", vector_width=4,
    )
    plan = reverse_reduction_plan(base)
    _source, evidence = _reverse_case()

    assert plan is not None
    assert plan.rejection_reasons == ()
    assert validate_memory_vector_plan(plan, evidence).accepted is True


def test_reverse_plan_rejects_missing_range_proof() -> None:
    _function, loop, _code = _extract_loop("k - i - 1")
    accesses = list(access_patterns_from_loop(loop))
    reverse_index = next(
        index for index, item in enumerate(accesses)
        if item.kind is VectorAccessKind.REVERSE
    )
    item = accesses[reverse_index]
    accesses[reverse_index] = replace(
        item, index_ir=replace(item.index_ir, range_proven=False, proof="")
    )
    base = make_plan(
        strategy_id="base", level=3, family="reduction", backend="avx2",
        accesses=tuple(accesses), reduction_operator="+", vector_width=4,
    )
    plan = reverse_reduction_plan(base)
    _source, evidence = _reverse_case()
    report = validate_memory_vector_plan(plan, evidence)

    assert plan.rejection_reasons == ("reverse_range_unproven",)
    assert report.accepted is False
    assert PlanIssueCode.RANGE_PROOF_REQUIRED in {
        issue.code for issue in report.issues
    }


def test_trusted_double_reverse_reduction_has_permutation_tail_and_dispatch() -> None:
    source, evidence = _reverse_case()
    strategy = trusted_strategies(source, evidence, 3)[
        "trusted.avx2.reverse_reduction"
    ]

    assert strategy.plan.family == "reverse_reduction"
    assert "_mm256_permute4x64_pd(v_reverse_raw, 0x1B)" in strategy.code
    assert "__builtin_cpu_supports(\"avx2\")" in strategy.code
    assert "for (; i < (k); ++i)" in strategy.code
    assert "r[(k) - i - 1] * y[i]" in strategy.code


def test_trusted_float_reverse_reduction_uses_eight_lane_permutation() -> None:
    source, evidence = _reverse_case()
    float_source = (
        source.replace("double reverse_dot", "float reverse_dot")
        .replace("const double*", "const float*")
        .replace("double sum", "float sum")
        .replace("0.0", "0.0f")
    )
    strategy = trusted_strategies(float_source, evidence, 3)[
        "trusted.avx2.reverse_reduction"
    ]

    assert strategy.plan.vector_width == 8
    assert "_mm256_permutevar8x32_ps" in strategy.code
    assert "i + 15 < (k)" in strategy.code


def test_gather_cost_model_prefers_stride_two_to_stride_four() -> None:
    base2 = make_plan(
        strategy_id="base2", level=3, family="elementwise", backend="avx2",
        accesses=(_strided_access(2),),
    )
    base4 = replace(base2, strategy_id="base4", accesses=(_strided_access(4),))
    plan2 = constant_stride_plan(base2)
    plan4 = constant_stride_plan(base4)

    assert plan2.estimated_cost < plan4.estimated_cost
    assert plan2.estimated_benefit > plan4.estimated_benefit > 0
    assert plan2.rejection_reasons == ()
    assert plan4.rejection_reasons == ()


def test_gather_cost_model_rejects_large_stride() -> None:
    base = make_plan(
        strategy_id="base", level=3, family="elementwise", backend="avx2",
        accesses=(_strided_access(120),),
    )
    plan = constant_stride_plan(base)
    _source, evidence = _reverse_case()
    report = validate_memory_vector_plan(plan, evidence)

    assert "unsupported_gather_stride" in plan.rejection_reasons
    assert "cost_rejected" in plan.rejection_reasons
    assert report.accepted is False
    assert PlanIssueCode.COST_REJECTED in {issue.code for issue in report.issues}


def test_polybench_reverse_lowering_uses_two_accumulators_and_scalar_tail(
) -> None:
    function, loop, code = _extract_loop("k - i - 1")
    dfg = DataFlowAnalyzer(function).analyze()
    candidate = lower_ordered_region_source(
        code,
        function, dfg, (loop.id,), alias_guard=False, backend="avx2",
    )

    assert "_issavct_vsum0" in candidate.source
    assert "_issavct_vsum1" in candidate.source
    assert "_mm256_permute4x64_pd(_issavct_reverse_raw, 0x1B)" in candidate.source
    assert "sum += r[k - i - 1] * y[i]" in candidate.source
    assert candidate.lowering_backend == "avx2"
