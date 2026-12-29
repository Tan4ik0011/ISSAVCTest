"""Compact, loop-scoped evidence passed to the optional LLM integration."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, replace
from enum import Enum
from typing import Any, Iterable, Mapping

from .ast.ir import AccessType, LoopInfo
from .vectorization_ir import (
    AccessPatternIR,
    AlignmentGuarantee,
    AlignmentState,
    access_patterns_from_loop,
)


_BARRIER_FACTS = {
    "has_branching",
    "has_early_exit",
    "has_volatile_access",
    "has_existing_pragma",
    "has_func_call",
    "has_indirect_index",
    "has_non_affine_index",
    "has_recurrence",
    "has_scalar_recurrence",
    "has_pointer_swap",
}


def _env_limit(name: str, default: int, minimum: int) -> int:
    try:
        return max(minimum, int(os.getenv(name, str(default))))
    except ValueError:
        return default


def _json_value(value: Any) -> Any:
    """Convert analyzer values to a deterministic, JSON-safe representation."""
    if isinstance(value, Enum):
        return value.value if isinstance(value.value, (str, int, float)) else value.name
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_value(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


@dataclass(frozen=True, slots=True)
class LoopBoundsEvidence:
    induction_variable: str
    lower: str | None
    lower_inclusive: bool | None
    upper: str | None
    upper_inclusive: bool | None
    step: int
    shape: str


@dataclass(frozen=True, slots=True)
class MemoryAccessEvidence:
    ref: str
    variable: str
    index: str
    access: str
    pattern: str
    stride: int | None
    dtype: str
    alignment: int | None
    first_element_offset: int | None
    leading_dimension: str | None
    volatile: bool
    memory_region: str = ""
    offset_range: tuple[str, str] | None = None
    byte_offset_range: tuple[int, int] | None = None


@dataclass(frozen=True, slots=True)
class DependenceEvidence:
    ref: str
    kind: str
    source_variable: str
    sink_variable: str
    distance: int
    loop_carried: bool
    reduction_operator: str
    reason: str


@dataclass(frozen=True, slots=True)
class PatternEvidence:
    ref: str
    name: str
    confidence: float
    parallel_safe: bool
    vectorizable: bool
    needs_reduction: bool


@dataclass(frozen=True, slots=True)
class RuleEvidence:
    ref: str
    rule_id: str
    action: str
    confidence: float
    summary: str


@dataclass(frozen=True, slots=True)
class FactEvidence:
    ref: str
    name: str
    attributes: dict[str, Any]
    confidence: float
    source: str


@dataclass(frozen=True, slots=True)
class SIMDProfileEvidence:
    """Single-thread SIMD properties that may be exposed to the model.

    The profile is deliberately descriptive: it contains analyzer results and
    the bounded strategy families supported by ISSAVCT, but no raw compiler
    command, environment variable, or source outside the selected loop.
    """

    ref: str
    execution_model: str
    allowed_strategy_families: tuple[str, ...]
    scalar_fallback_required: bool
    loop_step: int
    block_step: int | None
    inner_step: int | None
    first_block_offset: int | None
    remainder_handling_required: bool
    access_patterns: tuple[str, ...]
    access_strides: tuple[str, ...]
    first_element_offsets: tuple[str, ...]
    leading_dimensions: tuple[str, ...]
    alignments: tuple[str, ...]
    vectorization_obstacles: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EvidencePack:
    """Verified analyzer context for exactly one loop.

    Optional compiler, roofline and benchmark sections are populated only when
    those passes have produced data.  Missing data is represented by ``None``;
    it is never guessed for the model.
    """

    loop_id: str
    source_code: str
    source_start_line: int
    source_end_line: int
    levels: tuple[int, ...]
    bounds: LoopBoundsEvidence
    access_patterns: tuple[AccessPatternIR, ...] = ()
    patterns: tuple[PatternEvidence, ...] = ()
    rules: tuple[RuleEvidence, ...] = ()
    dependences: tuple[DependenceEvidence, ...] = ()
    memory_reads: tuple[MemoryAccessEvidence, ...] = ()
    memory_writes: tuple[MemoryAccessEvidence, ...] = ()
    alignment: tuple[MemoryAccessEvidence, ...] = ()
    facts: tuple[FactEvidence, ...] = ()
    barrier_facts: tuple[FactEvidence, ...] = ()
    simd_profile: SIMDProfileEvidence | None = None
    compiler_data: dict[str, Any] | None = None
    roofline_data: dict[str, Any] | None = None
    benchmark_data: dict[str, Any] | None = None
    truncated_sections: tuple[str, ...] = ()

    def validation_error(self) -> str | None:
        if not self.loop_id.strip():
            return "EvidencePack does not contain loop_id"
        if not self.source_code.strip():
            return f"EvidencePack for {self.loop_id} does not contain loop source"
        if not self.levels or any(level not in {3, 4} for level in self.levels):
            return f"EvidencePack for {self.loop_id} does not contain valid LLM levels"
        if self.source_start_line < 1 or self.source_end_line < self.source_start_line:
            return f"EvidencePack for {self.loop_id} contains invalid source lines"
        return None

    def to_prompt_json(self) -> str:
        """Serialize only bounded evidence intended for the model."""
        return json.dumps(
            _json_value(asdict(self)),
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )

    def reference_ids(self) -> frozenset[str]:
        """Return every evidence reference the model is allowed to cite."""
        referenced = (
            self.access_patterns
            + self.patterns
            + self.rules
            + self.dependences
            + self.memory_reads
            + self.memory_writes
            + self.alignment
            + self.facts
            + self.barrier_facts
        )
        refs = {item.ref for item in referenced}
        if self.simd_profile is not None:
            refs.add(self.simd_profile.ref)
        if isinstance(self.compiler_data, Mapping):
            compilers = self.compiler_data.get("compilers", ())
            if isinstance(compilers, (list, tuple)):
                for item in compilers:
                    if isinstance(item, Mapping) and isinstance(item.get("ref"), str):
                        refs.add(str(item["ref"]))
        return frozenset(refs)


class EvidencePackBuilder:
    """Build a bounded EvidencePack from existing analyzer objects."""

    def __init__(
        self,
        *,
        max_source_chars: int | None = None,
        max_facts: int | None = None,
    ) -> None:
        source_limit = (
            _env_limit("LLM_EVIDENCE_MAX_SOURCE_CHARS", 6000, 256)
            if max_source_chars is None else int(max_source_chars)
        )
        fact_limit = (
            _env_limit("LLM_EVIDENCE_MAX_FACTS", 64, 1)
            if max_facts is None else int(max_facts)
        )
        self.max_source_chars = max(64, source_limit)
        self.max_facts = max(1, fact_limit)

    def build(
        self,
        loop: LoopInfo,
        *,
        levels: set[int],
        patterns: Iterable[Any] = (),
        rules: Iterable[Any] = (),
        dependences: Iterable[Any] = (),
        facts: Iterable[Any] = (),
        compiler_data: Mapping[str, Any] | None = None,
        roofline_data: Mapping[str, Any] | None = None,
        benchmark_data: Mapping[str, Any] | None = None,
    ) -> EvidencePack:
        truncated: list[str] = []
        raw_source = loop.source_text or ""
        source = self._truncate_source(raw_source)
        if source != raw_source:
            truncated.append("source_code")

        scoped_patterns = [item for item in patterns if getattr(item, "loop_id", "") == loop.id]
        pattern_items = tuple(
            PatternEvidence(
                ref=f"pattern:{index}:{item.pattern_name}",
                name=item.pattern_name,
                confidence=float(getattr(item, "confidence", 0.0)),
                parallel_safe=bool(getattr(item, "is_parallel_safe", False)),
                vectorizable=bool(getattr(item, "is_vectorizable", False)),
                needs_reduction=bool(getattr(item, "needs_reduction", False)),
            )
            for index, item in enumerate(scoped_patterns[: self.max_facts])
        )
        if len(scoped_patterns) > len(pattern_items):
            truncated.append("patterns")

        scoped_rules = [item for item in rules if getattr(item, "loop_id", "") == loop.id]
        rule_items = tuple(
            RuleEvidence(
                ref=f"rule:{index}:{item.rule_id}",
                rule_id=item.rule_id,
                action=item.action_type,
                confidence=float(getattr(item, "confidence", 0.0)),
                summary=str(getattr(item, "summary", ""))[:500],
            )
            for index, item in enumerate(scoped_rules[: self.max_facts])
        )
        if len(scoped_rules) > len(rule_items):
            truncated.append("rules")

        scoped_deps = [
            item for item in dependences
            if getattr(item, "source_loop_id", "") == loop.id
            or getattr(item, "sink_loop_id", "") == loop.id
        ]
        dep_items = tuple(
            DependenceEvidence(
                ref=f"dependence:{index}:{getattr(getattr(item, 'kind', None), 'name', 'UNKNOWN')}",
                kind=getattr(getattr(item, "kind", None), "name", "UNKNOWN"),
                source_variable=str(getattr(item, "source_var", "")),
                sink_variable=str(getattr(item, "sink_var", "")),
                distance=int(getattr(item, "distance", 0)),
                loop_carried=bool(getattr(item, "is_loop_carried", False)),
                reduction_operator=str(getattr(item, "reduction_op", "")),
                reason=str(getattr(item, "reason", ""))[:500],
            )
            for index, item in enumerate(scoped_deps[: self.max_facts])
        )
        if len(scoped_deps) > len(dep_items):
            truncated.append("dependences")

        accesses = [self._memory_access(item, index) for index, item in enumerate(loop.memory_accesses)]
        if len(accesses) > self.max_facts:
            accesses = accesses[: self.max_facts]
            truncated.append("memory_accesses")
        reads = tuple(
            item for item in accesses if item.access in {AccessType.READ.name, AccessType.READ_WRITE.name}
        )
        writes = tuple(
            item for item in accesses if item.access in {AccessType.WRITE.name, AccessType.READ_WRITE.name}
        )
        alignment = tuple(
            item for item in accesses
            if item.alignment is not None or item.first_element_offset is not None
        )

        scoped_facts = []
        for item in facts:
            attributes = getattr(item, "attributes", {})
            if attributes.get("loop_id") != loop.id:
                continue
            scoped_facts.append(item)
        fact_items = tuple(
            FactEvidence(
                ref=f"fact:{index}:{item.fact_type}",
                name=item.fact_type,
                attributes=_json_value(item.attributes),
                confidence=float(getattr(item, "confidence", 0.0)),
                source=str(getattr(item, "source", "unknown")),
            )
            for index, item in enumerate(scoped_facts[: self.max_facts])
        )
        if len(scoped_facts) > len(fact_items):
            truncated.append("facts")

        line_count = max(1, len(raw_source.splitlines()))
        simd_profile = self._simd_profile(
            loop, accesses, fact_items, dep_items, compiler_data
        )
        access_patterns = access_patterns_from_loop(loop)[: self.max_facts]
        aligned_fact = next(
            (item for item in fact_items if item.name == "has_aligned_access"),
            None,
        )
        if aligned_fact is not None:
            raw_alignments = aligned_fact.attributes.get("alignments", {})
            alignments = (
                raw_alignments if isinstance(raw_alignments, Mapping) else {}
            )
            access_patterns = tuple(
                replace(
                    item,
                    alignment=int(alignments[item.variable]),
                    alignment_state=AlignmentState.ALIGNED,
                    alignment_guarantee=AlignmentGuarantee.ASSUMED,
                )
                if item.variable in alignments
                and isinstance(alignments[item.variable], (int, float))
                else item
                for item in access_patterns
            )
        return EvidencePack(
            loop_id=loop.id,
            source_code=source,
            source_start_line=max(1, loop.line),
            source_end_line=max(1, loop.line) + line_count - 1,
            levels=tuple(sorted(levels & {3, 4})),
            bounds=LoopBoundsEvidence(
                induction_variable=loop.induction_var,
                lower=loop.lower.expr if loop.lower else None,
                lower_inclusive=loop.lower.is_inclusive if loop.lower else None,
                upper=loop.upper.expr if loop.upper else None,
                upper_inclusive=loop.upper.is_inclusive if loop.upper else None,
                step=loop.step,
                shape=loop.shape.name,
            ),
            access_patterns=access_patterns,
            patterns=pattern_items,
            rules=rule_items,
            dependences=dep_items,
            memory_reads=reads,
            memory_writes=writes,
            alignment=alignment,
            facts=fact_items,
            barrier_facts=tuple(item for item in fact_items if item.name in _BARRIER_FACTS),
            simd_profile=simd_profile,
            compiler_data=_json_value(compiler_data) if compiler_data is not None else None,
            roofline_data=_json_value(roofline_data) if roofline_data is not None else None,
            benchmark_data=_json_value(benchmark_data) if benchmark_data is not None else None,
            truncated_sections=tuple(dict.fromkeys(truncated)),
        )

    def _truncate_source(self, source: str) -> str:
        if len(source) <= self.max_source_chars:
            return source
        marker = f"\n/* [EVIDENCE_TRUNCATED: source_code, original_chars={len(source)}] */"
        prefix_size = max(0, self.max_source_chars - len(marker))
        return source[:prefix_size] + marker

    @staticmethod
    def _memory_access(item: Any, index: int) -> MemoryAccessEvidence:
        access_name = getattr(getattr(item, "access_type", None), "name", "UNKNOWN")
        pattern_name = getattr(getattr(item, "pattern", None), "name", "UNKNOWN")
        return MemoryAccessEvidence(
            ref=f"memory:{index}:{item.variable}",
            variable=str(item.variable),
            index=str(item.index_expr),
            access=access_name,
            pattern=pattern_name,
            stride=getattr(item, "stride", None),
            dtype=str(getattr(item, "dtype", "")),
            alignment=getattr(item, "alignment", None),
            first_element_offset=getattr(item, "first_element_offset", None),
            leading_dimension=getattr(item, "leading_dim", None),
            volatile=bool(getattr(item, "is_volatile", False)),
            memory_region=str(getattr(item, "memory_region", "")),
            offset_range=getattr(item, "offset_range", None),
            byte_offset_range=getattr(item, "byte_offset_range", None),
        )

    @staticmethod
    def _simd_profile(
        loop: LoopInfo,
        accesses: list[MemoryAccessEvidence],
        facts: tuple[FactEvidence, ...],
        dependences: tuple[DependenceEvidence, ...],
        compiler_data: Mapping[str, Any] | None,
    ) -> SIMDProfileEvidence:
        """Build the explicit SIMD-only contract used by the LLM contour."""
        fact_names = {item.name for item in facts}
        obstacles: set[str] = set()
        if "has_branching" in fact_names or getattr(loop, "has_branching", False):
            obstacles.add("branching")
        if fact_names & {"has_recurrence", "has_scalar_recurrence"} or any(
            item.loop_carried and not item.reduction_operator for item in dependences
        ):
            obstacles.add("dependence")
        if "has_indirect_index" in fact_names or any(
            item.pattern in {"GATHER", "SCATTER"} for item in accesses
        ):
            obstacles.add("complex_access")
        if "has_non_affine_index" in fact_names:
            obstacles.add("complex_access")
        if "has_stride_access" in fact_names or any(
            item.stride not in {None, 1} for item in accesses
        ):
            obstacles.add("unknown_stride")
        if fact_names & {
            "has_misaligned_access", "has_leading_dim_misalignment",
            "has_unknown_leading_dim",
        }:
            obstacles.add("alignment")
        if any("alias" in item.reason.lower() for item in dependences):
            obstacles.add("aliasing")
        if compiler_data is not None:
            reported = compiler_data.get("normalized_obstacles", ())
            if isinstance(reported, (list, tuple, set)):
                obstacles.update(
                    str(item) for item in reported
                    if str(item) in {
                        "aliasing", "branching", "dependence", "unknown_stride",
                        "alignment", "complex_access",
                    }
                )

        def unique(values: Iterable[str]) -> tuple[str, ...]:
            return tuple(dict.fromkeys(value for value in values if value))

        return SIMDProfileEvidence(
            ref="simd_profile:0",
            execution_model="single_thread_simd",
            allowed_strategy_families=(
                "avx2", "openmp_simd", "portable_simd", "scalar_fallback"
            ),
            scalar_fallback_required=True,
            loop_step=int(loop.step),
            block_step=(
                int(loop.tile_size or loop.step) if loop.is_tiled else None
            ),
            inner_step=loop.inner_step,
            first_block_offset=loop.first_block_offset,
            # A tail is kept mandatory even when the present bound looks
            # divisible: callers may invoke the same kernel with another n.
            remainder_handling_required=True,
            access_patterns=unique(item.pattern for item in accesses),
            access_strides=unique(
                f"{item.variable}:{item.stride if item.stride is not None else 'unknown'}"
                for item in accesses
            ),
            first_element_offsets=unique(
                f"{item.variable}:{item.first_element_offset if item.first_element_offset is not None else 'unknown'}"
                for item in accesses
            ),
            leading_dimensions=unique(
                f"{item.variable}:{item.leading_dimension}"
                for item in accesses if item.leading_dimension
            ),
            alignments=unique(
                f"{item.variable}:{item.alignment if item.alignment is not None else 'unknown'}"
                for item in accesses
            ),
            vectorization_obstacles=tuple(sorted(obstacles)),
        )
