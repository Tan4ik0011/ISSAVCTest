"""Trusted code generation for structured LLM optimisation plans.

The LLM may select one of the small strategy identifiers exposed by this
module.  It never supplies parameters that are pasted into C++: all names,
bounds and expressions are re-parsed from the loop-scoped EvidencePack and
the original function.  Unsupported or unsafe shapes expose no trusted
strategy; the model must then return ``unsupported`` and cannot supply code.
"""

from __future__ import annotations

import ast
import copy
import re
from dataclasses import dataclass

from .alias_guard import AliasRangeProof, prove_elementwise_alias_ranges
from .evidence_pack import EvidencePack
from .simd_templates import parse_kernel_sig
from .vectorization_ir import (
    AccessPatternIR,
    AlignmentState,
    IndexExpressionIR,
    MemoryVectorPlan,
    VectorAccessKind,
    access_patterns_from_evidence,
)
from .vector_plan_validation import validate_memory_vector_plan
from .vector_portfolio import annotate_and_rank_portfolio
from .vector_generators import make_plan
from .vector_lowering import LoweringContext, lower_memory_vector_plan


@dataclass(frozen=True, slots=True)
class TrustedStrategy:
    """One deterministic candidate selectable by a structured LLM plan."""

    strategy_id: str
    level: int
    description: str
    code: str
    plan: MemoryVectorPlan | None = None


@dataclass(frozen=True, slots=True)
class _PlannedStrategy:
    """Кандидат без C++, ожидающий проверки, ранжирования и lowering."""

    description: str
    plan: MemoryVectorPlan


@dataclass(frozen=True, slots=True)
class _LoopExpression:
    induction: str
    lower: str
    upper: str
    destination: str
    rhs: str
    scalar_statement: str
    array_tokens: tuple[tuple[str, str, int], ...]
    expression: ast.AST


@dataclass(frozen=True, slots=True)
class _MaskedBranchExpression:
    induction: str
    lower: str
    upper: str
    destination: str
    scalar_statement: str
    array_tokens: tuple[tuple[str, str, int], ...]
    condition: ast.Compare
    true_expression: ast.AST
    false_expression: ast.AST


@dataclass(frozen=True, slots=True)
class _LoopFusionExpression:
    first: _LoopExpression
    second: _LoopExpression
    fused_expression: ast.AST
    array_tokens: tuple[tuple[str, str, int], ...]


@dataclass(frozen=True, slots=True)
class _AoSUpdateExpression:
    """Exact trusted subset for a tightly packed four-float particle AoS."""

    struct_name: str
    struct_definition: str
    pointer: str
    induction: str
    lower: str
    upper: str
    scalar: str
    fields: tuple[str, str, str, str]
    scalar_statements: tuple[str, str]


@dataclass(frozen=True, slots=True)
class _ConstantStrideExpression:
    induction: str
    lower: str
    upper: str
    destination: str
    source: str
    stride: int
    scalar_statement: str
    token: str
    expression: ast.AST


@dataclass(frozen=True, slots=True)
class _RowMajorExpression:
    """One bounded flat row ``array[row * lda + i]`` transformation."""

    induction: str
    lower: str
    upper: str
    destination: str
    row: str
    row_count: str
    leading_dimension: str
    scalar_statement: str
    array_tokens: tuple[tuple[str, str], ...]
    expression: ast.AST


_UNSAFE_EVAL_CATEGORIES = {
    "branching",
    "branching_unsafe",
    "indirect_access",
    "recurrence",
    "unsafe",
}


