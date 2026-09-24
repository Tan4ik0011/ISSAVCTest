"""Детерминированные дефекты для проверки силы trusted verifier-а."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class CandidateMutation(str, Enum):
    SKIP_SCALAR_TAIL = "skip_scalar_tail"
    FLIP_ARITHMETIC_SIGN = "flip_arithmetic_sign"
    REMOVE_ALIAS_FALLBACK = "remove_alias_fallback"
    OVERRUN_LOOP_BOUNDARY = "overrun_loop_boundary"
    ALIGNED_LOAD_WITHOUT_GUARD = "aligned_load_without_guard"


class SpecializedMutation(str, Enum):
    AOS_REMOVE_LAYOUT_PROOF = "aos_remove_layout_proof"
    AOS_SWAP_VELOCITY_FIELDS = "aos_swap_velocity_fields"
    CONSTANT_STRIDE_WRONG_INDICES = "constant_stride_wrong_indices"
    CONSTANT_STRIDE_WRONG_BASE = "constant_stride_wrong_base"


@dataclass(frozen=True, slots=True)
class MutatedCandidate:
    mutation: CandidateMutation | SpecializedMutation
    code: str
    expected_detector: str


class MutationNotApplicable(ValueError):
    """Кандидат не содержит конструкции, необходимой мутации."""


_EXPECTED_DETECTORS = {
    CandidateMutation.SKIP_SCALAR_TAIL: "remainder_or_correctness",
    CandidateMutation.FLIP_ARITHMETIC_SIGN: "correctness",
    CandidateMutation.REMOVE_ALIAS_FALLBACK: "alias_fallback_or_correctness",
    CandidateMutation.OVERRUN_LOOP_BOUNDARY: "bounds_or_sanitizer",
    CandidateMutation.ALIGNED_LOAD_WITHOUT_GUARD: "alignment_or_sanitizer",
}


def mutate_candidate(code: str, mutation: CandidateMutation) -> MutatedCandidate:
    """Применить ровно одну воспроизводимую мутацию или завершиться ошибкой."""
    changed = code
    if mutation is CandidateMutation.SKIP_SCALAR_TAIL:
        changed, count = re.subn(
            r"for\s*\(\s*;\s*(?P<iv>\w+)\s*<\s*(?P<upper>\([^;]+\))\s*;"
            r"\s*\+\+(?P=iv)\s*\)",
            lambda item: (
                f"for (; {item.group('iv')} + 1 < {item.group('upper')}; "
                f"++{item.group('iv')})"
            ),
            code,
            count=1,
        )
    elif mutation is CandidateMutation.OVERRUN_LOOP_BOUNDARY:
        changed, count = re.subn(
            r"for\s*\(\s*;\s*(?P<iv>\w+)\s*<\s*(?P<upper>\([^;]+\))\s*;"
            r"\s*\+\+(?P=iv)\s*\)",
            lambda item: (
                f"for (; {item.group('iv')} <= {item.group('upper')}; "
                f"++{item.group('iv')})"
            ),
            code,
            count=1,
        )
    elif mutation is CandidateMutation.FLIP_ARITHMETIC_SIGN:
        changed, count = re.subn(
            r"_mm256_add_(ps|pd)\b",
            lambda item: f"_mm256_sub_{item.group(1)}",
            code,
            count=1,
        )
    elif mutation is CandidateMutation.REMOVE_ALIAS_FALLBACK:
        changed, count = re.subn(
            r"(/\* ISSAVCT_ALIAS_FALLBACK_PATH \*/)\s*"
            r"for\s*\(\s*int\s+\w+\s*=.*?\n\s*\}",
            "/* ISSAVCT_ALIAS_FALLBACK_REMOVED_MUTATION */\n    return;",
            code,
            count=1,
            flags=re.DOTALL,
        )
    elif mutation is CandidateMutation.ALIGNED_LOAD_WITHOUT_GUARD:
        changed, count = re.subn(
            r"_mm256_loadu_(ps|pd)\b",
            lambda item: f"_mm256_load_{item.group(1)}",
            code,
        )
    else:  # pragma: no cover — Enum ограничивает публичный вход
        count = 0
    if count == 0 or changed == code:
        raise MutationNotApplicable(
            f"mutation {mutation.value} is not applicable to this candidate"
        )
    return MutatedCandidate(
        mutation=mutation,
        code=changed,
        expected_detector=_EXPECTED_DETECTORS[mutation],
    )


def required_mutation_suite(code: str) -> tuple[MutatedCandidate, ...]:
    """Построить обязательный набор из пяти независимых дефектов."""
    return tuple(mutate_candidate(code, mutation) for mutation in CandidateMutation)


def mutate_specialized_candidate(
    code: str,
    mutation: SpecializedMutation,
) -> MutatedCandidate:
    """Apply one contract-specific mutation for AoS or constant stride."""
    changed = code
    if mutation is SpecializedMutation.AOS_REMOVE_LAYOUT_PROOF:
        changed, count = re.subn(
            r"static_assert\([^;]+;\s*",
            "",
            code,
            count=5,
            flags=re.DOTALL,
        )
    elif mutation is SpecializedMutation.AOS_SWAP_VELOCITY_FIELDS:
        changed, count = re.subn(
            r"_mm256_setr_epi32\(2, 3, 0, 0, 6, 7, 0, 0\)",
            "_mm256_setr_epi32(3, 2, 0, 0, 7, 6, 0, 0)",
            code,
            count=1,
        )
    elif mutation is SpecializedMutation.CONSTANT_STRIDE_WRONG_INDICES:
        match = re.search(r"_mm(?:256)?_setr_epi32\(([^)]*)\)", code)
        count = 0
        if match is not None:
            values = [item.strip() for item in match.group(1).split(",")]
            if len(values) >= 2:
                values[-1] = values[-2]
                changed = code[:match.start()] + (
                    match.group(0).split("(", 1)[0]
                    + "(" + ", ".join(values) + ")"
                ) + code[match.end():]
                count = 1
    elif mutation is SpecializedMutation.CONSTANT_STRIDE_WRONG_BASE:
        marker = re.search(r"/\* stride=(2|4);", code)
        count = 0
        if marker is not None:
            stride = int(marker.group(1))
            wrong = 4 if stride == 2 else 2
            changed, count = re.subn(
                rf"(\w+)\s*\+\s*{stride}\s*\*\s*(\w+)(?=\s*,\s*v_indices)",
                rf"\1 + {wrong} * \2",
                code,
                count=1,
            )
    else:  # pragma: no cover
        count = 0
    if count == 0 or changed == code:
        raise MutationNotApplicable(
            f"mutation {mutation.value} is not applicable to this candidate"
        )
    return MutatedCandidate(
        mutation=mutation,
        code=changed,
        expected_detector=(
            "aos_contract" if mutation.value.startswith("aos_")
            else "constant_stride_contract"
        ),
    )


def specialized_mutation_suite(code: str) -> tuple[MutatedCandidate, ...]:
    """Return the relevant contract mutations plus tail and arithmetic faults."""
    if "ISSAVCT_AOS_FIELDS_V1" in code:
        specialized = (
            SpecializedMutation.AOS_REMOVE_LAYOUT_PROOF,
            SpecializedMutation.AOS_SWAP_VELOCITY_FIELDS,
        )
    elif "ISSAVCT_CONSTANT_STRIDE_V1" in code:
        specialized = (
            SpecializedMutation.CONSTANT_STRIDE_WRONG_INDICES,
            SpecializedMutation.CONSTANT_STRIDE_WRONG_BASE,
        )
    else:
        raise MutationNotApplicable("candidate has no specialized mutation contract")
    return (
        *(mutate_specialized_candidate(code, item) for item in specialized),
        mutate_candidate(code, CandidateMutation.SKIP_SCALAR_TAIL),
        mutate_candidate(code, CandidateMutation.FLIP_ARITHMETIC_SIGN),
    )
