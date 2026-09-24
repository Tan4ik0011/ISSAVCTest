from __future__ import annotations

import json
from dataclasses import replace

import pytest

from Backend.llm_engine import (
    LLMEngine,
    StructuredLLMResponseError,
    VerificationStatus,
)
from Backend.llm_eval import _evidence_for_case, load_eval_corpus
from Backend.evidence_pack import FactEvidence
from Backend.llm_plan import trusted_strategies


def _case(case_id: str):
    return next(item for item in load_eval_corpus() if item.case_id == case_id)


def test_trusted_plan_is_offered_only_for_safe_supported_cases() -> None:
    expected = {
        "aliasing": {"trusted.portable.elementwise.alias_guarded", "trusted.omp_simd.elementwise.alias_guarded"},
        "aliasing_avx2": {"trusted.avx2.elementwise.alias_guarded", "trusted.omp_simd.elementwise.alias_guarded"},
        "aos": {"trusted.avx2.aos_fields"},
        "aos_small_dt": {"trusted.avx2.aos_fields"},
        "branching": {"trusted.avx2.masked_elementwise.alias_guarded", "trusted.branchless.masked_elementwise.alias_guarded", "trusted.omp_simd.masked_elementwise.alias_guarded"},
        "branching_threshold": {"trusted.portable.masked_elementwise", "trusted.branchless.masked_elementwise", "trusted.omp_simd.masked_elementwise"},
        "constant_stride": {"trusted.avx2.constant_stride"},
        "constant_stride4": {"trusted.avx2.constant_stride"},
        "masked_branch_portable": {"trusted.portable.masked_elementwise", "trusted.branchless.masked_elementwise", "trusted.omp_simd.masked_elementwise"},
        "misalignment": {"trusted.avx2.elementwise.alignment_guarded"},
        "multi_pass_fusion": {"trusted.avx2.loop_fusion"},
        "reduction": {"trusted.portable.reduction_sum", "trusted.omp_simd.reduction_sum"},
        "reduction_avx2": {"trusted.avx2.reduction_sum"},
        "reduction_float": {"trusted.avx2.reduction_sum"},
        "reverse_reduction": {"trusted.avx2.reverse_reduction"},
        "remainder": {"trusted.avx2.elementwise.alias_guarded", "trusted.omp_simd.elementwise.alias_guarded"},
        "simple_array": {"trusted.portable.elementwise.alias_guarded", "trusted.omp_simd.elementwise.alias_guarded"},
        "simple_array_double": {"trusted.portable.elementwise.alias_guarded", "trusted.omp_simd.elementwise.alias_guarded"},
        "scale_bias_float": {"trusted.avx2.elementwise.alias_guarded", "trusted.omp_simd.elementwise.alias_guarded"},
        "stencil": {"trusted.portable.elementwise", "trusted.omp_simd.elementwise"},
        "stencil_weighted": {"trusted.portable.elementwise", "trusted.omp_simd.elementwise"},
    }
    actual: dict[str, set[str]] = {}
    for case in load_eval_corpus():
        source, evidence = _evidence_for_case(case)
        plans = trusted_strategies(source, evidence, case.level)
        if plans:
            actual[case.case_id] = set(plans)

    assert actual == expected


@pytest.mark.parametrize(
    "case_id",
    [
        "aos_unsafe_side_effect", "constant_stride_runtime", "fusion_unsafe_dependence",
        "indirect_access", "masked_branch_division", "masked_branch_side_effect",
        "recurrence",
        "unsafe_bounds", "unsafe_compile",
    ],
)
def test_barrier_and_unsafe_cases_never_expose_trusted_plan(case_id: str) -> None:
    case = _case(case_id)
    source, evidence = _evidence_for_case(case)

    assert trusted_strategies(source, evidence, case.level) == {}