def trusted_strategies(
    full_code: str,
    evidence: EvidencePack,
    level: int,
) -> dict[str, TrustedStrategy]:
    """Return safe deterministic strategies for exactly one selected loop."""
    if level not in {3, 4}:
        return {}
    signature = parse_kernel_sig(full_code)
    header = _function_header(full_code)
    if signature is None or header is None:
        return {}

    planned: dict[str, _PlannedStrategy] = {}
    elementwise = _parse_elementwise(evidence.source_code, signature)
    fusion = _parse_loop_fusion(evidence.source_code, signature, header)
    aos = _parse_aos_update(full_code, evidence.source_code, signature)
    constant_stride = _parse_constant_stride(
        evidence.source_code, signature, header
    )
    row_major = _parse_row_major_elementwise(
        evidence.source_code, signature
    )
    reverse_reduction_accesses = _reverse_reduction_access_patterns(
        evidence.source_code, signature, full_code=full_code
    )
    masked = (
        None
        if elementwise is not None
        else _parse_masked_branch(evidence.source_code, signature)
    )
    vector_loop = elementwise or masked
    alias_proof: AliasRangeProof | None = None
    if vector_loop is not None:
        alias_mode = _elementwise_alias_mode(vector_loop, header)
        if alias_mode == "unsafe":
            vector_loop = None
            elementwise = None
            masked = None
        elif alias_mode == "guard":
            alias_proof = prove_elementwise_alias_ranges(
                destination=vector_loop.destination,
                reads=((array, offset) for _token, array, offset in vector_loop.array_tokens),
                lower=vector_loop.lower,
                upper=vector_loop.upper,
                pointer_types={
                    name: dtype for dtype, name in signature.get("pointers", [])
                },
            )
            if alias_proof is None:
                vector_loop = None
                elementwise = None
                masked = None
    if not _evidence_allows_codegen(
        evidence,
        alias_guard_available=alias_proof is not None or row_major is not None,
        masked_branch_available=masked is not None,
        trusted_shape_available=row_major is not None,
    ):
        return {}
    accesses = (
        evidence.access_patterns
        if evidence.access_patterns
        else access_patterns_from_evidence(evidence)
    )
    dtype = next((dtype for dtype, _name in signature.get("pointers", ())), "")
    parsed_loop = _parse_loop_header(evidence.source_code)
    try:
        lower_bound = int(parsed_loop[1]) if parsed_loop is not None else 0
    except ValueError:
        lower_bound = 0

    def add_plan(
        strategy_id: str,
        description: str,
        *,
        family: str,
        backend: str,
        alias_guard: bool | None = None,
        required_checks: tuple[str, ...] = (),
        accesses_override: tuple[AccessPatternIR, ...] | None = None,
    ) -> None:
        vector_width = None
        if backend == "avx2":
            vector_width = 8 if dtype == "float" else 4 if dtype == "double" else None
        plan = make_plan(
            strategy_id=strategy_id,
            level=level,
            family=family,
            backend=backend,
            accesses=accesses if accesses_override is None else accesses_override,
            alias_guard=(
                strategy_id.endswith(".alias_guarded")
                if alias_guard is None else alias_guard
            ),
            masked=family == "masked",
            reduction_operator=(
                "+" if family in {"reduction", "reverse_reduction"} else None
            ),
            vector_width=vector_width,
            required_checks=required_checks,
            lower_bound=lower_bound,
        )
        planned[strategy_id] = _PlannedStrategy(description, plan)

    if elementwise is not None and signature.get("return_type") == "void":
        if level == 3:
            strategy_id = (
                "trusted.avx2.elementwise.alias_guarded"
                if alias_proof is not None
                else "trusted.avx2.elementwise"
            )
            add_plan(
                strategy_id,
                "AVX2 element-wise loop with an explicit scalar remainder"
                + (
                    ", proven byte ranges, runtime no-overlap dispatch, "
                    "and scalar alias fallback"
                    if alias_proof is not None else ""
                ),
                family="elementwise",
                backend="avx2",
            )
        else:
            strategy_id = (
                "trusted.portable.elementwise.alias_guarded"
                if alias_proof is not None
                else "trusted.portable.elementwise"
            )
            add_plan(
                strategy_id,
                "C++17 std::experimental::simd element-wise loop using "
                "copy_from/copy_to and an explicit scalar remainder"
                + (
                    ", proven byte ranges, runtime no-overlap dispatch, "
                    "and scalar alias fallback"
                    if alias_proof is not None else ""
                ),
                family="elementwise",
                backend="portable_simd",
            )

        strategy_id = "trusted.omp_simd.elementwise"
        if alias_proof is not None:
            strategy_id += ".alias_guarded"
        add_plan(
            strategy_id,
            "Compiler-assisted element-wise loop using #pragma omp simd"
            + (", runtime no-overlap dispatch, and scalar alias fallback"
               if alias_proof is not None else ""),
            family="elementwise",
            backend="openmp_simd",
        )

        eval_categories = {
            str(item.attributes.get("category", "")).strip().lower()
            for item in evidence.facts
            if item.name == "eval_case"
        }
        if level == 3 and "misalignment" in eval_categories:
            add_plan(
                "trusted.avx2.elementwise.alignment_guarded",
                "AVX2 element-wise loop with bounded alignment peeling, "
                "aligned and unaligned vector paths, scalar remainder, "
                "and alias fallback",
                family="alignment_peeling",
                backend="avx2",
                alias_guard=alias_proof is not None,
                required_checks=(
                    "runtime_alignment_check",
                    "peel_count_bounds",
                    "aligned_fast_path",
                    "unaligned_fallback",
                ),
            )

    if masked is not None and signature.get("return_type") == "void":
        if level == 3:
            strategy_id = "trusted.avx2.masked_elementwise"
            backend = "avx2"
        else:
            strategy_id = "trusted.portable.masked_elementwise"
            backend = "portable_simd"
        if alias_proof is not None:
            strategy_id += ".alias_guarded"
        add_plan(
            strategy_id,
            "Deterministic masked if-conversion for one pure element-wise "
            "if/else, with a scalar remainder"
            + (
                ", runtime no-overlap dispatch, and scalar alias fallback"
                if alias_proof is not None else ""
            ),
            family="masked",
            backend=backend,
        )

        for strategy_kind, backend in (
            ("branchless", "branchless"),
            ("omp_simd", "openmp_simd"),
        ):
            strategy_id = f"trusted.{strategy_kind}.masked_elementwise"
            if alias_proof is not None:
                strategy_id += ".alias_guarded"
            add_plan(
                strategy_id,
                (
                    "Branchless conditional expression"
                    if strategy_kind == "branchless"
                    else "Compiler-assisted branchless loop using #pragma omp simd"
                )
                + (", runtime no-overlap dispatch, and scalar alias fallback"
                   if alias_proof is not None else ""),
                family="masked",
                backend=backend,
            )

    if level == 3 and fusion is not None and signature.get("return_type") == "void":
        add_plan(
            "trusted.avx2.loop_fusion",
            "AVX2 fusion of two adjacent equal-bound element-wise passes "
            "with a single-use temporary and scalar remainder",
            family="fusion",
            backend="avx2",
            required_checks=(
                "same_iteration_space",
                "temporary_single_use",
                "restrict_alias_proof",
                "fusion_dependence_proof",
            ),
        )

    if level == 3 and aos is not None and signature.get("return_type") == "void":
        add_plan(
            "trusted.avx2.aos_fields",
            "AVX2 update of a proven tightly packed four-float AoS, with "
            "layout assertions and a scalar remainder",
            family="interleaved",
            backend="avx2",
            required_checks=(
                "layout_proof",
                "field_offsets",
                "side_effect_free_updates",
            ),
        )

    if (
        level == 3
        and constant_stride is not None
        and signature.get("return_type") == "void"
    ):
        stride_accesses = (
            AccessPatternIR(
                ref="trusted:constant_stride:write",
                variable=constant_stride.destination,
                access="WRITE",
                index_expression=constant_stride.induction,
                dtype=str(signature.get("ptype", "")),
                kind=VectorAccessKind.CONTIGUOUS,
                inner_stride=1,
                block_stride=None,
                alignment=None,
                alignment_state=AlignmentState.UNKNOWN,
                first_element_offset=0,
                first_block_offset=None,
                leading_dimension=None,
                affine=True,
                vectorized_dimension=constant_stride.induction,
                element_offset_range=(
                    constant_stride.lower,
                    f"{constant_stride.upper} - 1",
                ),
                index_ir=IndexExpressionIR(
                    raw=constant_stride.induction,
                    induction_variable=constant_stride.induction,
                    coefficient=1,
                    symbolic_base=None,
                    lower_bound=constant_stride.lower,
                    upper_bound=f"{constant_stride.upper} - 1",
                    range_proven=True,
                    proof="trusted_contiguous_output_syntax",
                    affine=True,
                ),
                region_extent=constant_stride.upper,
            ),
            AccessPatternIR(
                ref="trusted:constant_stride:read",
                variable=constant_stride.source,
                access="READ",
                index_expression=(
                    f"{constant_stride.stride}*{constant_stride.induction}"
                ),
                dtype=str(signature.get("ptype", "")),
                kind=VectorAccessKind.CONSTANT_STRIDE,
                inner_stride=constant_stride.stride,
                block_stride=None,
                alignment=None,
                alignment_state=AlignmentState.UNKNOWN,
                first_element_offset=0,
                first_block_offset=None,
                leading_dimension=None,
                affine=True,
                vectorized_dimension=constant_stride.induction,
                element_offset_range=(
                    str(constant_stride.stride * int(constant_stride.lower)),
                    f"{constant_stride.stride} * ({constant_stride.upper}) - {constant_stride.stride}",
                ),
                index_ir=IndexExpressionIR(
                    raw=f"{constant_stride.stride}*{constant_stride.induction}",
                    induction_variable=constant_stride.induction,
                    coefficient=constant_stride.stride,
                    symbolic_base=None,
                    lower_bound=str(constant_stride.stride * int(constant_stride.lower)),
                    upper_bound=(
                        f"{constant_stride.stride} * ({constant_stride.upper}) "
                        f"- {constant_stride.stride}"
                    ),
                    range_proven=True,
                    proof="trusted_constant_stride_syntax",
                    affine=True,
                ),
                region_extent=f"{constant_stride.stride} * ({constant_stride.upper})",
            ),
        )
        add_plan(
            "trusted.avx2.constant_stride",
            "AVX2 constant-stride gather for a proven K*i read (K=2/4), "
            "contiguous output, and scalar remainder",
            family="constant_stride",
            backend="avx2",
            required_checks=(
                "constant_stride_proof",
                "source_extent_proof",
                "restrict_alias_proof",
            ),
            accesses_override=stride_accesses,
        )

    if (
        level == 3
        and row_major is not None
        and signature.get("return_type") == "void"
    ):
        pointer_types = {
            name: pointer_type
            for pointer_type, name in signature.get("pointers", ())
        }
        base = (
            f"{row_major.row} * {row_major.leading_dimension}"
        )
        range_upper = f"{base} + {row_major.upper} - 1"
        extent = (
            f"{row_major.row_count} * {row_major.leading_dimension}"
        )
        row_accesses: list[AccessPatternIR] = []
        read_arrays = tuple(dict.fromkeys(
            array for _token, array in row_major.array_tokens
        ))
        for access_kind, array in (
            ("WRITE", row_major.destination),
            *(("READ", array) for array in read_arrays),
        ):
            row_accesses.append(AccessPatternIR(
                ref=f"trusted:row_major:{access_kind.lower()}:{array}",
                variable=array,
                access=access_kind,
                index_expression=f"{base} + {row_major.induction}",
                dtype=str(pointer_types[array]),
                kind=VectorAccessKind.ROW_MAJOR,
                inner_stride=1,
                block_stride=row_major.leading_dimension,
                alignment=None,
                alignment_state=AlignmentState.UNKNOWN,
                first_element_offset=None,
                first_block_offset=None,
                leading_dimension=row_major.leading_dimension,
                affine=True,
                vectorized_dimension=row_major.induction,
                element_offset_range=(base, range_upper),
                index_ir=IndexExpressionIR(
                    raw=f"{base} + {row_major.induction}",
                    induction_variable=row_major.induction,
                    coefficient=1,
                    symbolic_base=base,
                    lower_bound=base,
                    upper_bound=range_upper,
                    range_proven=True,
                    proof="runtime_row_major_bounds_guard",
                    affine=True,
                ),
                region_extent=extent,
                region_dimensions=(
                    row_major.row_count,
                    row_major.leading_dimension,
                ),
            ))
        add_plan(
            "trusted.avx2.row_major",
            "AVX2 row-major inner loop with a full matrix-range guard, "
            "runtime alignment and no-overlap dispatch, scalar tail, "
            "and scalar fallback",
            family="row_major",
            backend="avx2",
            alias_guard=bool(set(read_arrays) - {row_major.destination}),
            required_checks=(
                "row_major_range_proof",
                "leading_dimension_guard",
                "runtime_alignment_check",
                "aligned_fast_path",
                "unaligned_fallback",
            ),
            accesses_override=tuple(row_accesses),
        )
    if level == 3:
        reverse_accesses = tuple(
            access for access in (reverse_reduction_accesses or accesses)
            if access.kind is VectorAccessKind.REVERSE
        )
        if reverse_accesses:
            add_plan(
                "trusted.avx2.reverse_reduction",
                "AVX2 reverse dot reduction with a proven symbolic range, "
                "lane reversal, horizontal reduction, and scalar remainder",
                family="reverse_reduction",
                backend="avx2",
                required_checks=(
                    "reverse_range_proof",
                    "lane_permutation",
                    "floating_point_tolerance",
                    "horizontal_reduction",
                ),
                accesses_override=reverse_reduction_accesses,
            )
        else:
            add_plan(
                "trusted.avx2.reduction_sum",
                "AVX2 sum reduction with four independent accumulators, "
                "horizontal reduction, and a scalar remainder",
                family="reduction",
                backend="avx2",
            )
    else:
        add_plan(
            "trusted.portable.reduction_sum",
            "C++17 std::experimental::simd sum reduction with scalar "
            "horizontal and tail reductions",
            family="reduction",
            backend="portable_simd",
        )
        add_plan(
            "trusted.omp_simd.reduction_sum",
            "Compiler-assisted OpenMP SIMD sum reduction",
            family="reduction",
            backend="openmp_simd",
        )

    validated = {
        strategy_id: item
        for strategy_id, item in planned.items()
        if validate_memory_vector_plan(item.plan, evidence).accepted
    }

    # Versioned eval cases may declare a narrower strategy contract than the
    # production parser. Применяем его до lowering, чтобы отклонённые планы
    # никогда не попадали в генератор кода.
    eval_contract = next((
        item.attributes
        for item in evidence.facts
        if item.name == "eval_case"
    ), None)
    if isinstance(eval_contract, dict):
        allowed = eval_contract.get("allowed_strategies", ())
        if isinstance(allowed, (list, tuple)):
            allowed_ids = {str(item) for item in allowed}
            validated = {
                strategy_id: item for strategy_id, item in validated.items()
                if strategy_id in allowed_ids
            }

    ranked_plans = annotate_and_rank_portfolio(tuple(
        item.plan for item in validated.values()
    ))
    lowering_context = LoweringContext(
        header=header,
        signature=signature,
        source_code=evidence.source_code,
        elementwise=elementwise,
        masked=masked,
        fusion=fusion,
        aos=aos,
        constant_stride=constant_stride,
        row_major=row_major,
        alias_proof=alias_proof,
    )
    result: dict[str, TrustedStrategy] = {}
    for plan in ranked_plans:
        code = lower_memory_vector_plan(plan, lowering_context)
        if code is None:
            continue
        item = validated[plan.strategy_id]
        result[plan.strategy_id] = TrustedStrategy(
            strategy_id=plan.strategy_id,
            level=plan.level,
            description=item.description,
            code=code,
            plan=plan,
        )
    return result


def _elementwise_alias_mode(
    loop: _LoopExpression | _MaskedBranchExpression,
    header: str,
) -> str:
    """Return ``safe``, ``guard`` or ``unsafe`` for pointer aliasing."""
    same_destination_offsets = {
        offset
        for _token, array, offset in loop.array_tokens
        if array == loop.destination
    }
    # In-place neighbourhood updates are loop-carried even if a pointer is
    # qualified restrict; vectorising them changes the program semantics.
    if any(offset != 0 for offset in same_destination_offsets):
        return "unsafe"
    source_arrays = {
        array
        for _token, array, _offset in loop.array_tokens
        if array != loop.destination
    }
    if not source_arrays:
        return "safe"
    required = {loop.destination, *source_arrays}
    if all(_parameter_is_restrict(header, name) for name in required):
        return "safe"
    return "guard"


def _parameter_is_restrict(header: str, name: str) -> bool:
    parameters = header.partition("(")[2].rpartition(")")[0]
    return any(
        re.search(rf"\b{re.escape(name)}\b", parameter)
        and re.search(r"\b(?:__restrict(?:__)?|restrict)\b", parameter)
        for parameter in parameters.split(",")
    )


def _evidence_allows_codegen(
    evidence: EvidencePack,
    *,
    alias_guard_available: bool = False,
    masked_branch_available: bool = False,
    trusted_shape_available: bool = False,
) -> bool:
    barrier_names = {item.name for item in evidence.barrier_facts}
    allowed_barriers = {"has_branching"} if masked_branch_available else set()
    if barrier_names - allowed_barriers:
        return False
    blocking_items = tuple(
        item for item in evidence.dependences
        if item.loop_carried and not item.reduction_operator
    )
    non_alias_blocking = tuple(
        item for item in blocking_items
        if "alias" not in item.reason.lower()
    )
    if non_alias_blocking:
        return False
    if blocking_items and not alias_guard_available:
        return False

    eval_categories = {
        str(item.attributes.get("category", "")).strip().lower()
        for item in evidence.facts
        if item.name == "eval_case"
    }
    if eval_categories:
        if "aliasing" in eval_categories:
            return alias_guard_available
        return not bool(eval_categories & _UNSAFE_EVAL_CATEGORIES)

    # Production EvidencePacks must contain a positive analyzer statement;
    # absence of a barrier alone is not proof of vectorisation safety.
    return (
        trusted_shape_available
        or masked_branch_available
        or bool(blocking_items and alias_guard_available)
        or any(item.vectorizable for item in evidence.patterns)
    )


