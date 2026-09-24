"""Зарезервированный scalar backend для пользовательских планов."""

from __future__ import annotations

from ..vectorization_ir import MemoryVectorPlan
from .base import LoweringContext, MemoryVectorLowerer


class ScalarLowerer(MemoryVectorLowerer):
    backend = "scalar"

    def lower(self, plan: MemoryVectorPlan, context: LoweringContext) -> str | None:
        return None