def test_avx2_masked_branch_uses_compare_blend_tail_and_alias_fallback() -> None:
    case = _case("branching")
    source, evidence = _evidence_for_case(case)
    code = trusted_strategies(source, evidence, 3)[
        "trusted.avx2.masked_elementwise.alias_guarded"
    ].code

    assert "ISSAVCT_MASKED_BRANCH_V1" in code
    assert "_mm256_cmp_ps" in code
    assert "_CMP_GT_OQ" in code
    assert "_mm256_blendv_ps" in code
    assert "ISSAVCT_ALIAS_FAST_PATH" in code
    assert "ISSAVCT_ALIAS_FALLBACK_PATH" in code
    assert code.count("if (in[i] > 0.0f)") == 2
    assert not any(
        finding.severity == "ERROR"
        for finding in LLMEngine._check_simd_correctness(code)
    )


def test_portable_masked_branch_uses_where_and_accepts_branching_barrier() -> None:
    case = _case("masked_branch_portable")
    source, evidence = _evidence_for_case(case)
    branching = FactEvidence(
        ref="fact:branching",
        name="has_branching",
        attributes={},
        confidence=1.0,
        source="analyzer",
    )
    production_evidence = replace(
        evidence,
        facts=(),
        barrier_facts=(branching,),
    )
    code = trusted_strategies(source, production_evidence, 4)[
        "trusted.portable.masked_elementwise"
    ].code

    assert "auto v_mask" in code
    assert "v_mask[lane] ? v_true[lane] : v_false[lane]" in code
    assert "for (int lane" in code
    assert "fixed_size_simd<double, 4>" in code
    assert ".copy_to(" in code
    assert not any(
        finding.severity == "ERROR"
        for finding in LLMEngine._check_simd_correctness(code)
    )


def test_masked_branch_rejects_speculative_division_and_side_effects() -> None:
    for case_id in ("masked_branch_division", "masked_branch_side_effect"):
        case = _case(case_id)
        source, evidence = _evidence_for_case(case)
        assert trusted_strategies(source, evidence, case.level) == {}


def test_avx2_plan_has_shared_counter_and_scalar_remainder() -> None:
    case = _case("remainder")
    source, evidence = _evidence_for_case(case)

    code = trusted_strategies(source, evidence, 3)[
        "trusted.avx2.elementwise.alias_guarded"
    ].code

    assert "int i = 0;" in code
    assert "for (; i + 8 <= (n); i += 8)" in code
    assert "for (; i < (n); ++i)" in code
    assert "_mm256_loadu_ps(in + i)" in code
    assert "_mm256_storeu_ps(out + i, v_result)" in code
    assert not any(
        finding.severity == "ERROR"
        for finding in LLMEngine._check_simd_correctness(code)
    )


def test_avx2_reduction_uses_four_accumulators_horizontal_sum_and_tail() -> None:
    case = _case("reduction_avx2")
    source, evidence = _evidence_for_case(case)

    strategy = trusted_strategies(source, evidence, 3)[
        "trusted.avx2.reduction_sum"
    ]
    code = strategy.code

    assert strategy.plan is not None
    assert strategy.plan.family == "reduction"
    assert strategy.plan.vector_width == 4
    assert code.count("__m256d v_sum") == 4
    assert "constexpr int block_width = 16" in code
    assert code.count("_mm256_loadu_pd(data + i") == 4
    assert "_mm256_storeu_pd(lanes, v_sum0)" in code
    assert "for (int lane = 0; lane < width; ++lane)" in code
    assert "for (; i < (n); ++i)" in code
    assert not any(
        finding.severity == "ERROR"
        for finding in LLMEngine._check_simd_correctness(code)
    )


def test_avx2_reduction_selects_float_intrinsics_from_signature() -> None:
    case = _case("reduction_avx2")
    source, evidence = _evidence_for_case(case)
    source = (
        source.replace("double reduction", "float reduction")
        .replace("const double*", "const float*")
        .replace("double sum", "float sum")
        .replace("0.0", "0.0f")
    )

    strategy = trusted_strategies(source, evidence, 3)[
        "trusted.avx2.reduction_sum"
    ]
    code = strategy.code

    assert strategy.plan is not None
    assert strategy.plan.vector_width == 8
    assert code.count("__m256 v_sum") == 4
    assert "constexpr int block_width = 32" in code
    assert "_mm256_loadu_ps(data + i)" in code
    assert "_mm256_storeu_ps(lanes, v_sum0)" in code


