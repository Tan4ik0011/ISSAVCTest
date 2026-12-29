from pathlib import Path

import pytest

from Backend.candidate_qualification import transformation_scope
from Backend.structural_audit import audit, identical_pointwise_iteration
from Backend.tsvc_context import contract

DOMAIN = {"size_parameter": "n", "size_domain": "non-negative sizes"}
SOURCE = "void f(float*a,int n){for(int i=0;i<n;++i)a[i]*=2.0f;}"
UNROLL = """void f(float*a,int n){int j=0;
for(;j<=n-2;j+=2){a[j]*=2.0f;a[j+1]*=2.0f;}
for(;j<n;++j)a[j]*=2.0f;}"""


@pytest.mark.parametrize(
    "dtype", ["int", "short", "bool", "unsigned char", "unsigned int", "long long"]
)
def test_fission_never_erases_a_local_float_to_integer_conversion(dtype):
    source = """void f(float* __restrict a,float* __restrict b,int n){
    for(int i=0;i<n;++i){a[i]=(float)(float)b[i];a[i]*=2.0f;}}"""
    candidate = """void f(float* __restrict a,float* __restrict b,int n){
    for(int j=0;j<n;++j){TYPE t=b[j];a[j]=(float)t;}
    for(int k=0;k<n;++k)a[k]*=2.0f;}""".replace("TYPE", dtype)
    # b[0]=0.75 produces 1.5 in the source, but truncation (or bool conversion)
    # changes the result. This tests the certificate without executing UB.
    assert audit(source, candidate, DOMAIN)["decision"] == "needs_review"


@pytest.mark.parametrize("dtype", ["int", "short", "bool", "unsigned char"])
def test_cosmetic_trace_never_erases_a_local_narrowing_conversion(dtype):
    source = "void f(float*a,int n){for(int i=0;i<n;++i)a[i]=(float)(float)a[i];}"
    candidate = (
        "void f(float*a,int n){for(int i=0;i<n;++i){"
        + dtype + " t=a[i];a[i]=(float)t;}}"
    )
    assert not identical_pointwise_iteration(source, candidate)
    assert transformation_scope(source, candidate) == "changed_loop_code"


@pytest.mark.parametrize("location", ["source", "bulk", "tail", "initializer"])
def test_unrolling_checks_intermediate_integer_arithmetic_before_affine_cancellation(
    location,
):
    source, candidate = SOURCE, UNROLL
    if location == "source":
        source = source.replace("a[i]", "a[i+2147483647-2147483647]")
    elif location == "bulk":
        candidate = candidate.replace("a[j+1]", "a[j+1+2147483647-2147483647]")
    elif location == "tail":
        candidate = candidate.replace("j<n;++j)a[j]", "j<n;++j)a[j+2147483647-2147483647]")
    else:
        candidate = candidate.replace("int j=0", "int j=2147483647+1-2147483647-1")
    proof = audit(source, candidate, DOMAIN)
    assert proof["decision"] == "needs_review"
    assert "overflow" in proof["reason"]


def test_cosmetic_trace_rejects_cancelled_address_overflow():
    candidate = SOURCE.replace("a[i]", "a[i+2147483647-2147483647]")
    assert not identical_pointwise_iteration(SOURCE, candidate)


@pytest.mark.parametrize(
    "pointer", ["a+(j+2147483647-2147483647)", "a+j+2147483647-2147483647"]
)
def test_simd_pointer_offsets_do_not_hide_unsafe_intermediate_arithmetic(pointer):
    source = Path("eval/tsvc151/sources/vtv.cpp").read_text(encoding="utf-8")
    start = source.index("for (int i = 0; i < n; i++) {")
    end = source.index("tsvc_observed_scalar", start)
    loop = """for(int j=0;j<n;j+=8){
    __m256 v=_mm256_mul_ps(_mm256_loadu_ps(POINTER),_mm256_loadu_ps(b+j));
    _mm256_storeu_ps(a+j,v);}\n""".replace("POINTER", pointer)
    candidate = "#include <immintrin.h>\n" + source[:start] + loop + source[end:]
    reference = candidate.replace(pointer, "a+j")
    if audit(source, reference, contract(source))["decision"] != "accepted":
        pytest.skip("The platform libclang cannot parse the existing SIMD reference")
    proof = audit(source, candidate, contract(source))
    assert proof["decision"] == "needs_review"
    assert "overflow" in proof["reason"] or "allocation domain" in proof["reason"]


def test_supported_float_temporaries_and_safe_unrolled_offsets_remain_accepted():
    candidate = UNROLL.replace("a[j]*=2.0f;", "float v=a[j];a[j]=v*2.0f;", 1)
    assert audit(SOURCE, candidate, DOMAIN)["decision"] == "accepted"
