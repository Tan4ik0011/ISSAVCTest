"""C++ experimental SIMD lowering доверенных планов."""

from __future__ import annotations

from ..vectorization_ir import MemoryVectorPlan
from .base import LoweringContext, MemoryVectorLowerer


class PortableSIMDLowerer(MemoryVectorLowerer):
    backend = "portable_simd"

    def lower(self, plan: MemoryVectorPlan, context: LoweringContext) -> str | None:
        from ..llm_plan import (
            _render_portable,
            _render_portable_masked,
            _render_portable_reduction,
        )

        if plan.family == "masked" and context.masked is not None:
            return _render_portable_masked(
                context.header,
                context.signature,
                context.masked,
                alias_proof=context.alias_proof,
            )
        if plan.family == "elementwise" and context.elementwise is not None:
            return _render_portable(
                context.header,
                context.signature,
                context.elementwise,
                alias_proof=context.alias_proof,
            )
        if plan.family == "reduction":
            return _render_portable_reduction(
                context.header, context.signature, context.source_code
            )
        return None

