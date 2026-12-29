from pathlib import Path

import pytest

from Backend.guarded_effect_ir import audit_candidate, extract_source

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "eval/tsvc151/sources/s271.cpp").read_text(encoding="utf-8")
CANDIDATE = "#include <immintrin.h>\n" + SOURCE.split("float s271(")[0] + """
float s271(int n, void* arg_info) {
  real_t* va = a;
  real_t* vb = b;
  real_t* vc = c;
  int n8 = n / 8;
  for (int i = 0; i < n8; i++) {
    __m256 va_vec = _mm256_loadu_ps(va + i * 8);
    __m256 vb_vec = _mm256_loadu_ps(vb + i * 8);
    __m256 vc_vec = _mm256_loadu_ps(vc + i * 8);
    __m256 zero_vec = _mm256_set1_ps(0.0f);
    __m256 mask = _mm256_cmp_ps(vb_vec, zero_vec, _CMP_GT_OQ);
    __m256 prod = _mm256_mul_ps(vb_vec, vc_vec);
    __m256 sum = _mm256_add_ps(va_vec, prod);
    __m256 res = _mm256_blendv_ps(va_vec, sum, mask);
    _mm256_storeu_ps(va + i * 8, res);
  }
  tsvc_observed_scalar = 0.;
  return 0.;
}
"""


def test_source_binds_conditional_update_to_old_value():
    result = extract_source(SOURCE)
    assert result["status"] == "supported"
    assert result["effect"] == {
        "output": "a",
        "predicate": ["gt", ["load", "b"], ["fp32", "00000000"]],
        "active": ["add", ["load", "a"], ["mul", ["load", "b"], ["load", "c"]]],
        "inactive": ["load", "a"],
    }


def test_successful_local_9b_code_is_independently_verified():
    result = audit_candidate(SOURCE, CANDIDATE)
    assert result["status"] == "verified", result
    assert result["formal_proof"] is False


@pytest.mark.parametrize("before,after", [
    ("_mm256_blendv_ps(va_vec, sum, mask)", "_mm256_blendv_ps(sum, va_vec, mask)"),
    ("_CMP_GT_OQ", "_CMP_LT_OQ"),
])
def test_wrong_selection_has_a_real_distinguishing_input(before, after):
    result = audit_candidate(SOURCE, CANDIDATE.replace(before, after))
    assert result["status"] == "rejected", result
    assert result.get("counterexample")


@pytest.mark.parametrize("before,after", [
    ("int n8 = n / 8", "int n8 = n / 8 + 1"),
    ("i * 8", "i * 8 + 1"),
    ("i++", "i += 2"),
    ("tsvc_observed_scalar = 0.", "tsvc_observed_scalar = 1."),
    ("return 0.", "return 1."),
    ("real_t* va = a", "real_t* va = b"),
])
def test_unproved_bounds_bindings_or_observation_never_pass(before, after):
    result = audit_candidate(SOURCE, CANDIDATE.replace(before, after))
    assert result["status"] != "verified", result


def test_unrelated_standalone_pointer_alias_claim_is_not_inferred():
    source = "void f(float*a,float*b,int n){for(int i=0;i<n;i++)if(b[i]>0)a[i]+=b[i];}"
    assert extract_source(source)["status"] == "unsupported"


def test_extra_observable_initializer_is_not_discarded():
    candidate = CANDIDATE.replace("real_t* va = a;", "real_t* va = a; int bad=(a[0]=0);")
    assert audit_candidate(SOURCE, candidate)["status"] != "verified"


def test_alternative_negative_zero_identity_remains_unsupported():
    candidate = CANDIDATE.replace(
        "__m256 res = _mm256_blendv_ps(va_vec, sum, mask);",
        "__m256 res = _mm256_add_ps(va_vec, _mm256_or_ps("
        "_mm256_and_ps(mask, prod), _mm256_andnot_ps(mask, "
        "_mm256_set1_ps(-0.0f))));",
    )
    assert audit_candidate(SOURCE, candidate)["status"] == "unsupported"


def test_macro_cannot_change_the_meaning_hidden_behind_intrinsic_spelling():
    candidate = CANDIDATE.replace(
        "float s271(int n, void* arg_info) {",
        "float s271(int n, void* arg_info) {\n"
        "#define _mm256_mul_ps(x,y) _mm256_add_ps(x,y)\n",
    )
    assert audit_candidate(SOURCE, candidate)["status"] != "verified"


def test_anonymous_induction_cast_cannot_make_step_look_unchanged():
    candidate = CANDIDATE.replace("i++", "i+=16")
    assert audit_candidate(SOURCE, candidate)["status"] != "verified"


@pytest.mark.parametrize("case,comparison", [
    ("s2711", "_mm256_cmp_ps(vb_vec, zero_vec, _CMP_NEQ_UQ)"),
    ("s2712", "_mm256_cmp_ps(va_vec, vb_vec, _CMP_GT_OQ)"),
])
def test_other_pinned_predicates_have_no_function_name_rules(case, comparison):
    source = (ROOT / f"eval/tsvc151/sources/{case}.cpp").read_text(encoding="utf-8")
    candidate = CANDIDATE.replace("float s271(", f"float {case}(").replace(
        "_mm256_cmp_ps(vb_vec, zero_vec, _CMP_GT_OQ)", comparison
    )
    assert extract_source(source)["status"] == "supported"
    assert audit_candidate(source, candidate)["status"] == "verified"


def test_function_attributes_cannot_be_ignored_by_the_effect_certificate():
    candidate = CANDIDATE.replace("float s271(", "[[gnu::const]] float s271(")
    assert audit_candidate(SOURCE, candidate)["status"] != "verified"
