"""Branchless scalar lowering доверенных masked-планов."""

from __future__ import annotations

from ..vectorization_ir import MemoryVectorPlan
from .base import LoweringContext, MemoryVectorLowerer


class BranchlessLowerer(MemoryVectorLowerer):
    backend = "branchless"

    def lower(self, plan: MemoryVectorPlan, context: LoweringContext) -> str | None:
        from ..llm_plan import _render_compiler_assisted

        if plan.family != "masked" or context.masked is None:
            return None
        return _render_compiler_assisted(
            context.header,
            context.masked,
            alias_proof=context.alias_proof,
            omp_simd=False,
        )