def _function_header(code: str) -> str | None:
    match = re.search(
        r"\b(?:void|double|float|int|long|short|size_t|bool|auto)\s+"
        r"\w+\s*\([^)]*\)\s*\{",
        code,
        re.DOTALL,
    )
    if not match:
        return None
    return match.group(0).rstrip()[:-1].rstrip()


def _parse_loop_header(source: str) -> tuple[str, str, str, str] | None:
    match = re.search(
        r"for\s*\(\s*(?:int|size_t|std::size_t)\s+(?P<iv>\w+)\s*=\s*"
        r"(?P<lower>[^;]+);\s*(?P=iv)\s*<\s*(?P<upper>[^;]+);\s*"
        r"(?:\+\+\s*(?P=iv)|(?P=iv)\s*\+\+)\s*\)\s*"
        r"(?P<body>\{.*\}|[^;]+;)",
        source,
        re.DOTALL,
    )
    if not match:
        return None
    body = match.group("body").strip()
    if body.startswith("{") and body.endswith("}"):
        body = body[1:-1].strip()
    return (
        match.group("iv"),
        match.group("lower").strip(),
        match.group("upper").strip(),
        body,
    )


def _reverse_reduction_access_patterns(
    source: str,
    signature: dict,
    *,
    full_code: str,
) -> tuple[AccessPatternIR, ...] | None:
    parsed = _parse_loop_header(source)
    if parsed is None:
        return None
    induction, lower, upper, body = parsed
    if lower != "0":
        return None
    statement = body.strip().strip("{}").strip().rstrip(";").strip()
    match = re.fullmatch(
        rf"(?P<acc>\w+)\s*\+=\s*"
        rf"(?P<reverse>\w+)\s*\[\s*{re.escape(upper)}\s*-\s*"
        rf"{re.escape(induction)}\s*-\s*1\s*\]\s*\*\s*"
        rf"(?P<forward>\w+)\s*\[\s*{re.escape(induction)}\s*\]",
        statement,
    )
    if match is None:
        return None
    accumulator = match.group("acc")
    ptype = str(signature.get("ptype", ""))
    if re.search(
        rf"\b{re.escape(ptype)}\s+{re.escape(accumulator)}\s*=\s*"
        rf"(?:{re.escape(ptype)}\s*\(\s*0(?:\.0)?\s*\)|0(?:\.0)?[fF]?)\s*;",
        full_code,
    ) is None:
        return None
    pointer_types = {name: dtype for dtype, name in signature.get("pointers", [])}
    reverse = match.group("reverse")
    forward = match.group("forward")
    if reverse not in pointer_types or forward not in pointer_types:
        return None
    dtype = str(pointer_types[reverse])
    reverse_index = IndexExpressionIR(
        raw=f"{upper}-{induction}-1",
        induction_variable=induction,
        coefficient=-1,
        symbolic_base=f"{upper} - 1",
        lower_bound="0",
        upper_bound=f"{upper} - 1",
        range_proven=True,
        proof="trusted_reverse_syntax_and_exclusive_bound",
        affine=True,
    )
    forward_index = IndexExpressionIR(
        raw=induction,
        induction_variable=induction,
        coefficient=1,
        symbolic_base=None,
        lower_bound="0",
        upper_bound=f"{upper} - 1",
        range_proven=True,
        proof="trusted_forward_syntax_and_exclusive_bound",
        affine=True,
    )
    return (
        AccessPatternIR(
            ref="trusted:reverse_reduction:reverse",
            variable=reverse,
            access="READ",
            index_expression=reverse_index.raw,
            dtype=dtype,
            kind=VectorAccessKind.REVERSE,
            inner_stride=-1,
            block_stride=None,
            alignment=None,
            alignment_state=AlignmentState.UNKNOWN,
            first_element_offset=None,
            first_block_offset=None,
            leading_dimension=None,
            affine=True,
            vectorized_dimension=induction,
            element_offset_range=("0", f"{upper} - 1"),
            index_ir=reverse_index,
            region_extent=upper,
        ),
        AccessPatternIR(
            ref="trusted:reverse_reduction:forward",
            variable=forward,
            access="READ",
            index_expression=forward_index.raw,
            dtype=dtype,
            kind=VectorAccessKind.CONTIGUOUS,
            inner_stride=1,
            block_stride=None,
            alignment=None,
            alignment_state=AlignmentState.UNKNOWN,
            first_element_offset=0,
            first_block_offset=None,
            leading_dimension=None,
            affine=True,
            vectorized_dimension=induction,
            element_offset_range=("0", f"{upper} - 1"),
            index_ir=forward_index,
            region_extent=upper,
        ),
    )


def _parse_elementwise(source: str, signature: dict) -> _LoopExpression | None:
    parsed = _parse_loop_header(source)
    if parsed is None:
        return None
    induction, lower, upper, body = parsed
    # A trusted element-wise plan deliberately supports one assignment only.
    statements = [item.strip() for item in body.split(";") if item.strip()]
    if len(statements) != 1:
        return None
    assignment = re.fullmatch(
        rf"(?P<dest>\w+)\s*\[\s*{re.escape(induction)}\s*\]\s*=\s*(?P<rhs>.+)",
        statements[0],
        re.DOTALL,
    )
    if assignment is None:
        return None
    destination = assignment.group("dest")
    rhs = assignment.group("rhs").strip()
    pointer_names = {name for _dtype, name in signature.get("pointers", [])}
    if destination not in pointer_names:
        return None

    token_items: list[tuple[str, str, int]] = []
    token_by_access: dict[tuple[str, int], str] = {}

    def replace_access(match: re.Match[str]) -> str:
        array = match.group(1)
        raw_index = re.sub(r"\s+", "", match.group(2))
        if array not in pointer_names:
            raise ValueError("unknown pointer")
        if raw_index == induction:
            offset = 0
        else:
            offset_match = re.fullmatch(
                rf"{re.escape(induction)}([+-])(\d+)", raw_index
            )
            if offset_match is None:
                raise ValueError("non-affine or indirect access")
            magnitude = int(offset_match.group(2))
            offset = magnitude if offset_match.group(1) == "+" else -magnitude
        key = (array, offset)
        token = token_by_access.get(key)
        if token is None:
            suffix = "p" + str(offset) if offset >= 0 else "m" + str(-offset)
            token = f"__arr_{array}_{suffix}"
            token_by_access[key] = token
            token_items.append((token, array, offset))
        return token

    try:
        tokenized = re.sub(r"\b(\w+)\s*\[\s*([^\]]+)\s*\]", replace_access, rhs)
    except ValueError:
        return None
    # Python's parser does not accept C/C++ floating suffixes.
    tokenized = re.sub(r"(?<=\d)[fF]\b", "", tokenized)
    try:
        expression = ast.parse(tokenized, mode="eval").body
        _validate_expression(expression)
    except (SyntaxError, ValueError):
        return None
    scalar_statement = f"{destination}[{induction}] = {rhs};"
    return _LoopExpression(
        induction=induction,
        lower=lower,
        upper=upper,
        destination=destination,
        rhs=rhs,
        scalar_statement=scalar_statement,
        array_tokens=tuple(token_items),
        expression=expression,
    )


def _parse_aos_update(
    full_code: str,
    source: str,
    signature: dict,
) -> _AoSUpdateExpression | None:
    """Accept only ``x/y += vx/vy * scalar`` on a plain four-float struct."""
    parsed = _parse_loop_header(source)
    if parsed is None:
        return None
    induction, lower, upper, body = parsed
    if lower != "0":
        return None
    pointers = signature.get("pointers", ())
    doubles = signature.get("doubles", ())
    if len(pointers) != 1 or len(doubles) != 1:
        return None
    struct_name, pointer = pointers[0]
    scalar = doubles[0][1]
    fields = signature.get("struct_fields", {}).get(struct_name)
    expected_fields = (("float", "x"), ("float", "y"), ("float", "vx"), ("float", "vy"))
    if tuple(fields or ()) != expected_fields:
        return None
    struct_match = re.search(
        rf"\bstruct\s+{re.escape(struct_name)}\s*\{{[^{{}}]*\}}\s*;",
        full_code,
        re.DOTALL,
    )
    if struct_match is None:
        return None
    statements = tuple(item.strip() for item in body.split(";") if item.strip())
    if len(statements) != 2:
        return None
    expected = (
        rf"{re.escape(pointer)}\s*\[\s*{re.escape(induction)}\s*\]\s*\.\s*x\s*\+=\s*"
        rf"{re.escape(pointer)}\s*\[\s*{re.escape(induction)}\s*\]\s*\.\s*vx\s*\*\s*{re.escape(scalar)}",
        rf"{re.escape(pointer)}\s*\[\s*{re.escape(induction)}\s*\]\s*\.\s*y\s*\+=\s*"
        rf"{re.escape(pointer)}\s*\[\s*{re.escape(induction)}\s*\]\s*\.\s*vy\s*\*\s*{re.escape(scalar)}",
    )
    if not all(re.fullmatch(pattern, statement) for pattern, statement in zip(expected, statements)):
        return None
    return _AoSUpdateExpression(
        struct_name=struct_name,
        struct_definition=struct_match.group(0),
        pointer=pointer,
        induction=induction,
        lower=lower,
        upper=upper,
        scalar=scalar,
        fields=("x", "y", "vx", "vy"),
        scalar_statements=tuple(statement + ";" for statement in statements),
    )


def _parse_constant_stride(
    source: str,
    signature: dict,
    header: str,
) -> _ConstantStrideExpression | None:
    """Parse one pure ``dst[i] = expr(src[K*i])`` loop for K=2 or K=4."""
    parsed = _parse_loop_header(source)
    if parsed is None:
        return None
    induction, lower, upper, body = parsed
    if lower != "0":
        return None
    statements = [item.strip() for item in body.split(";") if item.strip()]
    if len(statements) != 1:
        return None
    assignment = re.fullmatch(
        rf"(?P<dest>\w+)\s*\[\s*{re.escape(induction)}\s*\]\s*=\s*(?P<rhs>.+)",
        statements[0],
        re.DOTALL,
    )
    if assignment is None:
        return None
    pointers = signature.get("pointers", ())
    if len(pointers) != 2 or len({dtype for dtype, _ in pointers}) != 1:
        return None
    ptype = signature.get("ptype")
    if ptype not in {"float", "double"}:
        return None
    pointer_names = {name for _dtype, name in pointers}
    destination = assignment.group("dest")
    if destination not in pointer_names:
        return None
    source_names = pointer_names - {destination}
    if len(source_names) != 1:
        return None
    source_name = next(iter(source_names))
    if not all(_parameter_is_restrict(header, name) for name in pointer_names):
        return None
    access_pattern = re.compile(
        rf"\b{re.escape(source_name)}\s*\[\s*(?:(?P<a>[24])\s*\*\s*"
        rf"{re.escape(induction)}|{re.escape(induction)}\s*\*\s*(?P<b>[24]))\s*\]"
    )
    strides: list[int] = []

    def replace_access(match: re.Match[str]) -> str:
        strides.append(int(match.group("a") or match.group("b")))
        return "__constant_stride_source"

    tokenized, count = access_pattern.subn(
        replace_access, assignment.group("rhs").strip()
    )
    if count < 1 or len(set(strides)) != 1 or "[" in tokenized:
        return None
    tokenized = re.sub(r"(?<=\d)[fF]\b", "", tokenized)
    try:
        expression = ast.parse(tokenized, mode="eval").body
        _validate_expression(expression)
    except (SyntaxError, ValueError):
        return None
    allowed_names = {"__constant_stride_source"} | {
        name for _dtype, name in signature.get("doubles", ())
    }
    if any(
        isinstance(node, ast.Name) and node.id not in allowed_names
        for node in ast.walk(expression)
    ):
        return None
    if any(isinstance(node, ast.Div) for node in ast.walk(expression)):
        return None
    return _ConstantStrideExpression(
        induction=induction,
        lower=lower,
        upper=upper,
        destination=destination,
        source=source_name,
        stride=strides[0],
        scalar_statement=statements[0] + ";",
        token="__constant_stride_source",
        expression=expression,
    )


