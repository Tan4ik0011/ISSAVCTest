"""Общие контракты детерминированного lowering проверенных планов."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..alias_guard import AliasRangeProof
from ..vectorization_ir import MemoryVectorPlan

if TYPE_CHECKING:
    from ..llm_plan import (
        _AoSUpdateExpression,
        _ConstantStrideExpression,
        _LoopExpression,
        _LoopFusionExpression,
        _MaskedBranchExpression,
        _RowMajorExpression,
    )


@dataclass(frozen=True, slots=True)
class LoweringContext:
    """Разобранный контекст исходника для доверенных lowerer-ов."""

    header: str
    signature: dict
    source_code: str
    elementwise: _LoopExpression | None
    masked: _MaskedBranchExpression | None
    fusion: _LoopFusionExpression | None
    aos: _AoSUpdateExpression | None
    constant_stride: _ConstantStrideExpression | None
    row_major: _RowMajorExpression | None
    alias_proof: AliasRangeProof | None


class MemoryVectorLowerer:
    """Интерфейс backend-а, преобразующего проверенный план в C++."""

    backend = ""

    def lower(self, plan: MemoryVectorPlan, context: LoweringContext) -> str | None:
        raise NotImplementedError