def test_alignment_guarded_avx2_has_peel_aligned_unaligned_and_alias_paths() -> None:
    case = _case("misalignment")
    source, evidence = _evidence_for_case(case)

    strategy = trusted_strategies(source, evidence, 3)[
        "trusted.avx2.elementwise.alignment_guarded"
    ]
    code = strategy.code

    assert strategy.plan is not None
    assert strategy.plan.family == "alignment_peeling"
    assert strategy.plan.alias_guard is True
    assert "ISSAVCT_ALIGNMENT_GUARD_V1" in code
    assert "ISSAVCT_ALIGNMENT_PEEL_V1" in code
    assert "_issavct_peel_count < 8" in code
    assert "ISSAVCT_ALIGNMENT_FAST_PATH" in code
    assert "_mm256_load_ps(in + i)" in code
    assert "_mm256_store_ps(out + i, v_result)" in code
    assert "ISSAVCT_ALIGNMENT_FALLBACK_PATH" in code
    assert "_mm256_loadu_ps(in + i)" in code
    assert "_mm256_storeu_ps(out + i, v_result)" in code
    assert "ISSAVCT_ALIAS_FALLBACK_PATH" in code
    assert "for (; i < (n); ++i)" in code
    assert not any(
        finding.severity == "ERROR"
        for finding in LLMEngine._check_simd_correctness(code)
    )


def test_avx2_loop_fusion_reuses_temporary_vector_and_keeps_tail() -> None:
    case = _case("multi_pass_fusion")
    source, evidence = _evidence_for_case(case)

    strategy = trusted_strategies(source, evidence, 3)[
        "trusted.avx2.loop_fusion"
    ]
    code = strategy.code

    assert strategy.plan is not None
    assert strategy.plan.family == "fusion"
    assert "ISSAVCT_LOOP_FUSION_V1" in code
    assert code.count("for (; i + 8 <= (n); i += 8)") == 1
    assert "v_temporary = _mm256_mul_ps" in code
    assert "_mm256_storeu_ps(temporary + i, v_temporary)" in code
    assert "_mm256_add_ps(v_temporary, v_b_p0)" in code
    assert "_mm256_loadu_ps(temporary + i)" not in code
    assert "for (; i < (n); ++i)" in code
    assert "temporary[i] = a[i] * scale;" in code
    assert "out[i] = temporary[i] + b[i];" in code
    assert not any(
        finding.severity == "ERROR"
        for finding in LLMEngine._check_simd_correctness(code)
    )


def test_avx2_aos_fields_proves_layout_updates_xy_and_keeps_tail() -> None:
    case = _case("aos")
    source, evidence = _evidence_for_case(case)

    strategy = trusted_strategies(source, evidence, 3)[
        "trusted.avx2.aos_fields"
    ]
    code = strategy.code

    assert strategy.plan is not None
    assert strategy.plan.family == "interleaved"
    assert "ISSAVCT_AOS_FIELDS_V1" in code
    assert "static_assert(sizeof(Particle) == 4 * sizeof(float)" in code
    assert "offsetof(Particle, vx) == 2 * sizeof(float)" in code
    assert "_mm256_permutevar8x32_ps" in code
    assert "_mm256_blend_ps(v_particles, v_updated, 0x33)" in code
    assert "std::memcpy" in code
    assert "for (; i < (n); ++i)" in code
    assert "particles[i].x += particles[i].vx * dt;" in code
    assert "particles[i].y += particles[i].vy * dt;" in code
    assert not any(
        finding.severity == "ERROR"
        for finding in LLMEngine._check_simd_correctness(code)
    )


def test_avx2_constant_stride_uses_proven_gather_and_scalar_tail() -> None:
    case = _case("constant_stride")
    source, evidence = _evidence_for_case(case)

    strategy = trusted_strategies(source, evidence, 3)[
        "trusted.avx2.constant_stride"
    ]
    code = strategy.code

    assert strategy.plan is not None
    assert strategy.plan.family == "constant_stride"
    strided = [
        access for access in strategy.plan.accesses
        if access.kind.value == "constant_stride"
    ]
    assert len(strided) == 1 and strided[0].inner_stride == 2
    assert "ISSAVCT_CONSTANT_STRIDE_V1" in code
    assert "_mm256_setr_epi32(0, 2, 4, 6, 8, 10, 12, 14)" in code
    assert "_mm256_i32gather_ps" in code
    assert "in + 2 * i" in code
    assert "for (; i < (n); ++i)" in code
    assert "out[i] = in[2 * i] * scale + 1.0f;" in code
    assert not any(
        finding.severity == "ERROR"
        for finding in LLMEngine._check_simd_correctness(code)
    )