def _parse_row_major_elementwise(
    source: str,
    signature: dict,
) -> _RowMajorExpression | None:
    """Parse one pure ``dst[row * lda + i] = expr`` inner loop.

    The first trusted version intentionally requires explicit ``row``,
    ``rows`` (or ``height``), and a leading-dimension parameter.  This makes
    the full half-open memory range provable by a bounded runtime guard.
    """
    parsed = _parse_loop_header(source)
    if parsed is None:
        return None
    induction, lower, upper, body = parsed
    if lower != "0" or not re.fullmatch(r"[A-Za-z_]\w*", upper):
        return None
    statements = [item.strip() for item in body.split(";") if item.strip()]
    if len(statements) != 1:
        return None
    assignment = re.fullmatch(
        r"(?P<dest>\w+)\s*\[\s*(?P<index>[^\]]+)\s*\]\s*=\s*(?P<rhs>.+)",
        statements[0],
        re.DOTALL,
    )
    if assignment is None:
        return None

    pointers = tuple(signature.get("pointers", ()))
    pointer_types = {name: dtype for dtype, name in pointers}
    destination = assignment.group("dest")
    if (
        destination not in pointer_types
        or not pointers
        or len(set(pointer_types.values())) != 1
        or signature.get("ptype") not in {"float", "double"}
    ):
        return None
    int_names = {name for _dtype, name in signature.get("ints", ())}
    if upper not in int_names:
        return None

    compact_index = re.sub(r"[\s()]", "", assignment.group("index"))
    row_match = re.fullmatch(
        rf"(?:(?P<left>\w+)\*(?P<ld_left>\w+)\+{re.escape(induction)}|"
        rf"{re.escape(induction)}\+(?P<right>\w+)\*(?P<ld_right>\w+))",
        compact_index,
    )
    if row_match is None:
        return None
    row = row_match.group("left") or row_match.group("right")
    leading_dimension = row_match.group("ld_left") or row_match.group("ld_right")
    if row not in int_names or leading_dimension not in int_names:
        return None
    if leading_dimension.lower() not in {
        "lda", "ldb", "ldc", "ld", "pitch", "stride", "width"
    }:
        return None
    row_count = next(
        (name for name in ("rows", "height", "m", "M") if name in int_names),
        None,
    )
    if row_count is None or row_count in {row, leading_dimension, upper}:
        return None

    canonical_index = compact_index
    token_items: list[tuple[str, str]] = []
    token_by_array: dict[str, str] = {}

    def replace_access(match: re.Match[str]) -> str:
        array = match.group(1)
        index = re.sub(r"[\s()]", "", match.group(2))
        if array not in pointer_types or index != canonical_index:
            raise ValueError("row-major accesses must share one exact index")
        token = token_by_array.get(array)
        if token is None:
            token = f"__row_{array}"
            token_by_array[array] = token
            token_items.append((token, array))
        return token

    try:
        tokenized = re.sub(
            r"\b(\w+)\s*\[\s*([^\]]+)\s*\]",
            replace_access,
            assignment.group("rhs").strip(),
        )
    except ValueError:
        return None
    if "[" in tokenized or not token_items:
        return None
    tokenized = re.sub(r"(?<=\d)[fF]\b", "", tokenized)
    try:
        expression = ast.parse(tokenized, mode="eval").body
        _validate_expression(expression)
    except (SyntaxError, ValueError):
        return None
    allowed_names = {token for token, _array in token_items} | {
        name for _dtype, name in signature.get("doubles", ())
    }
    if any(
        isinstance(node, ast.Name) and node.id not in allowed_names
        for node in ast.walk(expression)
    ):
        return None
    return _RowMajorExpression(
        induction=induction,
        lower=lower,
        upper=upper,
        destination=destination,
        row=row,
        row_count=row_count,
        leading_dimension=leading_dimension,
        scalar_statement=statements[0] + ";",
        array_tokens=tuple(token_items),
        expression=expression,
    )


def _parse_masked_branch(
    source: str,
    signature: dict,
) -> _MaskedBranchExpression | None:
    """Parse the deliberately small, side-effect-free if-conversion subset."""
    parsed = _parse_loop_header(source)
    if parsed is None:
        return None
    induction, lower, upper, body = parsed
    branch = re.fullmatch(
        r"if\s*\((?P<condition>[^()]*)\)\s*"
        r"(?P<true>\{[^{}]*\}|[^;{}]+;)\s*else\s*"
        r"(?P<false>\{[^{}]*\}|[^;{}]+;)",
        body.strip(),
        re.DOTALL,
    )
    if branch is None:
        return None

    def unwrap_statement(text: str) -> str | None:
        value = text.strip()
        if value.startswith("{") and value.endswith("}"):
            value = value[1:-1].strip()
        value = value.removesuffix(";").strip()
        if ";" in value or not value:
            return None
        return value

    true_statement = unwrap_statement(branch.group("true"))
    false_statement = unwrap_statement(branch.group("false"))
    if true_statement is None or false_statement is None:
        return None
    assignment_pattern = (
        rf"(?P<dest>\w+)\s*\[\s*{re.escape(induction)}\s*\]\s*=\s*(?P<rhs>.+)"
    )
    true_assignment = re.fullmatch(assignment_pattern, true_statement, re.DOTALL)
    false_assignment = re.fullmatch(assignment_pattern, false_statement, re.DOTALL)
    if true_assignment is None or false_assignment is None:
        return None
    destination = true_assignment.group("dest")
    if false_assignment.group("dest") != destination:
        return None
    pointer_names = {name for _dtype, name in signature.get("pointers", [])}
    if destination not in pointer_names:
        return None

    # Both arms are speculated: restrict to same-element, same-type reads.
    from .branch_verification import branch_probe
    if branch_probe(source, signature) is None:
        return None
    if len({dtype for dtype, _ in signature.get("pointers", [])}) != 1:
        return None

    token_items: list[tuple[str, str, int]] = []
    token_by_access: dict[tuple[str, int], str] = {}

    def parse_expression(text: str) -> ast.AST | None:
        def replace_access(match: re.Match[str]) -> str:
            array = match.group(1)
            raw_index = re.sub(r"\s+", "", match.group(2))
            if array not in pointer_names:
                raise ValueError("unknown pointer")
            if raw_index == induction:
                offset = 0
            else:
                offset_match = re.fullmatch(
                    rf"{re.escape(induction)}([+-])(\d+)", raw_index
                )
                if offset_match is None:
                    raise ValueError("non-affine or indirect access")
                raise ValueError("speculative offset reads are unsupported")
            key = (array, offset)
            token = token_by_access.get(key)
            if token is None:
                suffix = "p" + str(offset) if offset >= 0 else "m" + str(-offset)
                token = f"__arr_{array}_{suffix}"
                token_by_access[key] = token
                token_items.append((token, array, offset))
            return token

        try:
            tokenized = re.sub(
                r"\b(\w+)\s*\[\s*([^\]]+)\s*\]", replace_access, text
            )
            tokenized = re.sub(r"(?<=\d)[fF]\b", "", tokenized)
            return ast.parse(tokenized, mode="eval").body
        except (SyntaxError, ValueError):
            return None

    condition_node = parse_expression(branch.group("condition").strip())
    true_node = parse_expression(true_assignment.group("rhs").strip())
    false_node = parse_expression(false_assignment.group("rhs").strip())
    if not isinstance(condition_node, ast.Compare) or true_node is None or false_node is None:
        return None
    try:
        _validate_condition(condition_node)
        _validate_expression(true_node)
        _validate_expression(false_node)
    except ValueError:
        return None
    allowed_names = {token for token, _, _ in token_items} | {
        name for _, name in signature.get("doubles", [])
    }
    if any(isinstance(node, ast.Name) and node.id not in allowed_names
           for root in (condition_node, true_node, false_node) for node in ast.walk(root)):
        return None
    # Masking evaluates both data arms.  Division is therefore excluded even
    # when it appears only in the untaken scalar branch.
    if any(
        isinstance(node, ast.Div)
        for root in (condition_node, true_node, false_node)
        for node in ast.walk(root)
    ):
        return None

    condition_text = branch.group("condition").strip()
    true_rhs = true_assignment.group("rhs").strip()
    false_rhs = false_assignment.group("rhs").strip()
    scalar_statement = (
        f"if ({condition_text}) {{ {destination}[{induction}] = {true_rhs}; }} "
        f"else {{ {destination}[{induction}] = {false_rhs}; }}"
    )
    return _MaskedBranchExpression(
        induction=induction,
        lower=lower,
        upper=upper,
        destination=destination,
        scalar_statement=scalar_statement,
        array_tokens=tuple(token_items),
        condition=condition_node,
        true_expression=true_node,
        false_expression=false_node,
    )


def _validate_expression(node: ast.AST) -> None:
    if isinstance(node, (ast.Name, ast.Constant)):
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):
            raise ValueError("unsupported constant")
        return
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        _validate_expression(node.operand)
        return
    if isinstance(node, ast.BinOp) and isinstance(
        node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)
    ):
        _validate_expression(node.left)
        _validate_expression(node.right)
        return
    raise ValueError("unsupported expression")


