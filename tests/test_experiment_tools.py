import pytest

from Backend.experiment_tools import validate_hypothesis, validate_intrinsic
from eval.tsvc151.experiment_native import header_entry, hypothesis_source


@pytest.mark.parametrize(
    "expression",
    ["system(x)", "x; return y", "#include <x>", "x++", "x = y", "std::exit(0)", "x[0]"],
)
def test_reject_executable_requests(expression):
    with pytest.raises(ValueError):
        validate_hypothesis({"original": "x", "proposed": expression, "dtype": "float"})


def test_signed_zero_probe_uses_actual_bits_and_strict_contract():
    request = validate_hypothesis(
        {"original": "x", "proposed": "x + 0.0f", "dtype": "float"}
    )
    code = hypothesis_source(request)
    assert "0x80000000" in code
    assert "std::memcpy" in code
    assert "std::isnan(a) && std::isnan(b)" in code
    assert "proof" not in code


def test_request_fields_cannot_override_flags():
    with pytest.raises(ValueError):
        validate_hypothesis(
            {"original": "x", "proposed": "x", "dtype": "float", "flags": "-ffast-math"}
        )


def test_intrinsic_name_cannot_be_a_path_or_code():
    assert validate_intrinsic("_mm256_add_ps") == "_mm256_add_ps"
    for name in ("../../etc/passwd", "_mm_add_ps;exit(0)", "printf"):
        with pytest.raises(ValueError):
            validate_intrinsic(name)


def test_header_reference_keeps_only_matching_documentation():
    text = """/// Wrong documentation for another function.
static __inline __m256 other(__m256 x) { return x; }

/// Adds [8 x float] vectors.
/// \\param a first operand
static __inline __m256 __DEFAULT_FN_ATTRS
_mm256_add_ps(__m256 a, __m256 b)
{ return a + b; }
"""
    result = header_entry(text, "_mm256_add_ps")
    assert "Wrong documentation" not in str(result)
    assert result["documented_lane_types"] == [("8", "float")]
    assert result["signature"].endswith("_mm256_add_ps(__m256 a, __m256 b)")
    assert "Adds" in result["header_documentation"]
    assert header_entry(text, "_mm256_invented_ps") is None


def test_header_reference_does_not_treat_a_call_as_declaration():
    assert (
        header_entry("void function() {\n  _mm256_add_ps(a,b);\n}", "_mm256_add_ps") is None
    )
