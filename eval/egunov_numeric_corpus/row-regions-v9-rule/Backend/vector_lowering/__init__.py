"""Реестр детерминированных lowerer-ов планов векторизации."""

from __future__ import annotations

from ..vectorization_ir import MemoryVectorPlan
from .avx2 import AVX2Lowerer
from .base import LoweringContext, MemoryVectorLowerer
from .branchless import BranchlessLowerer
from .openmp_simd import OpenMPSIMDLowerer
from .portable_simd import PortableSIMDLowerer
from .scalar import ScalarLowerer


_LOWERERS: dict[str, MemoryVectorLowerer] = {
    item.backend: item
    for item in (
        AVX2Lowerer(),
        PortableSIMDLowerer(),
        OpenMPSIMDLowerer(),
        BranchlessLowerer(),
        ScalarLowerer(),
    )
}


def lower_memory_vector_plan(
    plan: MemoryVectorPlan,
    context: LoweringContext,
) -> str | None:
    """Преобразовать проверенный план через зарегистрированный backend."""
    lowerer = _LOWERERS.get(plan.backend)
    return lowerer.lower(plan, context) if lowerer is not None else None


__all__ = [
    "AVX2Lowerer",
    "BranchlessLowerer",
    "LoweringContext",
    "MemoryVectorLowerer",
    "OpenMPSIMDLowerer",
    "PortableSIMDLowerer",
    "ScalarLowerer",
    "lower_memory_vector_plan",
]