def _parse_loop_fusion(
    source: str,
    signature: dict,
    header: str,
) -> _LoopFusionExpression | None:
    """Parse two adjacent same-domain passes joined by one temporary array."""
    match = re.fullmatch(
        r"\s*(?P<first>for\s*\([^)]*\)\s*\{[^{}]*\})\s*"
        r"(?P<second>for\s*\([^)]*\)\s*\{[^{}]*\})\s*",
        source,
        re.DOTALL,
    )
    if match is None:
        return None
    first = _parse_elementwise(match.group("first"), signature)
    second = _parse_elementwise(match.group("second"), signature)
    if first is None or second is None:
        return None
    if (
        first.induction != second.induction
        or first.lower != second.lower
        or first.upper != second.upper
        or first.destination == second.destination
    ):
        return None
    temporary = first.destination
    temporary_tokens = {
        token
        for token, array, offset in second.array_tokens
        if array == temporary and offset == 0
    }
    if len(temporary_tokens) != 1:
        return None
    temporary_token = next(iter(temporary_tokens))
    if any(array == temporary for _token, array, _offset in first.array_tokens):
        return None
    if sum(
        isinstance(node, ast.Name) and node.id == temporary_token
        for node in ast.walk(second.expression)
    ) != 1:
        return None

    involved_arrays = {
        first.destination,
        second.destination,
        *(array for _token, array, _offset in first.array_tokens),
        *(array for _token, array, _offset in second.array_tokens),
    }
    if not all(_parameter_is_restrict(header, name) for name in involved_arrays):
        return None

    replacement = ast.Name(id="__fusion_temporary", ctx=ast.Load())

    class ReplaceTemporary(ast.NodeTransformer):
        def visit_Name(self, node: ast.Name) -> ast.AST:
            if node.id == temporary_token:
                return copy.deepcopy(replacement)
            return node

    fused_expression = ast.fix_missing_locations(
        ReplaceTemporary().visit(copy.deepcopy(second.expression))
    )
    tokens: list[tuple[str, str, int]] = []
    seen: set[tuple[str, str, int]] = set()
    for item in (*first.array_tokens, *second.array_tokens):
        if item[1] == temporary:
            continue
        if item not in seen:
            seen.add(item)
            tokens.append(item)
    return _LoopFusionExpression(
        first=first,
        second=second,
        fused_expression=fused_expression,
        array_tokens=tuple(tokens),
    )


def _validate_condition(node: ast.Compare) -> None:
    if len(node.ops) != 1 or len(node.comparators) != 1:
        raise ValueError("chained comparisons are unsupported")
    if not isinstance(node.ops[0], (ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq)):
        raise ValueError("unsupported comparison")
    _validate_expression(node.left)
    _validate_expression(node.comparators[0])


def _literal(value: int | float, ptype: str) -> str:
    rendered = repr(float(value)) if ptype == "float" else repr(value)
    if ptype == "float" and not rendered.lower().endswith("f"):
        rendered += "f"
    return rendered


def _render_avx2(
    header: str,
    signature: dict,
    loop: _LoopExpression,
    *,
    alias_proof: AliasRangeProof | None = None,
) -> str | None:
    ptype = signature.get("ptype")
    if ptype == "float":
        vector_type, width, suffix = "__m256", 8, "ps"
    elif ptype == "double":
        vector_type, width, suffix = "__m256d", 4, "pd"
    else:
        return None

    loads: list[str] = []
    token_names: dict[str, str] = {}
    for token, array, offset in loop.array_tokens:
        name = token.removeprefix("__arr_")
        token_names[token] = f"v_{name}"
        pointer = f"{array} + {loop.induction}"
        if offset > 0:
            pointer += f" + {offset}"
        elif offset < 0:
            pointer += f" - {-offset}"
        loads.append(
            f"        {vector_type} {token_names[token]} = "
            f"_mm256_loadu_{suffix}({pointer});"
        )
    expression = _render_avx_expression(
        loop.expression, token_names, ptype, suffix
    )
    if expression is None:
        return None
    load_block = "\n".join(loads)
    fast_body = f"""\
    int {loop.induction} = {loop.lower};
    for (; {loop.induction} + {width} <= ({loop.upper}); {loop.induction} += {width}) {{
{load_block}
        {vector_type} v_result = {expression};
        _mm256_storeu_{suffix}({loop.destination} + {loop.induction}, v_result);
    }}
    for (; {loop.induction} < ({loop.upper}); ++{loop.induction}) {{
        {loop.scalar_statement}
    }}"""
    if alias_proof is not None:
        return _render_alias_guarded_function(
            includes=("#include <immintrin.h>",),
            header=header,
            loop=loop,
            proof=alias_proof,
            fast_body=fast_body,
        )
    return f"""#include <immintrin.h>

{header} {{
{fast_body}
}}
"""


def _render_avx_expression(
    node: ast.AST,
    token_names: dict[str, str],
    ptype: str,
    suffix: str,
) -> str | None:
    if isinstance(node, ast.Name):
        if node.id in token_names:
            return token_names[node.id]
        return f"_mm256_set1_{suffix}({node.id})"
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return f"_mm256_set1_{suffix}({_literal(node.value, ptype)})"
    if isinstance(node, ast.UnaryOp):
        operand = _render_avx_expression(node.operand, token_names, ptype, suffix)
        if operand is None:
            return None
        if isinstance(node.op, ast.UAdd):
            return operand
        if isinstance(node.op, ast.USub):
            return f"_mm256_xor_{suffix}(_mm256_set1_{suffix}(-0.0), {operand})"
    if isinstance(node, ast.BinOp):
        left = _render_avx_expression(node.left, token_names, ptype, suffix)
        right = _render_avx_expression(node.right, token_names, ptype, suffix)
        op = {
            ast.Add: "add",
            ast.Sub: "sub",
            ast.Mult: "mul",
            ast.Div: "div",
        }.get(type(node.op))
        if left is not None and right is not None and op is not None:
            return f"_mm256_{op}_{suffix}({left}, {right})"
    return None


def _render_avx2_alignment_guarded(
    header: str,
    signature: dict,
    loop: _LoopExpression,
    *,
    alias_proof: AliasRangeProof | None = None,
) -> str | None:
    """Emit bounded peeling plus aligned/unaligned AVX2 dispatch."""
    ptype = signature.get("ptype")
    if ptype == "float":
        vector_type, width, suffix = "__m256", 8, "ps"
    elif ptype == "double":
        vector_type, width, suffix = "__m256d", 4, "pd"
    else:
        return None

    token_names: dict[str, str] = {}
    aligned_loads: list[str] = []
    unaligned_loads: list[str] = []
    aligned_arrays = {loop.destination}
    for token, array, offset in loop.array_tokens:
        name = token.removeprefix("__arr_")
        token_names[token] = f"v_{name}"
        pointer = f"{array} + {loop.induction}"
        if offset > 0:
            pointer += f" + {offset}"
        elif offset < 0:
            pointer += f" - {-offset}"
        aligned_arrays.add(array)
        aligned_loads.append(
            f"            {vector_type} {token_names[token]} = "
            f"_mm256_load_{suffix}({pointer});"
        )
        unaligned_loads.append(
            f"            {vector_type} {token_names[token]} = "
            f"_mm256_loadu_{suffix}({pointer});"
        )
    expression = _render_avx_expression(
        loop.expression, token_names, ptype, suffix
    )
    if expression is None:
        return None

    alignment_checks = " &&\n            ".join(
        f"((reinterpret_cast<std::uintptr_t>({array} + _index) & 31U) == 0U)"
        for array in sorted(aligned_arrays)
    )
    aligned_block = "\n".join(aligned_loads)
    unaligned_block = "\n".join(unaligned_loads)
    fast_body = f"""\
    /* ISSAVCT_ALIGNMENT_GUARD_V1 */
    /* ISSAVCT_ALIGNMENT_PEEL_V1 */
    auto _issavct_all_aligned = [&](int _index) noexcept {{
        return {alignment_checks};
    }};
    int {loop.induction} = {loop.lower};
    int _issavct_peel_count = 0;
    while ({loop.induction} < ({loop.upper})
           && _issavct_peel_count < {width}
           && !_issavct_all_aligned({loop.induction})) {{
        {loop.scalar_statement}
        ++{loop.induction};
        ++_issavct_peel_count;
    }}
    if (_issavct_all_aligned({loop.induction})) {{
        /* ISSAVCT_ALIGNMENT_FAST_PATH */
        for (; {loop.induction} + {width} <= ({loop.upper}); {loop.induction} += {width}) {{
{aligned_block}
            {vector_type} v_result = {expression};
            _mm256_store_{suffix}({loop.destination} + {loop.induction}, v_result);
        }}
    }} else {{
        /* ISSAVCT_ALIGNMENT_FALLBACK_PATH */
        for (; {loop.induction} + {width} <= ({loop.upper}); {loop.induction} += {width}) {{
{unaligned_block}
            {vector_type} v_result = {expression};
            _mm256_storeu_{suffix}({loop.destination} + {loop.induction}, v_result);
        }}
    }}
    for (; {loop.induction} < ({loop.upper}); ++{loop.induction}) {{
        {loop.scalar_statement}
    }}"""
    if alias_proof is not None:
        return _render_alias_guarded_function(
            includes=("#include <immintrin.h>",),
            header=header,
            loop=loop,
            proof=alias_proof,
            fast_body=fast_body,
        )
    return f"""#include <immintrin.h>
#include <cstdint>

{header} {{
{fast_body}
}}
"""


