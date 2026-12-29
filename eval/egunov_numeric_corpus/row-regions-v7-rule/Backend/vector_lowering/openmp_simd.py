"""OpenMP SIMD lowering доверенных планов."""

from __future__ import annotations

from ..vectorization_ir import MemoryVectorPlan
from .base import LoweringContext, MemoryVectorLowerer


class OpenMPSIMDLowerer(MemoryVectorLowerer):
    backend = "openmp_simd"

    def lower(self, plan: MemoryVectorPlan, context: LoweringContext) -> str | None:
        from ..llm_plan import _render_compiler_assisted, _render_omp_reduction

        if plan.family == "reduction":
            return _render_omp_reduction(
                context.header, context.signature, context.source_code
            )
        loop = context.masked if plan.family == "masked" else context.elementwise
        if loop is None:
            return None
        return _render_compiler_assisted(
            context.header,
            loop,
            alias_proof=context.alias_proof,
            omp_simd=True,
        )

