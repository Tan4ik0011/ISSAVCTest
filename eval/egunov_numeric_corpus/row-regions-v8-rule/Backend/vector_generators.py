"""Trusted plan factories for the bounded SIMD transformation catalogue.

Factories produce IR only.  A plan becomes executable only after static
validation and dispatch through a registered lowerer.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from .vectorization_ir import AccessPatternIR, MemoryVectorPlan, VectorAccessKind


@dataclass(frozen=True, slots=True)
class GeneratorCapability:
    family: str
    implemented_backends: tuple[str, ...]
    pending_backends: tuple[str, ...] = ()
    requires_runtime_guard: bool = False


CAPABILITIES: tuple[GeneratorCapability, ...] = (
    GeneratorCapability("elementwise", ("avx2", "portable_simd", "openmp_simd")),
    GeneratorCapability(
        "elementwise_alias_guarded",
        ("avx2", "portable_simd", "openmp_simd"),
        requires_runtime_guard=True,
    ),
    GeneratorCapability("masked", ("avx2", "portable_simd", "openmp_simd", "branchless")),
    GeneratorCapability("reduction", ("avx2", "portable_simd", "openmp_simd")),
    GeneratorCapability("reverse_reduction", ("avx2",)),
    GeneratorCapability("row_major", ("avx2",), requires_runtime_guard=True),
    GeneratorCapability("constant_stride", ("avx2",), ("portable_simd",)),
    GeneratorCapability("alignment_peeling", ("avx2",)),
    GeneratorCapability("fusion", ("avx2",), ("portable_simd", "openmp_simd")),
    GeneratorCapability("interleaved", ("avx2",), ("portable_simd",)),
)


def make_plan(
    *,
    strategy_id: str,
    level: int,
    family: str,
    backend: str,
    accesses: tuple[AccessPatternIR, ...],
    alias_guard: bool = False,
    masked: bool = False,
    reduction_operator: str | None = None,
    vector_width: int | None = None,
    required_checks: tuple[str, ...] = (),
    lower_bound: int = 0,
) -> MemoryVectorPlan:
    checks = ["scalar_remainder", *required_checks]
    if alias_guard:
        checks.extend(("range_proof", "runtime_no_overlap"))
    if masked:
        checks.append("side_effect_free_branches")
    if reduction_operator:
        checks.append("associative_reduction")
    return MemoryVectorPlan(
        strategy_id=strategy_id,
        level=level,
        family=family,
        backend=backend,
        accesses=accesses,
        scalar_fallback=True,
        remainder="scalar_epilogue",
        alias_guard=alias_guard,
        masked=masked,
        reduction_operator=reduction_operator,
        vector_width=vector_width,
        required_checks=tuple(dict.fromkeys(checks)),
        lower_bound=lower_bound,
    )


def constant_stride_plan(
    base: MemoryVectorPlan,
    *,
    backend: str = "avx2",
) -> MemoryVectorPlan | None:
    strided = tuple(
        access for access in base.accesses
        if access.kind is VectorAccessKind.CONSTANT_STRIDE
        and access.inner_stride not in {None, 0, 1}
    )
    if not strided:
        return None
    candidate = replace(
        base,
        strategy_id=f"trusted.{backend}.constant_stride",
        family="constant_stride",
        backend=backend,
        required_checks=tuple(dict.fromkeys((
            *base.required_checks, "constant_stride_proof", "source_extent_proof",
        ))),
    )
    from .vector_portfolio import estimate_vector_plan_cost
    estimate = estimate_vector_plan_cost(candidate)
    unsupported = any(abs(int(access.inner_stride or 0)) not in {2, 4} for access in strided)
    unproven = any(
        access.index_ir is None or not access.index_ir.range_proven
        for access in strided
    )
    reasons = tuple(filter(None, (
        "unsupported_gather_stride" if unsupported else "",
        "source_extent_unproven" if unproven else "",
        "cost_rejected" if estimate.expected_benefit <= 0 else "",
    )))
    return replace(
        candidate,
        estimated_cost=estimate.score,
        estimated_benefit=estimate.expected_benefit,
        rejection_reasons=reasons,
    )


def reverse_reduction_plan(base: MemoryVectorPlan) -> MemoryVectorPlan | None:
    reverse = tuple(
        access for access in base.accesses
        if access.kind is VectorAccessKind.REVERSE and access.access == "READ"
    )
    if not reverse:
        return None
    unproven = any(
        access.index_ir is None
        or access.index_ir.coefficient != -1
        or not access.index_ir.range_proven
        for access in reverse
    )
    return replace(
        base,
        strategy_id="trusted.avx2.reverse_reduction",
        family="reverse_reduction",
        backend="avx2",
        reduction_operator=base.reduction_operator or "+",
        required_checks=tuple(dict.fromkeys((
            *base.required_checks,
            "reverse_range_proof",
            "lane_permutation",
            "floating_point_tolerance",
            "horizontal_reduction",
        ))),
        rejection_reasons=("reverse_range_unproven",) if unproven else (),
    )


def alignment_peeling_plan(
    base: MemoryVectorPlan,
    *,
    required_alignment: int = 32,
) -> MemoryVectorPlan | None:
    candidates = tuple(
        access for access in base.accesses
        if access.first_element_offset is not None
    )
    if not candidates:
        return None
    adjusted = tuple(
        replace(access, required_alignment=required_alignment)
        for access in base.accesses
    )
    return replace(
        base,
        strategy_id="trusted.avx2.alignment_peeling",
        family="alignment_peeling",
        backend="avx2",
        accesses=adjusted,
        load_policy="aligned",
        store_policy="aligned",
        required_checks=tuple(dict.fromkeys((
            *base.required_checks, "peel_count_bounds", "aligned_fast_path",
        ))),
    )


def fusion_plan(
    first: MemoryVectorPlan,
    second: MemoryVectorPlan,
) -> MemoryVectorPlan | None:
    if first.backend != second.backend or first.level != second.level:
        return None
    return replace(
        first,
        strategy_id=f"trusted.{first.backend}.fusion",
        family="fusion",
        accesses=first.accesses + second.accesses,
        required_checks=tuple(dict.fromkeys((
            *first.required_checks,
            *second.required_checks,
            "same_iteration_space",
            "fusion_dependence_proof",
        ))),
    )