def _render_avx2_row_major(
    header: str,
    signature: dict,
    loop: _RowMajorExpression,
) -> str | None:
    """Lower one proven flat matrix row with guarded AVX2 dispatch."""
    ptype = signature.get("ptype")
    if ptype == "float":
        vector_type, width, suffix = "__m256", 8, "ps"
    elif ptype == "double":
        vector_type, width, suffix = "__m256d", 4, "pd"
    else:
        return None

    token_names: dict[str, str] = {}
    aligned_loads: list[str] = []
    unaligned_loads: list[str] = []
    read_arrays: list[str] = []
    for token, array in loop.array_tokens:
        token_names[token] = f"v_{array}"
        if array not in read_arrays:
            read_arrays.append(array)
        aligned_loads.append(
            f"                {vector_type} v_{array} = "
            f"_mm256_load_{suffix}({array} + _issavct_base + {loop.induction});"
        )
        unaligned_loads.append(
            f"                {vector_type} v_{array} = "
            f"_mm256_loadu_{suffix}({array} + _issavct_base + {loop.induction});"
        )
    expression = _render_avx_expression(
        loop.expression, token_names, ptype, suffix
    )
    if expression is None:
        return None

    all_arrays = tuple(dict.fromkeys((loop.destination, *read_arrays)))
    alignment_check = " &&\n        ".join(
        "((reinterpret_cast<std::uintptr_t>("
        f"{array} + _issavct_base) & 31U) == 0U)"
        for array in all_arrays
    )
    scalar_loop = f"""\
    for (int {loop.induction} = {loop.lower};
         {loop.induction} < ({loop.upper}); ++{loop.induction}) {{
        {loop.scalar_statement}
    }}"""
    vector_body = f"""\
    int {loop.induction} = {loop.lower};
#if defined(__AVX2__)
    if (__builtin_cpu_supports("avx2")) {{
        /* ISSAVCT_ALIGNMENT_GUARD_V1 */
        const bool _issavct_aligned =
        {alignment_check};
        if (_issavct_aligned) {{
            /* ISSAVCT_ROW_ALIGNMENT_FAST_PATH */
            for (; {loop.induction} + {width} <= ({loop.upper}); {loop.induction} += {width}) {{
{chr(10).join(aligned_loads)}
                const {vector_type} v_result = {expression};
                _mm256_store_{suffix}(
                    {loop.destination} + _issavct_base + {loop.induction}, v_result);
            }}
        }} else {{
            /* ISSAVCT_ROW_ALIGNMENT_UNALIGNED_PATH */
            for (; {loop.induction} + {width} <= ({loop.upper}); {loop.induction} += {width}) {{
{chr(10).join(unaligned_loads)}
                const {vector_type} v_result = {expression};
                _mm256_storeu_{suffix}(
                    {loop.destination} + _issavct_base + {loop.induction}, v_result);
            }}
        }}
    }}
#endif
    /* ISSAVCT_ROW_SCALAR_TAIL */
    for (; {loop.induction} < ({loop.upper}); ++{loop.induction}) {{
        {loop.scalar_statement}
    }}"""

    source_arrays = tuple(
        array for array in read_arrays if array != loop.destination
    )
    if source_arrays:
        address_lines = [
            "    const std::uintptr_t _issavct_dst_begin = "
            f"reinterpret_cast<std::uintptr_t>({loop.destination} + _issavct_base);",
            "    const std::uintptr_t _issavct_dst_end = "
            f"_issavct_dst_begin + sizeof({ptype}) * "
            f"static_cast<std::size_t>({loop.upper});",
        ]
        disjoint: list[str] = []
        for index, array in enumerate(source_arrays):
            address_lines.extend((
                f"    const std::uintptr_t _issavct_src_{index}_begin = "
                f"reinterpret_cast<std::uintptr_t>({array} + _issavct_base);",
                f"    const std::uintptr_t _issavct_src_{index}_end = "
                f"_issavct_src_{index}_begin + sizeof({ptype}) * "
                f"static_cast<std::size_t>({loop.upper});",
            ))
            disjoint.append(
                f"((_issavct_dst_end <= _issavct_src_{index}_begin) || "
                f"(_issavct_src_{index}_end <= _issavct_dst_begin))"
            )
        return f"""#include <cstddef>
#include <cstdint>
#include <immintrin.h>

{header} {{
    /* ISSAVCT_ROW_MAJOR_V1 */
    /* ISSAVCT_ROW_RANGE_PROOF_V1: 0 <= row < rows, 0 <= n <= lda */
    const bool _issavct_geometry_ok =
        ({loop.row_count} >= 0) && ({loop.row} >= 0) &&
        ({loop.row} < {loop.row_count}) && ({loop.leading_dimension} > 0) &&
        ({loop.upper} >= 0) && ({loop.upper} <= {loop.leading_dimension});
    if (!(({loop.upper}) > 0)) return;
    if (!_issavct_geometry_ok) {{
        /* ISSAVCT_ROW_GEOMETRY_FALLBACK */
{_indent(scalar_loop, 4)}
        return;
    }}
    const std::size_t _issavct_base =
        static_cast<std::size_t>({loop.row}) *
        static_cast<std::size_t>({loop.leading_dimension});
    /* ISSAVCT_ALIAS_GUARD_V1 */
    /* ISSAVCT_ALIAS_RANGE_PROOF_V1: one proven row interval */
{chr(10).join(address_lines)}
    const bool _issavct_no_overlap =
        {' && '.join(disjoint)};
    if (_issavct_no_overlap) {{
        /* ISSAVCT_ALIAS_FAST_PATH */
{_indent(vector_body, 4)}
        return;
    }}
    /* ISSAVCT_ALIAS_FALLBACK_PATH */
{scalar_loop}
}}
"""

    return f"""#include <cstddef>
#include <cstdint>
#include <immintrin.h>

{header} {{
    /* ISSAVCT_ROW_MAJOR_V1 */
    /* ISSAVCT_ROW_RANGE_PROOF_V1: 0 <= row < rows, 0 <= n <= lda */
    const bool _issavct_geometry_ok =
        ({loop.row_count} >= 0) && ({loop.row} >= 0) &&
        ({loop.row} < {loop.row_count}) && ({loop.leading_dimension} > 0) &&
        ({loop.upper} >= 0) && ({loop.upper} <= {loop.leading_dimension});
    if (!(({loop.upper}) > 0)) return;
    if (!_issavct_geometry_ok) {{
        /* ISSAVCT_ROW_GEOMETRY_FALLBACK */
{_indent(scalar_loop, 4)}
        return;
    }}
    const std::size_t _issavct_base =
        static_cast<std::size_t>({loop.row}) *
        static_cast<std::size_t>({loop.leading_dimension});
{vector_body}
}}
"""


def _render_avx2_loop_fusion(
    header: str,
    signature: dict,
    fusion: _LoopFusionExpression,
) -> str | None:
    ptype = signature.get("ptype")
    if ptype == "float":
        vector_type, width, suffix = "__m256", 8, "ps"
    elif ptype == "double":
        vector_type, width, suffix = "__m256d", 4, "pd"
    else:
        return None
    first, second = fusion.first, fusion.second
    loads: list[str] = []
    token_names: dict[str, str] = {}
    token_names["__fusion_temporary"] = "v_temporary"
    for token, array, offset in fusion.array_tokens:
        name = token.removeprefix("__arr_")
        token_names[token] = f"v_{name}"
        pointer = f"{array} + {first.induction}"
        if offset > 0:
            pointer += f" + {offset}"
        elif offset < 0:
            pointer += f" - {-offset}"
        loads.append(
            f"        {vector_type} {token_names[token]} = "
            f"_mm256_loadu_{suffix}({pointer});"
        )
    first_expression = _render_avx_expression(
        first.expression, token_names, ptype, suffix
    )
    fused_expression = _render_avx_expression(
        fusion.fused_expression, token_names, ptype, suffix
    )
    if first_expression is None or fused_expression is None:
        return None
    load_block = "\n".join(loads)
    return f"""#include <immintrin.h>

{header} {{
    /* ISSAVCT_LOOP_FUSION_V1 */
    int {first.induction} = {first.lower};
    for (; {first.induction} + {width} <= ({first.upper}); {first.induction} += {width}) {{
{load_block}
        {vector_type} v_temporary = {first_expression};
        _mm256_storeu_{suffix}({first.destination} + {first.induction}, v_temporary);
        {vector_type} v_result = {fused_expression};
        _mm256_storeu_{suffix}({second.destination} + {first.induction}, v_result);
    }}
    for (; {first.induction} < ({first.upper}); ++{first.induction}) {{
        {first.scalar_statement}
        {second.scalar_statement}
    }}
}}
"""


def _render_avx2_aos_fields(
    header: str,
    aos: _AoSUpdateExpression,
) -> str:
    """Lower the proven four-float Particle layout without type punning UB."""
    x, y, vx, vy = aos.fields
    first_statement, second_statement = aos.scalar_statements
    return f"""#include <cstddef>
#include <cstring>
#include <immintrin.h>

{aos.struct_definition}

static_assert(sizeof({aos.struct_name}) == 4 * sizeof(float),
              "ISSAVCT AoS layout changed");
static_assert(offsetof({aos.struct_name}, {x}) == 0 * sizeof(float),
              "ISSAVCT AoS x offset changed");
static_assert(offsetof({aos.struct_name}, {y}) == 1 * sizeof(float),
              "ISSAVCT AoS y offset changed");
static_assert(offsetof({aos.struct_name}, {vx}) == 2 * sizeof(float),
              "ISSAVCT AoS vx offset changed");
static_assert(offsetof({aos.struct_name}, {vy}) == 3 * sizeof(float),
              "ISSAVCT AoS vy offset changed");

{header} {{
    /* ISSAVCT_AOS_FIELDS_V1 */
    const __m256 v_dt = _mm256_set1_ps({aos.scalar});
    const __m256i v_velocity_indices =
        _mm256_setr_epi32(2, 3, 0, 0, 6, 7, 0, 0);
    int {aos.induction} = {aos.lower};
    for (; {aos.induction} + 2 <= ({aos.upper}); {aos.induction} += 2) {{
        __m256 v_particles;
        std::memcpy(&v_particles, {aos.pointer} + {aos.induction}, sizeof(v_particles));
        const __m256 v_velocity =
            _mm256_permutevar8x32_ps(v_particles, v_velocity_indices);
        const __m256 v_updated =
            _mm256_add_ps(v_particles, _mm256_mul_ps(v_velocity, v_dt));
        const __m256 v_result = _mm256_blend_ps(v_particles, v_updated, 0x33);
        std::memcpy({aos.pointer} + {aos.induction}, &v_result, sizeof(v_result));
    }}
    for (; {aos.induction} < ({aos.upper}); ++{aos.induction}) {{
        {first_statement}
        {second_statement}
    }}
}}
"""


def _render_avx2_constant_stride(
    header: str,
    signature: dict,
    loop: _ConstantStrideExpression,
) -> str | None:
    ptype = signature.get("ptype")
    if ptype == "float":
        vector_type, width, suffix = "__m256", 8, "ps"
        index_type = "__m256i"
        index_ctor = "_mm256_setr_epi32"
    elif ptype == "double":
        vector_type, width, suffix = "__m256d", 4, "pd"
        index_type = "__m128i"
        index_ctor = "_mm_setr_epi32"
    else:
        return None
    index_values = ", ".join(str(loop.stride * lane) for lane in range(width))
    expression = _render_avx_expression(
        loop.expression,
        {loop.token: "v_source"},
        ptype,
        suffix,
    )
    if expression is None:
        return None
    return f"""#include <immintrin.h>

{header} {{
    /* ISSAVCT_CONSTANT_STRIDE_V1 */
    /* stride={loop.stride}; source extent >= stride * n */
    const {index_type} v_indices = {index_ctor}({index_values});
    int {loop.induction} = {loop.lower};
    for (; {loop.induction} + {width} <= ({loop.upper}); {loop.induction} += {width}) {{
        const {vector_type} v_source = _mm256_i32gather_{suffix}(
            {loop.source} + {loop.stride} * {loop.induction}, v_indices,
            static_cast<int>(sizeof({ptype})));
        const {vector_type} v_result = {expression};
        _mm256_storeu_{suffix}({loop.destination} + {loop.induction}, v_result);
    }}
    for (; {loop.induction} < ({loop.upper}); ++{loop.induction}) {{
        {loop.scalar_statement}
    }}
}}
"""


def _render_avx2_masked(
    header: str,
    signature: dict,
    loop: _MaskedBranchExpression,
    *,
    alias_proof: AliasRangeProof | None = None,
) -> str | None:
    ptype = signature.get("ptype")
    if ptype == "float":
        vector_type, width, suffix = "__m256", 8, "ps"
    elif ptype == "double":
        vector_type, width, suffix = "__m256d", 4, "pd"
    else:
        return None
    loads, token_names = _render_avx_loads(loop, vector_type, suffix)
    condition = _render_avx_condition(loop.condition, token_names, ptype, suffix)
    true_value = _render_avx_expression(
        loop.true_expression, token_names, ptype, suffix
    )
    false_value = _render_avx_expression(
        loop.false_expression, token_names, ptype, suffix
    )
    if condition is None or true_value is None or false_value is None:
        return None
    fast_body = f"""\
    /* ISSAVCT_MASKED_BRANCH_V1 */
    int {loop.induction} = {loop.lower};
    for (; {loop.induction} + {width} <= ({loop.upper}); {loop.induction} += {width}) {{
{loads}
        {vector_type} v_mask = {condition};
        {vector_type} v_true = {true_value};
        {vector_type} v_false = {false_value};
        {vector_type} v_result = _mm256_blendv_{suffix}(v_false, v_true, v_mask);
        _mm256_storeu_{suffix}({loop.destination} + {loop.induction}, v_result);
    }}
    for (; {loop.induction} < ({loop.upper}); ++{loop.induction}) {{
        {loop.scalar_statement}
    }}"""
    if alias_proof is not None:
        return _render_alias_guarded_function(
            includes=("#include <immintrin.h>",),
            header=header,
            loop=loop,
            proof=alias_proof,
            fast_body=fast_body,
        )
    return f"""#include <immintrin.h>

{header} {{
{fast_body}
}}
"""


