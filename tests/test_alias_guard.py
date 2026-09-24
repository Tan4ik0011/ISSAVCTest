import shutil

import pytest

from Backend.alias_guard import prove_elementwise_alias_ranges
from Backend.benchmarker import BenchmarkEngine, BenchmarkPolicyError, _parse_kernel_sig
from Backend.llm_eval import _evidence_for_case, load_eval_corpus
from Backend.llm_plan import trusted_strategies


def _case(case_id: str):
    return next(item for item in load_eval_corpus() if item.case_id == case_id)


def test_range_proof_uses_half_open_affine_ranges() -> None:
    proof = prove_elementwise_alias_ranges(
        destination="out",
        reads=(("in", -1), ("in", 0), ("in", 2)),
        lower="1",
        upper="n",
        pointer_types={"out": "double", "in": "double"},
    )

    assert proof is not None
    assert proof.destination.begin == "1"
    assert proof.destination.end == "n"
    assert proof.sources[0].begin == "(1 - 1)"
    assert proof.sources[0].end == "(n + 2)"


def test_range_proof_rejects_in_place_neighbourhood_recurrence() -> None:
    assert prove_elementwise_alias_ranges(
        destination="a",
        reads=(("a", -1),),
        lower="1",
        upper="n",
        pointer_types={"a": "double"},
    ) is None


def test_verifier_wrapper_instruments_guard_without_changing_candidate() -> None:
    case = _case("aliasing")
    source, evidence = _evidence_for_case(case)
    candidate = trusted_strategies(source, evidence, 4)[
        "trusted.portable.elementwise.alias_guarded"
    ].code
    sig = _parse_kernel_sig(source)
    assert sig is not None

    wrapper = BenchmarkEngine()._generate_wrapper(source, candidate, sig)

    assert "ISSAVCT_ALIAS_INSTRUMENTATION_V1" in wrapper
    assert "++__issavct_alias_fast_path_hits" in wrapper
    assert "++__issavct_alias_fallback_path_hits" in wrapper
    assert "alias_path=" in wrapper
    assert "verification_mode == 4" in wrapper
    assert "verification_mode == 5" in wrapper
    # Instrumentation belongs only to the generated verifier translation unit.
    assert "__issavct_alias_fast_path_hits" not in candidate


def test_incomplete_alias_contract_is_rejected() -> None:
    source = """
void kernel(double* a, double* b, int n) {
    /* ISSAVCT_ALIAS_GUARD_V1 */
    for (int i = 0; i < n; ++i) a[i] = b[i];
}
"""
    sig = _parse_kernel_sig(source)
    assert sig is not None
    try:
        BenchmarkEngine()._generate_wrapper(source, source, sig)
    except BenchmarkPolicyError as exc:
        assert "alias guard contract" in str(exc)
    else:
        raise AssertionError("incomplete alias guard contract was accepted")


@pytest.mark.skipif(
    not shutil.which("g++") or not shutil.which("clang++"),
    reason="requires GCC and Clang",
)
def test_real_runner_verifies_fast_and_scalar_alias_paths() -> None:
    case = _case("aliasing")
    source, evidence = _evidence_for_case(case)
    candidate = trusted_strategies(source, evidence, 4)[
        "trusted.portable.elementwise.alias_guarded"
    ].code

    result = BenchmarkEngine(
        performance_samples=9,
        warmup_samples=1,
        benchmark_iterations=2,
    ).run(source, candidate)

    assert result["success"] is True
    assert result["validation_passed"] is True
    assert result["alias_guard"] == {
        "required": True,
        "range_proof": True,
        "fast_path_verified": True,
        "fallback_path_verified": True,
        "both_paths_verified": True,
    }
    for sanitizer in result["sanitizers"]:
        paths = {item["alias_guard_path"] for item in sanitizer["cases"]}
        assert "fast" in paths
        assert "fallback" in paths
