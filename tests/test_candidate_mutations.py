from __future__ import annotations

import shutil

import pytest

from Backend.benchmarker import BenchmarkEngine, BenchmarkPolicyError
from Backend.candidate_mutations import (
    CandidateMutation,
    MutationNotApplicable,
    SpecializedMutation,
    mutate_candidate,
    mutate_specialized_candidate,
    required_mutation_suite,
    specialized_mutation_suite,
)
from Backend.candidate_verifier import CandidateVerifier
from Backend.llm_engine import LLMEngine
from Backend.llm_eval import _evidence_for_case, load_eval_corpus
from Backend.llm_plan import trusted_strategies
from Backend.mutation_testing import (
    verify_required_mutations,
    verify_specialized_mutations,
)
from Backend.vector_verification_matrix import verification_matrix_for_plan


def _avx2_fixture():
    case = next(item for item in load_eval_corpus() if item.case_id == "aliasing_avx2")
    original, evidence = _evidence_for_case(case)
    strategy = trusted_strategies(original, evidence, case.level)[
        "trusted.avx2.elementwise.alias_guarded"
    ]
    assert strategy.plan is not None
    return original, strategy


def _error_codes(code: str) -> set[str]:
    return {
        item.code
        for item in LLMEngine._check_simd_correctness(code)
        if item.severity == "ERROR"
    }


def _specialized_fixture(case_id: str, strategy_id: str):
    case = next(item for item in load_eval_corpus() if item.case_id == case_id)
    original, evidence = _evidence_for_case(case)
    strategy = trusted_strategies(original, evidence, case.level)[strategy_id]
    assert strategy.plan is not None
    return original, strategy


def test_required_mutation_suite_builds_five_distinct_defects() -> None:
    _original, strategy = _avx2_fixture()

    mutants = required_mutation_suite(strategy.code)

    assert {item.mutation for item in mutants} == set(CandidateMutation)
    assert len({item.code for item in mutants}) == len(CandidateMutation)
    assert all(item.code != strategy.code for item in mutants)


@pytest.mark.parametrize(
    ("mutation", "expected_code"),
    [
        (CandidateMutation.SKIP_SCALAR_TAIL, "SIMD_REMAINDER_BOUND"),
        (CandidateMutation.REMOVE_ALIAS_FALLBACK, "SIMD_ALIAS_FALLBACK"),
        (CandidateMutation.OVERRUN_LOOP_BOUNDARY, "SIMD_REMAINDER_BOUND"),
        (CandidateMutation.ALIGNED_LOAD_WITHOUT_GUARD, "SIMD_ALIGNMENT_GUARD"),
    ],
)
def test_structural_mutations_are_rejected_before_execution(
    mutation: CandidateMutation,
    expected_code: str,
) -> None:
    _original, strategy = _avx2_fixture()
    mutant = mutate_candidate(strategy.code, mutation)

    assert expected_code in _error_codes(mutant.code)


def test_arithmetic_mutation_is_well_formed_and_requires_runtime_check() -> None:
    _original, strategy = _avx2_fixture()

    mutant = mutate_candidate(strategy.code, CandidateMutation.FLIP_ARITHMETIC_SIGN)

    assert "_mm256_sub_pd" in mutant.code
    assert not _error_codes(mutant.code)


def test_mutation_reports_non_applicable_source() -> None:
    with pytest.raises(MutationNotApplicable):
        mutate_candidate(
            "void f(float* a, int n) {}",
            CandidateMutation.ALIGNED_LOAD_WITHOUT_GUARD,
        )


def test_native_verifier_rejects_arithmetic_mutation() -> None:
    if shutil.which("g++") is None or shutil.which("clang++") is None:
        pytest.skip("requires GCC and Clang")
    original, strategy = _avx2_fixture()
    mutant = mutate_candidate(
        strategy.code, CandidateMutation.FLIP_ARITHMETIC_SIGN
    )
    engine = BenchmarkEngine(
        performance_samples=9,
        warmup_samples=1,
        benchmark_iterations=1,
    )

    try:
        result = engine.run(
            original,
            mutant.code,
            verification_matrix=verification_matrix_for_plan(strategy.plan),
        )
    except BenchmarkPolicyError as exc:  # pragma: no cover - native environment
        pytest.fail(f"mutation was rejected by policy, not correctness: {exc}")

    assert result.get("success") is True
    assert result.get("validation_passed") is False
    assert result.get("failure_stage") in {
        "sanitizer_correctness", "verification_matrix", "benchmark"
    }


def test_required_suite_uses_static_and_runtime_verification_gates() -> None:
    class RuntimeClient:
        def __init__(self):
            self.calls = 0

        def run(self, original, candidate):
            self.calls += 1
            return {
                "success": True,
                "validation_passed": False,
                "failure_stage": "sanitizer_correctness",
            }

    original, strategy = _avx2_fixture()
    client = RuntimeClient()

    results = verify_required_mutations(
        original,
        strategy,
        CandidateVerifier(client),
    )

    assert len(results) == 5
    assert all(item.rejected for item in results)
    assert client.calls == 1
    assert next(
        item for item in results
        if item.mutation is CandidateMutation.FLIP_ARITHMETIC_SIGN
    ).stage == "sanitizer_correctness"


@pytest.mark.parametrize(
    ("case_id", "strategy_id", "mutation", "expected_code"),
    [
        (
            "aos", "trusted.avx2.aos_fields",
            SpecializedMutation.AOS_REMOVE_LAYOUT_PROOF,
            "SIMD_AOS_LAYOUT_PROOF",
        ),
        (
            "aos", "trusted.avx2.aos_fields",
            SpecializedMutation.AOS_SWAP_VELOCITY_FIELDS,
            "SIMD_AOS_FIELD_MAPPING",
        ),
        (
            "constant_stride", "trusted.avx2.constant_stride",
            SpecializedMutation.CONSTANT_STRIDE_WRONG_INDICES,
            "SIMD_CONSTANT_STRIDE_INDICES",
        ),
        (
            "constant_stride", "trusted.avx2.constant_stride",
            SpecializedMutation.CONSTANT_STRIDE_WRONG_BASE,
            "SIMD_CONSTANT_STRIDE_BASE",
        ),
    ],
)
def test_specialized_contract_mutations_are_statically_rejected(
    case_id: str,
    strategy_id: str,
    mutation: SpecializedMutation,
    expected_code: str,
) -> None:
    _original, strategy = _specialized_fixture(case_id, strategy_id)
    mutant = mutate_specialized_candidate(strategy.code, mutation)

    assert expected_code in _error_codes(mutant.code)


@pytest.mark.parametrize(
    ("case_id", "strategy_id"),
    [
        ("aos", "trusted.avx2.aos_fields"),
        ("constant_stride", "trusted.avx2.constant_stride"),
    ],
)
def test_specialized_suite_combines_contract_tail_and_runtime_arithmetic(
    case_id: str,
    strategy_id: str,
) -> None:
    class RuntimeClient:
        def __init__(self):
            self.calls = 0

        def run(self, original, candidate):
            self.calls += 1
            return {
                "success": True,
                "validation_passed": False,
                "failure_stage": "sanitizer_correctness",
            }

    original, strategy = _specialized_fixture(case_id, strategy_id)
    mutants = specialized_mutation_suite(strategy.code)
    client = RuntimeClient()
    results = verify_specialized_mutations(
        original, strategy, CandidateVerifier(client)
    )

    assert len(mutants) == len(results) == 4
    assert {item.mutation for item in mutants} == {item.mutation for item in results}
    assert all(item.rejected for item in results)
    assert client.calls == 1