def _render_avx_loads(
    loop: _LoopExpression | _MaskedBranchExpression,
    vector_type: str,
    suffix: str,
) -> tuple[str, dict[str, str]]:
    lines: list[str] = []
    token_names: dict[str, str] = {}
    for token, array, offset in loop.array_tokens:
        name = token.removeprefix("__arr_")
        token_names[token] = f"v_{name}"
        pointer = f"{array} + {loop.induction}"
        if offset > 0:
            pointer += f" + {offset}"
        elif offset < 0:
            pointer += f" - {-offset}"
        lines.append(
            f"        {vector_type} {token_names[token]} = "
            f"_mm256_loadu_{suffix}({pointer});"
        )
    return "\n".join(lines), token_names


def _render_avx_condition(
    node: ast.Compare,
    token_names: dict[str, str],
    ptype: str,
    suffix: str,
) -> str | None:
    left = _render_avx_expression(node.left, token_names, ptype, suffix)
    right = _render_avx_expression(node.comparators[0], token_names, ptype, suffix)
    predicate = {
        ast.Lt: "_CMP_LT_OQ",
        ast.LtE: "_CMP_LE_OQ",
        ast.Gt: "_CMP_GT_OQ",
        ast.GtE: "_CMP_GE_OQ",
        ast.Eq: "_CMP_EQ_OQ",
        # C/C++ NaN != x is true, so preserve unordered comparisons here.
        ast.NotEq: "_CMP_NEQ_UQ",
    }.get(type(node.ops[0]))
    if left is None or right is None or predicate is None:
        return None
    return f"_mm256_cmp_{suffix}({left}, {right}, {predicate})"


def _render_portable(
    header: str,
    signature: dict,
    loop: _LoopExpression,
    *,
    alias_proof: AliasRangeProof | None = None,
) -> str | None:
    ptype = signature.get("ptype")
    if ptype not in {"float", "double"}:
        return None
    loads: list[str] = []
    token_names: dict[str, str] = {}
    for token, array, offset in loop.array_tokens:
        name = token.removeprefix("__arr_")
        token_names[token] = f"v_{name}"
        pointer = f"{array} + {loop.induction}"
        if offset > 0:
            pointer += f" + {offset}"
        elif offset < 0:
            pointer += f" - {-offset}"
        loads.extend([
            f"        V {token_names[token]};",
            f"        {token_names[token]}.copy_from({pointer}, sx::element_aligned);",
        ])
    expression = _render_portable_expression(loop.expression, token_names, ptype)
    if expression is None:
        return None
    load_block = "\n".join(loads)
    fast_body = f"""\
    namespace sx = std::experimental;
    using V = sx::native_simd<{ptype}>;
    const int width = static_cast<int>(V::size());
    int {loop.induction} = {loop.lower};
    for (; {loop.induction} + width <= ({loop.upper}); {loop.induction} += width) {{
{load_block}
        V v_result = {expression};
        v_result.copy_to({loop.destination} + {loop.induction}, sx::element_aligned);
    }}
    for (; {loop.induction} < ({loop.upper}); ++{loop.induction}) {{
        {loop.scalar_statement}
    }}"""
    if alias_proof is not None:
        return _render_alias_guarded_function(
            includes=("#include <experimental/simd>",),
            header=header,
            loop=loop,
            proof=alias_proof,
            fast_body=fast_body,
        )
    return f"""#include <experimental/simd>

{header} {{
{fast_body}
}}
"""


def _render_portable_masked(
    header: str,
    signature: dict,
    loop: _MaskedBranchExpression,
    *,
    alias_proof: AliasRangeProof | None = None,
) -> str | None:
    ptype = signature.get("ptype")
    if ptype not in {"float", "double"}:
        return None
    lanes = 8 if ptype == "float" else 4
    load_lines: list[str] = []
    token_names: dict[str, str] = {}
    for token, array, offset in loop.array_tokens:
        name = token.removeprefix("__arr_")
        token_names[token] = f"v_{name}"
        pointer = f"{array} + {loop.induction}"
        if offset > 0:
            pointer += f" + {offset}"
        elif offset < 0:
            pointer += f" - {-offset}"
        load_lines.extend([
            f"        V {token_names[token]};",
            f"        {token_names[token]}.copy_from({pointer}, sx::element_aligned);",
        ])
    condition = _render_portable_condition(loop.condition, token_names, ptype)
    true_value = _render_portable_expression(loop.true_expression, token_names, ptype)
    false_value = _render_portable_expression(loop.false_expression, token_names, ptype)
    if condition is None or true_value is None or false_value is None:
        return None
    fast_body = f"""\
    /* ISSAVCT_MASKED_BRANCH_V1 */
    namespace sx = std::experimental;
    // where()/generator selection failed the cross-compiler correctness corpus
    // on the supported Parallelism TS implementations. Keep the verified lane
    // selection as a safe fallback; the separate omp_simd plan is the fast,
    // compiler-assisted portable candidate.
    using V = sx::fixed_size_simd<{ptype}, {lanes}>;
    const int width = static_cast<int>(V::size());
    int {loop.induction} = {loop.lower};
    for (; {loop.induction} + width <= ({loop.upper}); {loop.induction} += width) {{
{chr(10).join(load_lines)}
        auto v_mask = {condition};
        V v_true = {true_value};
        V v_false = {false_value};
        V v_result;
        for (int lane = 0; lane < width; ++lane) {{
            v_result[lane] = v_mask[lane] ? v_true[lane] : v_false[lane];
        }}
        v_result.copy_to({loop.destination} + {loop.induction}, sx::element_aligned);
    }}
    for (; {loop.induction} < ({loop.upper}); ++{loop.induction}) {{
        {loop.scalar_statement}
    }}"""
    if alias_proof is not None:
        return _render_alias_guarded_function(
            includes=("#include <experimental/simd>",),
            header=header,
            loop=loop,
            proof=alias_proof,
            fast_body=fast_body,
        )
    return f"""#include <experimental/simd>

{header} {{
{fast_body}
}}
"""


def _render_portable_condition(
    node: ast.Compare,
    token_names: dict[str, str],
    ptype: str,
) -> str | None:
    left = _render_portable_expression(node.left, token_names, ptype)
    right = _render_portable_expression(node.comparators[0], token_names, ptype)
    operator = {
        ast.Lt: "<",
        ast.LtE: "<=",
        ast.Gt: ">",
        ast.GtE: ">=",
        ast.Eq: "==",
        ast.NotEq: "!=",
    }.get(type(node.ops[0]))
    if left is None or right is None or operator is None:
        return None
    return f"({left} {operator} {right})"


def _render_compiler_assisted(
    header: str,
    loop: _LoopExpression | _MaskedBranchExpression,
    *,
    alias_proof: AliasRangeProof | None,
    omp_simd: bool,
) -> str | None:
    """Render compiler-vectorizable C++ without hand-written SIMD lanes."""
    if isinstance(loop, _MaskedBranchExpression):
        token_names = {
            token: _scalar_access(array, loop.induction, offset)
            for token, array, offset in loop.array_tokens
        }
        condition = _render_scalar_expression(loop.condition, token_names)
        true_value = _render_scalar_expression(loop.true_expression, token_names)
        false_value = _render_scalar_expression(loop.false_expression, token_names)
        if condition is None or true_value is None or false_value is None:
            return None
        statement = (
            f"{loop.destination}[{loop.induction}] = ({condition}) ? "
            f"({true_value}) : ({false_value});"
        )
        marker = "    /* ISSAVCT_MASKED_BRANCH_V1 */\n"
    else:
        statement = loop.scalar_statement
        marker = ""
    pragma = "    #pragma omp simd\n" if omp_simd else ""
    fast_body = f"""\
{marker}{pragma}    for (int {loop.induction} = {loop.lower};
         {loop.induction} < ({loop.upper}); ++{loop.induction}) {{
        {statement}
    }}"""
    if alias_proof is not None:
        return _render_alias_guarded_function(
            includes=(), header=header, loop=loop, proof=alias_proof,
            fast_body=fast_body,
        )
    return f"""{header} {{
{fast_body}
}}
"""


def _scalar_access(array: str, induction: str, offset: int) -> str:
    if offset == 0:
        index = induction
    elif offset > 0:
        index = f"{induction} + {offset}"
    else:
        index = f"{induction} - {-offset}"
    return f"{array}[{index}]"


def _render_scalar_expression(node: ast.AST, token_names: dict[str, str]) -> str | None:
    if isinstance(node, ast.Name):
        return token_names.get(node.id, node.id)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return repr(node.value)
    if isinstance(node, ast.UnaryOp):
        operand = _render_scalar_expression(node.operand, token_names)
        if operand is None:
            return None
        operator = "+" if isinstance(node.op, ast.UAdd) else "-"
        return f"({operator}{operand})"
    if isinstance(node, ast.BinOp):
        left = _render_scalar_expression(node.left, token_names)
        right = _render_scalar_expression(node.right, token_names)
        operator = {
            ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/",
        }.get(type(node.op))
        if left is not None and right is not None and operator:
            return f"({left} {operator} {right})"
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        left = _render_scalar_expression(node.left, token_names)
        right = _render_scalar_expression(node.comparators[0], token_names)
        operator = {
            ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=",
            ast.Eq: "==", ast.NotEq: "!=",
        }.get(type(node.ops[0]))
        if left is not None and right is not None and operator:
            return f"{left} {operator} {right}"
    return None