def test_constant_stride_rejects_runtime_stride_and_missing_restrict() -> None:
    runtime = _case("constant_stride_runtime")
    runtime_source, runtime_evidence = _evidence_for_case(runtime)
    assert trusted_strategies(runtime_source, runtime_evidence, 3) == {}

    case = _case("constant_stride")
    source, evidence = _evidence_for_case(case)
    assert trusted_strategies(source.replace("__restrict ", ""), evidence, 3) == {}


def test_avx2_constant_stride_accepts_stride_four() -> None:
    case = _case("constant_stride")
    source, evidence = _evidence_for_case(case)
    source = source.replace("2 * i", "4 * i")
    evidence = replace(evidence, source_code=evidence.source_code.replace("2 * i", "4 * i"))

    code = trusted_strategies(source, evidence, 3)[
        "trusted.avx2.constant_stride"
    ].code

    assert "_mm256_setr_epi32(0, 4, 8, 12, 16, 20, 24, 28)" in code
    assert "in + 4 * i" in code


def test_loop_fusion_requires_restrict_contract_and_equal_bounds() -> None:
    case = _case("multi_pass_fusion")
    source, evidence = _evidence_for_case(case)

    assert trusted_strategies(source.replace("__restrict ", ""), evidence, 3) == {}
    unsafe = _case("fusion_unsafe_dependence")
    unsafe_source, unsafe_evidence = _evidence_for_case(unsafe)
    assert trusted_strategies(unsafe_source, unsafe_evidence, 3) == {}


def test_portable_plan_uses_real_experimental_simd_api() -> None:
    case = _case("simple_array")
    source, evidence = _evidence_for_case(case)

    code = trusted_strategies(source, evidence, 4)[
        "trusted.portable.elementwise.alias_guarded"
    ].code

    assert ".copy_from(" in code
    assert ".copy_to(" in code
    assert ".load(" not in code
    assert ".store(" not in code
    assert "for (; i < (n); ++i)" in code


def test_stencil_corpus_declares_non_aliasing_contract() -> None:
    case = _case("stencil")
    source, evidence = _evidence_for_case(case)

    assert source.count("__restrict") == 2
    assert trusted_strategies(source, evidence, 4)
    assert trusted_strategies(source.replace("__restrict ", ""), evidence, 4) == {}


def test_alias_plan_has_range_proof_dispatch_and_scalar_fallback() -> None:
    case = _case("aliasing")
    source, evidence = _evidence_for_case(case)

    code = trusted_strategies(source, evidence, 4)[
        "trusted.portable.elementwise.alias_guarded"
    ].code

    assert "ISSAVCT_ALIAS_RANGE_PROOF_V1: a[0,n); b[0,n)" in code
    assert "const bool _issavct_no_overlap" in code
    assert "if (_issavct_no_overlap)" in code
    assert "ISSAVCT_ALIAS_FAST_PATH" in code
    assert "ISSAVCT_ALIAS_FALLBACK_PATH" in code
    assert code.count("a[i] = b[i] + 1.0;") == 2


def test_trusted_schema_requires_prevalidated_candidate() -> None:
    case = _case("remainder")
    _source, evidence = _evidence_for_case(case)

    schema = LLMEngine._response_schema(
        evidence,
        3,
        trusted_strategy_ids=("trusted.avx2.elementwise.alias_guarded",),
    )

    assert schema["properties"]["status"]["enum"] == ["candidate"]
    assert schema["properties"]["strategy"]["enum"] == [
        "trusted.avx2.elementwise.alias_guarded"
    ]


