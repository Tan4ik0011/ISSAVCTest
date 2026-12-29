"""Deterministic portfolio construction and static SIMD cost ranking."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

from .vectorization_ir import MemoryVectorPlan, VectorAccessKind


@dataclass(frozen=True, slots=True)
class VectorCostEstimate:
    score: float
    expected_benefit: float
    memory_operations: int
    guard_penalty: float
    tail_penalty: float
    mask_penalty: float
    stride_penalty: float
    notes: tuple[str, ...] = ()


def estimate_vector_plan_cost(plan: MemoryVectorPlan) -> VectorCostEstimate:
    """Rank plans without pretending to predict wall-clock speedup."""
    memory_operations = len(plan.accesses)
    guard_penalty = 1.25 if plan.alias_guard else 0.0
    tail_penalty = 0.35 if plan.remainder == "scalar_epilogue" else 0.0
    mask_penalty = 0.75 if plan.masked else 0.0
    stride_penalty = 0.0
    notes: list[str] = []
    for access in plan.accesses:
        if access.kind is VectorAccessKind.CONSTANT_STRIDE:
            stride = abs(int(access.inner_stride or 0))
            if stride == 2:
                penalty = 0.75
            elif stride == 4:
                penalty = 1.25
            elif stride > 4:
                penalty = 2.5 + math.log2(stride / 4.0)
            else:
                penalty = 3.0
            stride_penalty += penalty
            notes.append(f"constant_stride:{access.variable}:{stride}")
        elif access.kind is VectorAccessKind.REVERSE:
            stride_penalty += 0.5
            notes.append(f"reverse_contiguous:{access.variable}")
        elif access.kind in {
            VectorAccessKind.VARIABLE_STRIDE,
            VectorAccessKind.GATHER,
            VectorAccessKind.SCATTER,
            VectorAccessKind.INTERLEAVED,
        }:
            stride_penalty += 3.0
            notes.append(f"complex_access:{access.variable}")
    backend_bonus = {
        "avx2": 3.0,
        "portable_simd": 2.4,
        "openmp_simd": 1.8,
        "branchless": 0.8,
        "scalar": 0.0,
    }.get(plan.backend, 0.0)
    expected_benefit = max(
        0.0,
        backend_bonus - guard_penalty - mask_penalty - stride_penalty * 0.5,
    )
    score = (
        memory_operations
        + guard_penalty
        + tail_penalty
        + mask_penalty
        + stride_penalty
        - backend_bonus
    )
    return VectorCostEstimate(
        score=score,
        expected_benefit=expected_benefit,
        memory_operations=memory_operations,
        guard_penalty=guard_penalty,
        tail_penalty=tail_penalty,
        mask_penalty=mask_penalty,
        stride_penalty=stride_penalty,
        notes=tuple(notes),
    )


def annotate_and_rank_portfolio(
    plans: tuple[MemoryVectorPlan, ...],
) -> tuple[MemoryVectorPlan, ...]:
    annotated: list[MemoryVectorPlan] = []
    for plan in plans:
        estimate = estimate_vector_plan_cost(plan)
        annotated.append(replace(
            plan,
            estimated_cost=estimate.score,
            estimated_benefit=estimate.expected_benefit,
        ))
    return tuple(sorted(
        annotated,
        key=lambda item: (
            item.estimated_cost if item.estimated_cost is not None else float("inf"),
            item.strategy_id,
        ),
    ))