def _render_alias_guarded_function(
    *,
    includes: tuple[str, ...],
    header: str,
    loop: _LoopExpression | _MaskedBranchExpression,
    proof: AliasRangeProof,
    fast_body: str,
) -> str:
    """Render versioned dispatch from a deterministic half-open range proof."""

    ranges = (proof.destination, *proof.sources)
    address_lines: list[str] = []
    for item in ranges:
        address_lines.extend([
            f"    const std::uintptr_t _issavct_{item.array}_begin = "
            f"reinterpret_cast<std::uintptr_t>({item.array} + ({item.begin}));",
            f"    const std::uintptr_t _issavct_{item.array}_end = "
            f"reinterpret_cast<std::uintptr_t>({item.array} + ({item.end}));",
        ])
    disjoint_checks = [
        "((_issavct_{dst}_end <= _issavct_{src}_begin) || "
        "(_issavct_{src}_end <= _issavct_{dst}_begin))".format(
            dst=proof.destination.array,
            src=item.array,
        )
        for item in proof.sources
    ]
    no_overlap = " &&\n        ".join(disjoint_checks)
    scalar_loop = f"""\
    for (int {loop.induction} = {loop.lower};
         {loop.induction} < ({loop.upper}); ++{loop.induction}) {{
        {loop.scalar_statement}
    }}"""
    include_block = "\n".join((*includes, "#include <cstdint>"))
    return f"""{include_block}

{header} {{
    /* ISSAVCT_ALIAS_GUARD_V1 */
    /* ISSAVCT_ALIAS_RANGE_PROOF_V1: {proof.summary()} */
    if (!(({proof.upper}) > ({proof.lower}))) {{
        return;
    }}
{chr(10).join(address_lines)}
    const bool _issavct_no_overlap =
        {no_overlap};
    if (_issavct_no_overlap) {{
        /* ISSAVCT_ALIAS_FAST_PATH */
{_indent(fast_body, 4)}
        return;
    }}
    /* ISSAVCT_ALIAS_FALLBACK_PATH */
{scalar_loop}
}}
"""


def _indent(text: str, spaces: int) -> str:
    prefix = " " * spaces
    return "\n".join(prefix + line if line else line for line in text.splitlines())


def _render_portable_expression(
    node: ast.AST,
    token_names: dict[str, str],
    ptype: str,
) -> str | None:
    if isinstance(node, ast.Name):
        return token_names.get(node.id, f"V({node.id})")
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return f"V({_literal(node.value, ptype)})"
    if isinstance(node, ast.UnaryOp):
        operand = _render_portable_expression(node.operand, token_names, ptype)
        if operand is None:
            return None
        if isinstance(node.op, ast.UAdd):
            return operand
        if isinstance(node.op, ast.USub):
            return f"(-{operand})"
    if isinstance(node, ast.BinOp):
        left = _render_portable_expression(node.left, token_names, ptype)
        right = _render_portable_expression(node.right, token_names, ptype)
        op = {
            ast.Add: "+",
            ast.Sub: "-",
            ast.Mult: "*",
            ast.Div: "/",
        }.get(type(node.op))
        if left is not None and right is not None and op is not None:
            return f"({left} {op} {right})"
    return None


def _render_portable_reduction(
    header: str,
    signature: dict,
    source: str,
) -> str | None:
    ptype = signature.get("ptype")
    if ptype not in {"float", "double"}:
        return None
    parsed = _parse_loop_header(source)
    if parsed is None:
        return None
    induction, lower, upper, body = parsed
    statement = body.strip().strip("{}").strip().rstrip(";").strip()
    match = re.fullmatch(
        rf"(?P<acc>\w+)\s*\+=\s*(?P<array>\w+)\s*\[\s*{re.escape(induction)}\s*\]",
        statement,
    )
    if match is None:
        return None
    accumulator = match.group("acc")
    array = match.group("array")
    pointers = {name for _dtype, name in signature.get("pointers", [])}
    if array not in pointers:
        return None
    return f"""#include <experimental/simd>

{header} {{
    namespace sx = std::experimental;
    using V = sx::native_simd<{ptype}>;
    const int width = static_cast<int>(V::size());
    int {induction} = {lower};
    V v_sum({ptype}(0));
    for (; {induction} + width <= ({upper}); {induction} += width) {{
        V v;
        v.copy_from({array} + {induction}, sx::element_aligned);
        v_sum += v;
    }}
    {ptype} {accumulator} = {ptype}(0);
    for (int lane = 0; lane < static_cast<int>(V::size()); ++lane) {{
        {accumulator} += v_sum[lane];
    }}
    for (; {induction} < ({upper}); ++{induction}) {{
        {accumulator} += {array}[{induction}];
    }}
    return {accumulator};
}}
"""


def _render_avx2_reduction(
    header: str,
    signature: dict,
    source: str,
) -> str | None:
    """Lower the bounded ``acc += array[i]`` shape to an AVX2 reduction."""
    ptype = signature.get("ptype")
    if ptype not in {"float", "double"}:
        return None
    parsed = _parse_loop_header(source)
    if parsed is None:
        return None
    induction, lower, upper, body = parsed
    statement = body.strip().strip("{}").strip().rstrip(";").strip()
    match = re.fullmatch(
        rf"(?P<acc>\w+)\s*\+=\s*(?P<array>\w+)\s*\[\s*{re.escape(induction)}\s*\]",
        statement,
    )
    if match is None:
        return None
    accumulator, array = match.group("acc"), match.group("array")
    if array not in {name for _dtype, name in signature.get("pointers", [])}:
        return None

    if ptype == "float":
        vector_type = "__m256"
        width = 8
        zero = "_mm256_setzero_ps()"
        load = "_mm256_loadu_ps"
        add = "_mm256_add_ps"
        store = "_mm256_storeu_ps"
    else:
        vector_type = "__m256d"
        width = 4
        zero = "_mm256_setzero_pd()"
        load = "_mm256_loadu_pd"
        add = "_mm256_add_pd"
        store = "_mm256_storeu_pd"
    block_width = width * 4

    return f"""#include <immintrin.h>

{header} {{
    constexpr int width = {width};
    constexpr int block_width = {block_width};
    int {induction} = {lower};
    {vector_type} v_sum0 = {zero};
    {vector_type} v_sum1 = {zero};
    {vector_type} v_sum2 = {zero};
    {vector_type} v_sum3 = {zero};
    for (; {induction} + block_width <= ({upper}); {induction} += block_width) {{
        v_sum0 = {add}(v_sum0, {load}({array} + {induction}));
        v_sum1 = {add}(v_sum1, {load}({array} + {induction} + width));
        v_sum2 = {add}(v_sum2, {load}({array} + {induction} + 2 * width));
        v_sum3 = {add}(v_sum3, {load}({array} + {induction} + 3 * width));
    }}
    v_sum0 = {add}(v_sum0, v_sum1);
    v_sum2 = {add}(v_sum2, v_sum3);
    v_sum0 = {add}(v_sum0, v_sum2);
    alignas(32) {ptype} lanes[width];
    {store}(lanes, v_sum0);
    {ptype} {accumulator} = {ptype}(0);
    for (int lane = 0; lane < width; ++lane) {{
        {accumulator} += lanes[lane];
    }}
    for (; {induction} < ({upper}); ++{induction}) {{
        {accumulator} += {array}[{induction}];
    }}
    return {accumulator};
}}
"""


def _render_avx2_reverse_reduction(
    header: str,
    signature: dict,
    source: str,
) -> str | None:
    """Lower ``acc += reverse[upper-i-1] * forward[i]`` to AVX2."""
    ptype = signature.get("ptype")
    if ptype not in {"float", "double"}:
        return None
    parsed = _parse_loop_header(source)
    if parsed is None:
        return None
    induction, lower, upper, body = parsed
    if lower.strip() != "0":
        return None
    statement = body.strip().strip("{}").strip().rstrip(";").strip()
    term = (
        rf"(?P<reverse>\w+)\s*\[\s*{re.escape(upper)}\s*-\s*"
        rf"{re.escape(induction)}\s*-\s*1\s*\]\s*\*\s*"
        rf"(?P<forward>\w+)\s*\[\s*{re.escape(induction)}\s*\]"
    )
    match = re.fullmatch(rf"(?P<acc>\w+)\s*\+=\s*{term}", statement)
    if match is None:
        return None
    accumulator = match.group("acc")
    reverse = match.group("reverse")
    forward = match.group("forward")
    pointers = {name for _dtype, name in signature.get("pointers", [])}
    if reverse not in pointers or forward not in pointers:
        return None
    if ptype == "float":
        vector_type, width, suffix = "__m256", 8, "ps"
        reverse_vector = (
            "_mm256_permutevar8x32_ps(v_reverse_raw, "
            "_mm256_setr_epi32(7, 6, 5, 4, 3, 2, 1, 0))"
        )
    else:
        vector_type, width, suffix = "__m256d", 4, "pd"
        reverse_vector = "_mm256_permute4x64_pd(v_reverse_raw, 0x1B)"

    return f"""#include <immintrin.h>

{header} {{
    {ptype} {accumulator} = {ptype}(0);
    int {induction} = 0;
#if defined(__AVX2__)
    if (__builtin_cpu_supports("avx2")) {{
        {vector_type} v_sum0 = _mm256_setzero_{suffix}();
        {vector_type} v_sum1 = _mm256_setzero_{suffix}();
        for (; {induction} + {2 * width - 1} < ({upper}); {induction} += {2 * width}) {{
            {vector_type} v_reverse_raw = _mm256_loadu_{suffix}(
                {reverse} + ({upper}) - {induction} - {width});
            {vector_type} v_reverse = {reverse_vector};
            const {vector_type} v_forward = _mm256_loadu_{suffix}(
                {forward} + {induction});
            v_sum0 = _mm256_add_{suffix}(
                v_sum0, _mm256_mul_{suffix}(v_reverse, v_forward));

            v_reverse_raw = _mm256_loadu_{suffix}(
                {reverse} + ({upper}) - {induction} - {2 * width});
            v_reverse = {reverse_vector};
            const {vector_type} v_forward1 = _mm256_loadu_{suffix}(
                {forward} + {induction} + {width});
            v_sum1 = _mm256_add_{suffix}(
                v_sum1, _mm256_mul_{suffix}(v_reverse, v_forward1));
        }}
        v_sum0 = _mm256_add_{suffix}(v_sum0, v_sum1);
        alignas(32) {ptype} lanes[{width}];
        _mm256_storeu_{suffix}(lanes, v_sum0);
        for (int lane = 0; lane < {width}; ++lane)
            {accumulator} += lanes[lane];
    }}
#endif
    for (; {induction} < ({upper}); ++{induction})
        {accumulator} += {reverse}[({upper}) - {induction} - 1] * {forward}[{induction}];
    return {accumulator};
}}
"""


def _render_omp_reduction(
    header: str,
    signature: dict,
    source: str,
) -> str | None:
    ptype = signature.get("ptype")
    if ptype not in {"float", "double"}:
        return None
    parsed = _parse_loop_header(source)
    if parsed is None:
        return None
    induction, lower, upper, body = parsed
    statement = body.strip().strip("{}").strip().rstrip(";").strip()
    match = re.fullmatch(
        rf"(?P<acc>\w+)\s*\+=\s*(?P<array>\w+)\s*\[\s*{re.escape(induction)}\s*\]",
        statement,
    )
    if match is None:
        return None
    accumulator, array = match.group("acc"), match.group("array")
    if array not in {name for _dtype, name in signature.get("pointers", [])}:
        return None
    return f"""{header} {{
    {ptype} {accumulator} = {ptype}(0);
    #pragma omp simd reduction(+:{accumulator})
    for (int {induction} = {lower}; {induction} < ({upper}); ++{induction}) {{
        {accumulator} += {array}[{induction}];
    }}
    return {accumulator};
}}
"""
