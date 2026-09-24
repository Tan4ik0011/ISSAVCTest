"""Local contract tests for the trusted AVX2 row-major generator."""

from __future__ import annotations

from dataclasses import replace

from Backend.benchmarker import validate_benchmark_source
from Backend.evidence_pack import EvidencePack, LoopBoundsEvidence
from Backend.llm_engine import LLMEngine
from Backend.llm_plan import trusted_strategies
from Backend.vector_plan_validation import (
    PlanIssueCode,
    validate_memory_vector_plan,
)
from Backend.vectorization_ir import VectorAccessKind


BASE_LOOP = """for (int i = 0; i < n; ++i) {
    out[row * lda + i] = in[row * lda + i] * scale + 1.0f;
}"""

BASE_SOURCE = f"""void row_scale(float* out, const float* in,
                      int rows, int lda, int row, int n, float scale) {{
{BASE_LOOP}
}}
"""


def _evidence(loop: str = BASE_LOOP) -> EvidencePack:
    return EvidencePack(
        loop_id="eval/row_major.cpp:3:1",
        source_code=loop,
        source_start_line=3,
        source_end_line=5,
        levels=(3,),
        bounds=LoopBoundsEvidence(
            induction_variable="i", lower="0", lower_inclusive=True,
            upper="n", upper_inclusive=False, step=1, shape="ONE_D",
        ),
    )


def _strategy(source: str = BASE_SOURCE, loop: str = BASE_LOOP):
    return trusted_strategies(source, _evidence(loop), 3).get(
        "trusted.avx2.row_major"
    )


def test_row_major_strategy_is_exposed_with_a_valid_plan() -> None:
    strategy = _strategy()

    assert strategy is not None
    assert strategy.plan.family == "row_major"
    assert strategy.plan.backend == "avx2"
    assert strategy.plan.vector_width == 8
    assert strategy.plan.alias_guard is True
    assert validate_memory_vector_plan(strategy.plan, _evidence()).accepted


def test_row_major_plan_carries_full_symbolic_ranges() -> None:
    plan = _strategy().plan
    by_variable = {access.variable: access for access in plan.accesses}

    assert set(by_variable) == {"out", "in"}
    for access in by_variable.values():
        assert access.kind is VectorAccessKind.ROW_MAJOR
        assert access.inner_stride == 1
        assert access.block_stride == "lda"
        assert access.leading_dimension == "lda"
        assert access.region_extent == "rows * lda"
        assert access.region_dimensions == ("rows", "lda")
        assert access.index_ir.symbolic_base == "row * lda"
        assert access.index_ir.lower_bound == "row * lda"
        assert access.index_ir.upper_bound == "row * lda + n - 1"
        assert access.index_ir.range_proven is True
        assert access.index_ir.proof == "runtime_row_major_bounds_guard"


def test_row_major_code_checks_geometry_alignment_aliasing_and_tail() -> None:
    code = _strategy().code

    assert "ISSAVCT_ROW_MAJOR_V1" in code
    assert "row < rows" in code
    assert "n <= lda" in code
    assert "row) *" in code and "lda)" in code
    assert "ISSAVCT_ALIAS_FAST_PATH" in code
    assert "ISSAVCT_ALIAS_FALLBACK_PATH" in code
    assert "ISSAVCT_ROW_ALIGNMENT_FAST_PATH" in code
    assert "ISSAVCT_ROW_ALIGNMENT_UNALIGNED_PATH" in code
    assert "ISSAVCT_ROW_SCALAR_TAIL" in code
    assert "_mm256_load_ps" in code
    assert "_mm256_loadu_ps" in code
    assert "_mm256_store_ps" in code
    assert "_mm256_storeu_ps" in code


def test_row_major_candidate_passes_static_benchmark_policy() -> None:
    strategy = _strategy()

    validate_benchmark_source(strategy.code)
    assert not any(
        finding.severity == "ERROR"
        for finding in LLMEngine._check_simd_correctness(strategy.code)
    )


def test_double_row_major_uses_four_lanes() -> None:
    source = (
        BASE_SOURCE.replace("float* out", "double* out")
        .replace("const float* in", "const double* in")
        .replace("float scale", "double scale")
        .replace("1.0f", "1.0")
    )
    loop = BASE_LOOP.replace("1.0f", "1.0")
    strategy = _strategy(source, loop)

    assert strategy.plan.vector_width == 4
    assert "_mm256_load_pd" in strategy.code
    assert "i + 4 <= (n)" in strategy.code


def test_row_major_requires_a_matrix_extent_parameter() -> None:
    source = BASE_SOURCE.replace("int rows, ", "")

    assert _strategy(source) is None


def test_row_major_rejects_nonzero_loop_lower_bound() -> None:
    loop = BASE_LOOP.replace("int i = 0", "int i = 1")
    source = BASE_SOURCE.replace(BASE_LOOP, loop)

    assert _strategy(source, loop) is None


def test_row_major_rejects_different_rhs_geometry() -> None:
    loop = BASE_LOOP.replace(
        "in[row * lda + i]", "in[row * lda + i + 1]"
    )
    source = BASE_SOURCE.replace(BASE_LOOP, loop)

    assert _strategy(source, loop) is None


def test_row_major_rejects_unknown_leading_dimension_name() -> None:
    loop = BASE_LOOP.replace("lda", "mystery")
    source = BASE_SOURCE.replace("lda", "mystery").replace(BASE_LOOP, loop)

    assert _strategy(source, loop) is None


def test_row_major_validator_rejects_a_removed_range_proof() -> None:
    strategy = _strategy()
    first = strategy.plan.accesses[0]
    broken_first = replace(
        first,
        index_ir=replace(first.index_ir, range_proven=False, proof=""),
    )
    broken = replace(
        strategy.plan,
        accesses=(broken_first, *strategy.plan.accesses[1:]),
    )
    report = validate_memory_vector_plan(broken, _evidence())

    assert report.accepted is False
    assert PlanIssueCode.RANGE_PROOF_REQUIRED in {
        issue.code for issue in report.issues
    }
