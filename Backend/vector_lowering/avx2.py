"""AVX2 lowering доверенных element-wise и masked-планов."""

from __future__ import annotations

from ..vectorization_ir import MemoryVectorPlan
from .base import LoweringContext, MemoryVectorLowerer


class AVX2Lowerer(MemoryVectorLowerer):
    backend = "avx2"

    def lower(self, plan: MemoryVectorPlan, context: LoweringContext) -> str | None:
        # Локальный импорт не связывает инициализацию парсера с renderer-ом.
        from ..llm_plan import (
            _render_avx2,
            _render_avx2_aos_fields,
            _render_avx2_constant_stride,
            _render_avx2_alignment_guarded,
            _render_avx2_loop_fusion,
            _render_avx2_masked,
            _render_avx2_reduction,
            _render_avx2_reverse_reduction,
            _render_avx2_row_major,
        )

        if plan.family == "masked" and context.masked is not None:
            return _render_avx2_masked(
                context.header,
                context.signature,
                context.masked,
                alias_proof=context.alias_proof,
            )
        if plan.family == "elementwise" and context.elementwise is not None:
            return _render_avx2(
                context.header,
                context.signature,
                context.elementwise,
                alias_proof=context.alias_proof,
            )
        if plan.family == "alignment_peeling" and context.elementwise is not None:
            return _render_avx2_alignment_guarded(
                context.header,
                context.signature,
                context.elementwise,
                alias_proof=context.alias_proof,
            )
        if plan.family == "fusion" and context.fusion is not None:
            return _render_avx2_loop_fusion(
                context.header, context.signature, context.fusion
            )
        if plan.family == "interleaved" and context.aos is not None:
            return _render_avx2_aos_fields(
                context.header, context.aos
            )
        if plan.family == "constant_stride" and context.constant_stride is not None:
            return _render_avx2_constant_stride(
                context.header, context.signature, context.constant_stride
            )
        if plan.family == "reduction":
            return _render_avx2_reduction(
                context.header, context.signature, context.source_code
            )
        if plan.family == "reverse_reduction":
            return _render_avx2_reverse_reduction(
                context.header, context.signature, context.source_code
            )
        if plan.family == "row_major" and context.row_major is not None:
            return _render_avx2_row_major(
                context.header, context.signature, context.row_major
            )
        return None
