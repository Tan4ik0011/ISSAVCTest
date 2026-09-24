"""Typed memory-access and vectorisation planning IR.

The analyzer-facing :class:`AccessPatternIR` keeps memory geometry separate
from compiler diagnostics.  :class:`MemoryVectorPlan` is the trusted,
code-free contract between strategy selection and the existing deterministic
C++ renderers.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterable, TYPE_CHECKING

from .ast.ir import AccessPatternKind, LoopInfo, MemoryAccessInfo

if TYPE_CHECKING:
    from .evidence_pack import EvidencePack, MemoryAccessEvidence


class VectorAccessKind(str, Enum):
    CONTIGUOUS = "contiguous"
    CONSTANT_STRIDE = "constant_stride"
    VARIABLE_STRIDE = "variable_stride"
    ROW_MAJOR = "row_major"
    BLOCKED_CONTIGUOUS = "blocked_contiguous"
    INTERLEAVED = "interleaved"
    REVERSE = "reverse"
    GATHER = "gather"
    SCATTER = "scatter"
    REDUCTION = "reduction"
    INVARIANT = "invariant"
    UNKNOWN = "unknown"


class AlignmentState(str, Enum):
    ALIGNED = "aligned"
    STATICALLY_MISALIGNED = "statically_misaligned"
    OFFSET_UNKNOWN = "offset_unknown"
    UNKNOWN = "unknown"


class AlignmentGuarantee(str, Enum):
    """Where an alignment claim comes from; never infer a stronger promise."""

    TYPE_ONLY = "type_only"
    STATIC = "static"
    ASSUMED = "assumed"
    RUNTIME_CHECKED = "runtime_checked"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class IndexExpressionIR:
    """Structured affine index used by trusted vector lowerers."""

    raw: str
    induction_variable: str
    coefficient: int | None
    symbolic_base: str | None
    lower_bound: str | None
    upper_bound: str | None
    range_proven: bool
    proof: str = ""
    affine: bool = False


@dataclass(frozen=True, slots=True)
class AccessPatternIR:
    """Normalized geometry of one memory access, in elements unless noted."""

    ref: str
    variable: str
    access: str
    index_expression: str
    dtype: str
    kind: VectorAccessKind
    inner_stride: int | None
    block_stride: int | str | None
    alignment: int | None
    alignment_state: AlignmentState
    first_element_offset: int | None  # bytes
    first_block_offset: int | None  # bytes
    leading_dimension: str | None
    memory_region: str = ""
    volatile: bool = False
    alignment_guarantee: AlignmentGuarantee = AlignmentGuarantee.UNKNOWN
    required_alignment: int | None = None
    runtime_alignment_check: bool = False
    affine: bool | None = None
    vectorized_dimension: str | None = None
    element_offset_range: tuple[str, str] | None = None
    byte_offset_range: tuple[int, int] | None = None
    index_ir: IndexExpressionIR | None = None
    region_extent: str = ""
    region_dimensions: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MemoryVectorPlan:
    """Validated, code-free input to a trusted SIMD renderer."""

    strategy_id: str
    level: int
    family: str
    backend: str
    accesses: tuple[AccessPatternIR, ...]
    scalar_fallback: bool
    remainder: str
    alias_guard: bool = False
    masked: bool = False
    reduction_operator: str | None = None
    vector_width: int | None = None
    required_checks: tuple[str, ...] = ()
    load_policy: str = "unaligned"
    store_policy: str = "unaligned"
    estimated_cost: float | None = None
    estimated_benefit: float | None = None
    rejection_reasons: tuple[str, ...] = ()
    lower_bound: int = 0

    def validation_errors(self) -> tuple[str, ...]:
        errors: list[str] = []
        if self.level not in {3, 4}:
            errors.append("level must be 3 or 4")
        if self.family not in {
            "elementwise", "masked", "reduction", "constant_stride",
            "reverse_reduction", "row_major", "alignment_peeling", "fusion",
            "interleaved",
        }:
            errors.append("unsupported vector family")
        if self.alias_guard and not self.scalar_fallback:
            errors.append("alias guard requires scalar fallback")
        if self.masked and self.family != "masked":
            errors.append("masked plan must use masked family")
        if self.family in {"reduction", "reverse_reduction"} and not self.reduction_operator:
            errors.append("reduction plan requires an operator")
        if not self.remainder:
            errors.append("remainder policy is required")
        return tuple(errors)


_KIND_MAP = {
    "SEQUENTIAL": VectorAccessKind.CONTIGUOUS,
    "CONSTANT_STRIDE": VectorAccessKind.CONSTANT_STRIDE,
    "VARIABLE_STRIDE": VectorAccessKind.VARIABLE_STRIDE,
    "GATHER": VectorAccessKind.GATHER,
    "SCATTER": VectorAccessKind.SCATTER,
    "REDUCTION": VectorAccessKind.REDUCTION,
    "INVARIANT": VectorAccessKind.INVARIANT,
}


def _alignment_state(alignment: int | None, offset: int | None) -> AlignmentState:
    if alignment is None:
        return AlignmentState.UNKNOWN
    if offset is None:
        return AlignmentState.OFFSET_UNKNOWN
    return (
        AlignmentState.ALIGNED
        if offset % alignment == 0
        else AlignmentState.STATICALLY_MISALIGNED
    )


def _kind(pattern: str, leading_dimension: str | None) -> VectorAccessKind:
    kind = _KIND_MAP.get(pattern, VectorAccessKind.UNKNOWN)
    if leading_dimension and kind is VectorAccessKind.CONTIGUOUS:
        return VectorAccessKind.ROW_MAJOR
    return kind


def _semantic_kind(
    pattern: str,
    leading_dimension: str | None,
    stride: int | None,
    block_stride: int | str | None,
    variable: str = "",
) -> VectorAccessKind:
    if "." in variable or "->" in variable:
        return VectorAccessKind.INTERLEAVED
    kind = _kind(pattern, leading_dimension)
    if stride is not None and stride < 0:
        return VectorAccessKind.REVERSE
    if block_stride is not None and kind is VectorAccessKind.CONTIGUOUS:
        return VectorAccessKind.BLOCKED_CONTIGUOUS
    return kind


def access_pattern_from_memory(
    item: MemoryAccessInfo,
    *,
    ref: str,
    block_stride: int | str | None = None,
    first_block_offset: int | None = None,
) -> AccessPatternIR:
    pattern = getattr(item.pattern, "name", str(item.pattern))
    access = getattr(item.access_type, "name", str(item.access_type))
    effective_block_stride = item.leading_dim or block_stride
    coefficient: int | None = None
    symbolic_base: str | None = None
    if item.affine is not None:
        try:
            coefficient = int(item.affine.coefficient.strip())
        except (TypeError, ValueError):
            coefficient = None
        base = item.affine.offset.strip()
        symbolic_base = None if base in {"", "0"} else base
    range_lower = item.offset_range[0] if item.offset_range else None
    range_upper = item.offset_range[1] if item.offset_range else None
    index_ir = IndexExpressionIR(
        raw=item.index_expr,
        induction_variable=getattr(item.affine, "induction_var", ""),
        coefficient=coefficient,
        symbolic_base=symbolic_base,
        lower_bound=range_lower,
        upper_bound=range_upper,
        range_proven=bool(item.index_range_proven),
        proof=item.index_range_proof,
        affine=bool(item.affine and item.affine.is_affine),
    ) if item.affine is not None else None
    return AccessPatternIR(
        ref=ref,
        variable=item.variable,
        access=access,
        index_expression=item.index_expr,
        dtype=item.dtype,
        kind=_semantic_kind(
            pattern, item.leading_dim, item.stride, effective_block_stride,
            item.variable,
        ),
        inner_stride=item.stride,
        block_stride=effective_block_stride,
        alignment=item.alignment,
        alignment_state=_alignment_state(item.alignment, item.first_element_offset),
        first_element_offset=item.first_element_offset,
        first_block_offset=first_block_offset,
        leading_dimension=item.leading_dim,
        memory_region=item.memory_region,
        volatile=item.is_volatile,
        # MemoryAccessInfo.alignment defaults to the natural dtype alignment.
        # A zero relative offset does not prove that the pointer base is SIMD
        # aligned; stronger guarantees are applied from scoped analyzer facts.
        alignment_guarantee=(
            AlignmentGuarantee.TYPE_ONLY
            if item.alignment is not None else AlignmentGuarantee.UNKNOWN
        ),
        affine=(item.is_affine_index if item.affine is not None else None),
        vectorized_dimension=getattr(item.affine, "induction_var", None),
        element_offset_range=item.offset_range,
        byte_offset_range=item.byte_offset_range,
        index_ir=index_ir,
        region_extent=item.region_extent,
        region_dimensions=item.region_dimensions,
    )


def access_patterns_from_loop(loop: LoopInfo) -> tuple[AccessPatternIR, ...]:
    block_stride: int | str | None = None
    if loop.is_tiled:
        block_stride = loop.tile_size
    return tuple(
        access_pattern_from_memory(
            item,
            ref=f"access_ir:{index}:{item.variable}",
            block_stride=block_stride,
            first_block_offset=loop.first_block_offset,
        )
        for index, item in enumerate(loop.memory_accesses)
    )


def access_patterns_from_evidence(evidence: EvidencePack) -> tuple[AccessPatternIR, ...]:
    """Compatibility adapter for manually constructed/eval EvidencePacks."""
    block_stride = evidence.simd_profile.block_step if evidence.simd_profile else None
    block_offset = (
        evidence.simd_profile.first_block_offset if evidence.simd_profile else None
    )
    seen: set[str] = set()
    result: list[AccessPatternIR] = []
    items: Iterable[MemoryAccessEvidence] = (
        *evidence.memory_reads, *evidence.memory_writes
    )
    for item in items:
        if item.ref in seen:
            continue
        seen.add(item.ref)
        result.append(AccessPatternIR(
            ref=f"access_ir:{item.ref}",
            variable=item.variable,
            access=item.access,
            index_expression=item.index,
            dtype=item.dtype,
            kind=_semantic_kind(
                item.pattern, item.leading_dimension, item.stride,
                item.leading_dimension or block_stride, item.variable,
            ),
            inner_stride=item.stride,
            block_stride=item.leading_dimension or block_stride,
            alignment=item.alignment,
            alignment_state=_alignment_state(
                item.alignment, item.first_element_offset
            ),
            first_element_offset=item.first_element_offset,
            first_block_offset=block_offset,
            leading_dimension=item.leading_dimension,
            memory_region=item.memory_region,
            volatile=item.volatile,
            alignment_guarantee=(
                AlignmentGuarantee.TYPE_ONLY
                if item.alignment is not None else AlignmentGuarantee.UNKNOWN
            ),
            element_offset_range=item.offset_range,
            byte_offset_range=item.byte_offset_range,
        ))
    return tuple(result)
