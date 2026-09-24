"""Prepared regression tests for the plan -> validation -> lowering boundary.

These tests intentionally exercise existing corpus cases so generated C++ can
later be snapshot-compared without introducing another fixture format.
"""

from __future__ import annotations

from dataclasses import replace

import Backend.llm_plan as llm_plan
from Backend.llm_eval import _evidence_for_case, load_eval_corpus
from Backend.llm_plan import trusted_strategies
from Backend.vector_generators import (
    CAPABILITIES,
    alignment_peeling_plan,
    constant_stride_plan,
    fusion_plan,
)
from Backend.vector_plan_validation import (
    PlanIssueCode,
    validate_memory_vector_plan,
)
from Backend.vector_portfolio import annotate_and_rank_portfolio
from Backend.vectorization_ir import (
    AccessPatternIR,
    AlignmentState,
    MemoryVectorPlan,
    VectorAccessKind,
)


def _case(case_id: str):
    return next(item for item in load_eval_corpus() if item.case_id == case_id)


def test_current_generators_lower_from_the_attached_plan() -> None:
    for case_id in (
        "simple_array", "aliasing", "branching", "reduction", "misalignment",
        "multi_pass_fusion",
    ):
        case = _case(case_id)
        source, evidence = _evidence_for_case(case)
        candidates = trusted_strategies(source, evidence, case.level)
        assert candidates
        assert all(item.plan is not None and item.code for item in candidates.values())


def test_trusted_strategy_lowers_each_plan_only_once(monkeypatch) -> None:
    case = _case("simple_array")
    source, evidence = _evidence_for_case(case)
    original = llm_plan._render_portable
    calls = 0

    def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(llm_plan, "_render_portable", counted)

    candidates = trusted_strategies(source, evidence, case.level)

    assert "trusted.portable.elementwise.alias_guarded" in candidates
    assert calls == 1


def test_static_validator_rejects_volatile_access() -> None:
    case = _case("simple_array")
    _source, evidence = _evidence_for_case(case)
    access = AccessPatternIR(
        ref="access:test", variable="a", access="READ", index_expression="i",
        dtype="float", kind=VectorAccessKind.CONTIGUOUS, inner_stride=1,
        block_stride=None, alignment=4,
        alignment_state=AlignmentState.ALIGNED, first_element_offset=0,
        first_block_offset=None, leading_dimension=None, volatile=True,
    )
    plan = MemoryVectorPlan(
        strategy_id="test", level=3, family="elementwise", backend="avx2",
        accesses=(access,), scalar_fallback=True, remainder="scalar_epilogue",
    )
    report = validate_memory_vector_plan(plan, evidence)
    assert not report.accepted
    assert PlanIssueCode.VOLATILE_ACCESS in {item.code for item in report.issues}


def test_portfolio_cost_prefers_plain_plan_to_guarded_equivalent() -> None:
    base = MemoryVectorPlan(
        strategy_id="plain", level=3, family="elementwise", backend="avx2",
        accesses=(), scalar_fallback=True, remainder="scalar_epilogue",
    )
    guarded = replace(
        base, strategy_id="guarded", alias_guard=True,
        required_checks=("range_proof", "runtime_no_overlap"),
    )
    ranked = annotate_and_rank_portfolio((guarded, base))
    assert [item.strategy_id for item in ranked] == ["plain", "guarded"]


def test_specialized_generator_factories_produce_plan_ir_only() -> None:
    strided_access = AccessPatternIR(
        ref="access:stride", variable="a", access="READ",
        index_expression="2*i", dtype="float",
        kind=VectorAccessKind.CONSTANT_STRIDE, inner_stride=2,
        block_stride=None, alignment=4,
        alignment_state=AlignmentState.ALIGNED, first_element_offset=0,
        first_block_offset=None, leading_dimension=None,
    )
    base = MemoryVectorPlan(
        strategy_id="base", level=3, family="elementwise", backend="avx2",
        accesses=(strided_access,), scalar_fallback=True,
        remainder="scalar_epilogue",
    )
    assert constant_stride_plan(base) is not None
    assert alignment_peeling_plan(base) is not None
    assert fusion_plan(base, base) is not None
    assert any(item.family == "interleaved" for item in CAPABILITIES)
