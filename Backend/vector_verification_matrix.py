"""Reproducible verification scenarios for generated SIMD candidates.

This file describes test inputs only; execution remains the responsibility of
CandidateVerifier and the benchmark runner.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Mapping

if TYPE_CHECKING:
    from .vectorization_ir import MemoryVectorPlan


class OverlapMode(str, Enum):
    NONE = "none"
    EXACT = "exact"
    FORWARD = "forward_overlap"
    BACKWARD = "backward_overlap"


class FloatingPointPolicy(str, Enum):
    EXACT = "exact"
    ULP = "ulp"
    RELATIVE = "relative"
    REDUCTION = "reduction"


@dataclass(frozen=True, slots=True)
class VerificationInputCase:
    case_id: str
    size: int
    alignment_offset: int
    overlap: OverlapMode
    special_values: tuple[str, ...] = ()
    leading_dimension: int | None = None
    stride: int = 1
    expected_path: str = "fast"
    overlap_distance: int = 1
    data_seed: int = 0


@dataclass(frozen=True, slots=True)
class CompilerVerificationConfig:
    compiler: str
    standard: str = "c++17"
    optimization: str = "-O3"
    sanitizers: tuple[str, ...] = ("address", "undefined")
    single_threaded: bool = True


@dataclass(frozen=True, slots=True)
class VerificationMatrix:
    inputs: tuple[VerificationInputCase, ...]
    compilers: tuple[CompilerVerificationConfig, ...]
    floating_point_policy: FloatingPointPolicy
    max_ulp: int | None = None
    relative_tolerance: float | None = None


def default_vector_verification_matrix(
    vector_width: int = 8,
    *,
    lower_bound: int = 0,
    floating_point_policy: FloatingPointPolicy = FloatingPointPolicy.ULP,
    max_ulp: int | None = 4,
    relative_tolerance: float | None = None,
) -> VerificationMatrix:
    sizes = tuple(dict.fromkeys((
        0, 1, max(1, vector_width - 1), vector_width,
        vector_width + 1, vector_width * 2 + 3,
    )))
    inputs = [
        VerificationInputCase(
            case_id=f"size_{size}_aligned", size=size,
            alignment_offset=0, overlap=OverlapMode.NONE,
            # Empty ranges legitimately execute neither side of an alias
            # dispatch; requiring the fast counter would reject correct code.
            expected_path="none" if size <= lower_bound else "fast",
        )
        for size in sizes
    ]
    inputs.extend((
        VerificationInputCase(
            "misaligned", vector_width * 2 + 1, 1, OverlapMode.NONE,
        ),
        VerificationInputCase(
            "alias_exact", vector_width * 2 + 1, 0, OverlapMode.EXACT,
            expected_path="fallback",
        ),
        VerificationInputCase(
            "alias_forward", vector_width * 2 + 1, 0, OverlapMode.FORWARD,
            expected_path="fallback",
        ),
        VerificationInputCase(
            "alias_backward", vector_width * 2 + 1, 0, OverlapMode.BACKWARD,
            expected_path="fallback",
        ),
        VerificationInputCase(
            "special_fp", vector_width + 3, 0, OverlapMode.NONE,
            special_values=("+0", "-0", "nan", "+inf", "-inf", "denormal"),
        ),
        VerificationInputCase(
            "leading_dimension", vector_width * 2 + 3, 0,
            OverlapMode.NONE, leading_dimension=vector_width + 3,
        ),
        VerificationInputCase(
            "constant_stride", vector_width * 2 + 3, 0,
            OverlapMode.NONE, stride=2,
        ),
    ))
    return VerificationMatrix(
        inputs=tuple(inputs),
        compilers=(
            CompilerVerificationConfig("gcc"),
            CompilerVerificationConfig("clang"),
        ),
        floating_point_policy=floating_point_policy,
        max_ulp=max_ulp,
        relative_tolerance=relative_tolerance,
    )


def verification_matrix_for_plan(plan: MemoryVectorPlan | None) -> VerificationMatrix:
    """Выбрать матрицу и FP-политику из семантики плана."""
    vector_width = plan.vector_width if plan and plan.vector_width else 8
    lower_bound = plan.lower_bound if plan is not None else 0
    if plan is not None and plan.family in {"reduction", "reverse_reduction"}:
        return default_vector_verification_matrix(
            vector_width,
            lower_bound=lower_bound,
            floating_point_policy=FloatingPointPolicy.REDUCTION,
            max_ulp=None,
            relative_tolerance=1e-8,
        )
    if plan is not None and plan.family in {"elementwise", "masked", "row_major"}:
        return default_vector_verification_matrix(
            vector_width,
            lower_bound=lower_bound,
            floating_point_policy=FloatingPointPolicy.EXACT,
            max_ulp=None,
        )
    if plan is not None and plan.family == "alignment_peeling":
        return default_vector_verification_matrix(
            vector_width,
            lower_bound=lower_bound,
            floating_point_policy=FloatingPointPolicy.ULP,
            max_ulp=4,
        )
    if plan is not None and plan.family == "fusion":
        return default_vector_verification_matrix(
            vector_width,
            lower_bound=lower_bound,
            floating_point_policy=FloatingPointPolicy.ULP,
            max_ulp=4,
        )
    if plan is not None and plan.family == "interleaved":
        return default_vector_verification_matrix(
            vector_width,
            lower_bound=lower_bound,
            floating_point_policy=FloatingPointPolicy.ULP,
            max_ulp=4,
        )
    if plan is not None and plan.family == "constant_stride":
        return default_vector_verification_matrix(
            vector_width,
            lower_bound=lower_bound,
            floating_point_policy=FloatingPointPolicy.ULP,
            max_ulp=4,
        )
    return default_vector_verification_matrix(
        vector_width, lower_bound=lower_bound
    )


def verification_matrix_to_dict(matrix: VerificationMatrix) -> dict[str, object]:
    """Сериализовать матрицу в безопасный JSON-совместимый контракт."""
    return {
        "inputs": [
            {
                "case_id": item.case_id,
                "size": item.size,
                "alignment_offset": item.alignment_offset,
                "overlap": item.overlap.value,
                "special_values": list(item.special_values),
                "leading_dimension": item.leading_dimension,
                "stride": item.stride,
                "expected_path": item.expected_path,
            }
            for item in matrix.inputs
        ],
        "compilers": [
            {
                "compiler": item.compiler,
                "standard": item.standard,
                "optimization": item.optimization,
                "sanitizers": list(item.sanitizers),
                "single_threaded": item.single_threaded,
            }
            for item in matrix.compilers
        ],
        "floating_point_policy": matrix.floating_point_policy.value,
        "max_ulp": matrix.max_ulp,
        "relative_tolerance": matrix.relative_tolerance,
    }


def verification_matrix_from_dict(payload: Mapping[str, object]) -> VerificationMatrix:
    """Разобрать и ограничить матрицу, полученную runner-ом через очередь."""
    raw_inputs = payload.get("inputs")
    raw_compilers = payload.get("compilers")
    if not isinstance(raw_inputs, list) or not 1 <= len(raw_inputs) <= 64:
        raise ValueError("verification matrix must contain 1..64 input cases")
    if not isinstance(raw_compilers, list) or not 1 <= len(raw_compilers) <= 4:
        raise ValueError("verification matrix must contain 1..4 compilers")

    inputs: list[VerificationInputCase] = []
    seen_ids: set[str] = set()
    for raw in raw_inputs:
        if not isinstance(raw, dict):
            raise ValueError("verification input case must be an object")
        case_id = str(raw.get("case_id", ""))
        if not case_id or len(case_id) > 80 or case_id in seen_ids:
            raise ValueError("verification case ids must be unique and non-empty")
        seen_ids.add(case_id)
        size = int(raw.get("size", -1))
        alignment_offset = int(raw.get("alignment_offset", -1))
        stride = int(raw.get("stride", 1))
        overlap_distance = int(raw.get("overlap_distance", 1))
        data_seed = int(raw.get("data_seed", 0))
        if not 1 <= overlap_distance <= 32 or not 0 <= data_seed <= 2147483647:
            raise ValueError("verification overlap distance or data seed is out of range")
        if not 0 <= size <= 10_000_000:
            raise ValueError("verification case size is out of range")
        if not 0 <= alignment_offset <= 4096:
            raise ValueError("verification alignment offset is out of range")
        if not -4096 <= stride <= 4096 or stride == 0:
            raise ValueError("verification stride is out of range")
        leading_dimension = raw.get("leading_dimension")
        if leading_dimension is not None:
            leading_dimension = int(leading_dimension)
            if not 1 <= leading_dimension <= 10_000_000:
                raise ValueError("verification leading dimension is out of range")
        special_values = raw.get("special_values", [])
        if not isinstance(special_values, list) or len(special_values) > 16:
            raise ValueError("verification special values are invalid")
        inputs.append(VerificationInputCase(
            case_id=case_id,
            size=size,
            alignment_offset=alignment_offset,
            overlap=OverlapMode(str(raw.get("overlap", "none"))),
            special_values=tuple(str(item) for item in special_values),
            leading_dimension=leading_dimension,
            stride=stride,
            expected_path=str(raw.get("expected_path", "fast")),
            overlap_distance=overlap_distance,
            data_seed=data_seed,
        ))

    compilers: list[CompilerVerificationConfig] = []
    for raw in raw_compilers:
        if not isinstance(raw, dict):
            raise ValueError("verification compiler config must be an object")
        compiler = str(raw.get("compiler", ""))
        if compiler not in {"gcc", "clang"}:
            raise ValueError("unsupported verification compiler")
        sanitizers = raw.get("sanitizers", [])
        if not isinstance(sanitizers, list):
            raise ValueError("verification sanitizers must be a list")
        sanitizer_values = tuple(str(item) for item in sanitizers)
        if any(item not in {"address", "undefined"} for item in sanitizer_values):
            raise ValueError("unsupported verification sanitizer")
        compilers.append(CompilerVerificationConfig(
            compiler=compiler,
            standard=str(raw.get("standard", "c++17")),
            optimization=str(raw.get("optimization", "-O3")),
            sanitizers=sanitizer_values,
            single_threaded=bool(raw.get("single_threaded", True)),
        ))

    max_ulp = payload.get("max_ulp")
    relative_tolerance = payload.get("relative_tolerance")
    return VerificationMatrix(
        inputs=tuple(inputs),
        compilers=tuple(compilers),
        floating_point_policy=FloatingPointPolicy(
            str(payload.get("floating_point_policy", "exact"))
        ),
        max_ulp=int(max_ulp) if max_ulp is not None else None,
        relative_tolerance=(
            float(relative_tolerance) if relative_tolerance is not None else None
        ),
    )
