"""Запуск mutation tests через те же static и runtime gates, что у кандидатов."""

from __future__ import annotations

from dataclasses import dataclass

from .candidate_mutations import (
    CandidateMutation,
    MutatedCandidate,
    SpecializedMutation,
    mutate_candidate,
    mutate_specialized_candidate,
    specialized_mutation_suite,
)
from .candidate_verifier import CandidateVerifier
from .llm_engine import LLMEngine
from .llm_plan import TrustedStrategy


@dataclass(frozen=True, slots=True)
class MutationTestResult:
    mutation: CandidateMutation | SpecializedMutation
    rejected: bool
    stage: str
    detail: str
    mutated_code: str


def verify_mutation(
    original: str,
    strategy: TrustedStrategy,
    mutation: CandidateMutation | SpecializedMutation,
    verifier: CandidateVerifier,
) -> MutationTestResult:
    """Проверить один дефект; инфраструктурная ошибка не считается успехом."""
    mutant: MutatedCandidate = (
        mutate_candidate(strategy.code, mutation)
        if isinstance(mutation, CandidateMutation)
        else mutate_specialized_candidate(strategy.code, mutation)
    )
    findings = [
        *LLMEngine._check_single_thread_policy(mutant.code),
        *LLMEngine._check_simd_correctness(mutant.code),
    ]
    errors = [item for item in findings if item.severity == "ERROR"]
    if errors:
        return MutationTestResult(
            mutation=mutation,
            rejected=True,
            stage="simd_static",
            detail="; ".join(f"{item.code}: {item.message}" for item in errors),
            mutated_code=mutant.code,
        )

    report = verifier.verify(
        original,
        mutant.code,
        plan=strategy.plan,
    )
    return MutationTestResult(
        mutation=mutation,
        rejected=report.status in {"unsafe", "mismatch"},
        stage=report.stage,
        detail=report.detail,
        mutated_code=mutant.code,
    )


def verify_required_mutations(
    original: str,
    strategy: TrustedStrategy,
    verifier: CandidateVerifier,
) -> tuple[MutationTestResult, ...]:
    """Проверить обязательный набор и сохранить результат каждого дефекта."""
    return tuple(
        verify_mutation(original, strategy, mutation, verifier)
        for mutation in CandidateMutation
    )


def verify_specialized_mutations(
    original: str,
    strategy: TrustedStrategy,
    verifier: CandidateVerifier,
) -> tuple[MutationTestResult, ...]:
    """Run the marker-specific suite through the normal static/runtime gates."""
    return tuple(
        verify_mutation(original, strategy, mutant.mutation, verifier)
        for mutant in specialized_mutation_suite(strategy.code)
    )