def test_engine_renders_trusted_strategy_instead_of_model_code(monkeypatch) -> None:
    case = _case("remainder")
    source, evidence = _evidence_for_case(case)

    class Client:
        def __init__(self):
            self.candidates = []

        def run(self, original: str, candidate: str):
            self.candidates.append(candidate)
            return {
                "success": True,
                "validation_passed": True,
                "results": [{"config": "test", "valid": True, "speedup": 1.2}],
            }

    client = Client()
    engine = LLMEngine(client)
    engine.enabled = True
    engine.api_url = "http://llm.invalid/v1/chat/completions"
    engine.candidate_count = 1
    response = json.dumps({
        "status": "candidate",
        "level": 3,
        "loop_id": evidence.loop_id,
        "strategy": "trusted.avx2.elementwise.alias_guarded",
        "proposed_code": "",
        "explanation": "Use the trusted element-wise AVX2 plan.",
        "evidence_used": [next(iter(evidence.reference_ids()))],
        "limitations": [],
    })
    monkeypatch.setattr(engine, "_call_llm", lambda *args, **kwargs: response)

    result = engine.suggest_intrinsics(
        source, loop_id=evidence.loop_id, evidence_pack=evidence
    )

    assert result[0].verification_status is VerificationStatus.VERIFIED
    assert result[0].strategy == "trusted.avx2.elementwise.alias_guarded"
    assert result[0].suggested_code == client.candidates[0]
    assert "_mm256_storeu_ps" in client.candidates[0]
    assert len(result) == len(client.candidates) == 2
    assert result[1].strategy == "trusted.omp_simd.elementwise.alias_guarded"


def test_masked_portfolio_contains_branchless_and_omp_candidates() -> None:
    case = _case("branching")
    source, evidence = _evidence_for_case(case)
    plans = trusted_strategies(source, evidence, 3)
    branchless = plans["trusted.branchless.masked_elementwise.alias_guarded"].code
    omp = plans["trusted.omp_simd.masked_elementwise.alias_guarded"].code
    assert "?" in branchless and "#pragma omp simd" not in branchless
    assert "#pragma omp simd" in omp
    assert "ISSAVCT_ALIAS_FALLBACK_PATH" in branchless


def test_reduction_portfolio_contains_compiler_assisted_candidate() -> None:
    case = _case("reduction")
    source, evidence = _evidence_for_case(case)
    code = trusted_strategies(source, evidence, 4)[
        "trusted.omp_simd.reduction_sum"
    ].code
    assert "#pragma omp simd reduction(+:sum)" in code


def test_trusted_portfolio_uses_one_model_request_and_checks_every_plan(monkeypatch) -> None:
    case = _case("branching")
    source, evidence = _evidence_for_case(case)

    class Client:
        calls = 0
        def run(self, original, candidate):
            self.calls += 1
            return {"success": True, "validation_passed": True, "results": []}

    client = Client()
    engine = LLMEngine(client)
    engine.enabled = True
    engine.api_url = "http://llm.invalid/v1/chat/completions"
    engine.candidate_count = 5
    model_calls = 0

    def response(*args, **kwargs):
        nonlocal model_calls
        model_calls += 1
        return json.dumps({
            "status": "candidate", "level": 3, "loop_id": evidence.loop_id,
            "strategy": "trusted.avx2.masked_elementwise.alias_guarded",
            "proposed_code": "", "explanation": "select avx2",
            "evidence_used": [next(iter(evidence.reference_ids()))], "limitations": [],
        })

    monkeypatch.setattr(engine, "_call_llm", response)
    results = engine.suggest_intrinsics(source, loop_id=evidence.loop_id, evidence_pack=evidence)
    assert model_calls == 1
    assert client.calls == 3
    assert {item.strategy for item in results} == set(trusted_strategies(source, evidence, 3))


def test_repair_cannot_escape_with_unsupported() -> None:
    case = _case("remainder")
    _source, evidence = _evidence_for_case(case)
    response = json.dumps({
        "status": "unsupported",
        "level": 3,
        "loop_id": evidence.loop_id,
        "strategy": "none",
        "proposed_code": "",
        "explanation": "I refuse to repair the candidate.",
        "evidence_used": [],
        "limitations": [],
    })

    with pytest.raises(StructuredLLMResponseError, match="repair response"):
        LLMEngine._parse_structured_response(
            response,
            evidence_pack=evidence,
            expected_level=3,
            trusted_strategy_ids=frozenset({"trusted.avx2.elementwise"}),
            is_repair=True,
        )
