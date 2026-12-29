import pytest

from eval.tsvc151.early_native import (
    _explicit_results,
    availability_source,
    hypothesis_source,
)
from eval.tsvc151.early_tools import UnsupportedHypothesisError, validate_hypothesis


def scalar(**extra):
    return {
        "claim": "identity",
        "kind": "scalar",
        "dtype": "float",
        "original": "-x",
        "proposed": "0.0f - x",
        **extra,
    }


def simd(**extra):
    return {
        "claim": "selected lanes are preserved",
        "kind": "simd",
        "dtype": "float",
        "original": "__m256 v = _mm256_loadu_ps(x); _mm256_storeu_ps(out, v);",
        "proposed": "__m256 v = _mm256_loadu_ps(x); _mm256_storeu_ps(out, v);",
        **extra,
    }


def test_explicit_bits_are_preserved_and_missing_coordinates_are_zero():
    request = validate_hypothesis(scalar(inputs=[{"x": ["0x80000000"]}]))
    assert request["inputs"] == [{"x": ["80000000"], "y": ["00000000"], "z": ["00000000"]}]
    code = hypothesis_source(request)
    assert "0x80000000" in code
    assert '"explicit"' in code
    assert "standard" in code


def test_scalar_hex_string_is_unambiguous_singleton_input():
    scalar_input = validate_hypothesis(scalar(inputs=[{"x": "0x80000000", "y": "0"}]))
    array_input = validate_hypothesis(scalar(inputs=[{"x": ["80000000"], "y": ["0"]}]))
    assert scalar_input == array_input
    assert scalar_input["inputs"][0]["z"] == ["00000000"]


def test_simd_scalar_input_does_not_silently_broadcast():
    with pytest.raises(ValueError, match='"x": \\["00000000"'):
        validate_hypothesis(simd(inputs=[{"x": "00000000"}]))


def test_scalar_supports_third_operand_and_actual_fp_comparison():
    code = hypothesis_source(validate_hypothesis(scalar(proposed="x + y * z")))
    assert "x + y * z" in code
    assert "std::isnan(a) && std::isnan(b)" in code
    assert "bits(a)==bits(b)" in code


def test_simd_code_can_compare_masks_and_store_preserved_lanes():
    body = (
        "__m256 v = _mm256_loadu_ps(x); "
        "__m256 w = _mm256_loadu_ps(y); "
        "__m256 mask = _mm256_cmp_ps(v, w, _CMP_GT_OQ); "
        "_mm256_storeu_ps(out, _mm256_blendv_ps(w, v, mask));"
    )
    request = validate_hypothesis(simd(proposed=body))
    code = hypothesis_source(request)
    assert body in code
    assert "constexpr int LANES=8" in code


@pytest.mark.parametrize(
    "body",
    [
        "system(0);",
        "#include <fstream>",
        "while(1) {}",
        "x[0] = 1;",
        "_mm256_storeu_ps(x, _mm256_setzero_ps());",
        "_mm256_storeu_ps(out + 8, _mm256_setzero_ps());",
        "__m256 v = _mm256_loadu_ps(x + 1); _mm256_storeu_ps(out,v);",
        "out[8] = 0;",
        "out[0] = *(float*)0;",
    ],
)
def test_reject_side_effects_unbounded_memory_and_executable_syntax(body):
    with pytest.raises((ValueError, UnsupportedHypothesisError)):
        validate_hypothesis(simd(proposed=body))


def test_request_cannot_choose_flags_or_excessive_explicit_inputs():
    with pytest.raises(ValueError):
        validate_hypothesis(scalar(flags=["-ffast-math"]))
    with pytest.raises(ValueError):
        validate_hypothesis(scalar(inputs=[{"x": ["0"]}] * 33))
    with pytest.raises(ValueError):
        validate_hypothesis(scalar(kind=[]))


def test_unsupported_memory_intrinsic_is_explicit():
    with pytest.raises(UnsupportedHypothesisError):
        validate_hypothesis(simd(proposed="_mm256_i32gather_ps(x, v, 4);"))


def test_header_derived_availability_probe_invokes_real_function():
    source = availability_source(
        "_mm256_mask_add_ps",
        "__m256 _mm256_mask_add_ps(__m256 a, __mmask8 m, __m256 b, __m256 c)",
    )
    assert "_mm256_mask_add_ps(__m256{}, __mmask8{}, __m256{}, __m256{})" in source
    assert "#include <immintrin.h>" in source
    assert "main(" not in source


def test_simd_bitmask_literals_and_store_whitespace_are_supported():
    body = (
        "__m256i bits = _mm256_set1_epi32(0x80000000); "
        "__m256 v = _mm256_xor_ps(_mm256_loadu_ps(x), _mm256_castsi256_ps(bits)); "
        "_mm256_storeu_ps (out, v);"
    )
    assert validate_hypothesis(simd(proposed=body))["proposed"] == body


def test_explicit_replay_result_is_reported_even_after_a_standard_failure():
    request = validate_hypothesis(scalar(inputs=[{"x": ["0"]}, {"x": ["3f800000"]}]))
    output = (
        "counterexample 0 0 standard 80000000 0\nx 0\ny 0\nz 0\n"
        "explicit_failure 4096 0 80000000 0\nexplicit_test 4096 1\n"
        "explicit_test 4097 0\ntested 4098 differences 16\n"
    )
    rows = _explicit_results(output, request)
    assert [row["passed"] for row in rows] == [False, True]
    assert rows[0]["first_mismatch"]["expected_bits"] == "80000000"
    assert rows[1]["inputs"] == [request["inputs"][1]]
