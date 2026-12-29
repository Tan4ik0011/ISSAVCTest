import sys
from pathlib import Path

import pytest

from Backend.candidate_patch import PatchRejected, validate_candidate
from Backend.numerical_contract import contract

SIMD_SDK = pytest.mark.skipif(
    sys.platform == "win32", reason="SIMD resource headers require the Linux harness"
)


@SIMD_SDK
@pytest.mark.parametrize('mode', [None, 'tolerance'])
@pytest.mark.parametrize('call', [
    '_mm_setcsr(0x8040)', '_mm_getcsr()',
    '_MM_SET_FLUSH_ZERO_MODE(_MM_FLUSH_ZERO_ON)',
    '_MM_SET_ROUNDING_MODE(_MM_ROUND_UP)',
])
def test_fp_control_state_cannot_change_checker_arithmetic(call, mode):
    original = 'void f(float*a,int n){for(int i=0;i<n;++i)a[i]*=1.0f;}'
    candidate = '#include <immintrin.h>\n' + original.replace('{for', '{' + call + ';for')
    with pytest.raises(PatchRejected):
        validate_candidate(original, candidate, contract(mode) if mode else None)


@SIMD_SDK
@pytest.mark.parametrize('setup', [
    'auto _mm_add_ps = _mm_setcsr; _mm_add_ps(0x8040);',
    'auto f = _mm_setcsr; f(0x8040);',
])
def test_fp_state_function_pointer_cannot_hide_behind_allowed_call_name(setup):
    original = 'void f(float*a,int n){for(int i=0;i<n;++i)a[i]*=1.0f;}'
    candidate = '#include <immintrin.h>\n' + original.replace('{for', '{' + setup + 'for')
    with pytest.raises(PatchRejected):
        validate_candidate(original, candidate)


@SIMD_SDK
def test_pure_intrinsic_indirect_call_is_outside_bounded_policy():
    original = 'void f(float*a,int n){for(int i=0;i<n;++i)a[i]+=a[i];}'
    candidate = '''#include <immintrin.h>
void f(float*a,int n){auto _mm_add_pd = _mm_add_ps;
for(int i=0;i+3<n;i+=4){auto v=_mm_loadu_ps(a+i);
_mm_storeu_ps(a+i,_mm_add_pd(v,v));}}'''
    with pytest.raises(PatchRejected, match='Косвенный'):
        validate_candidate(original, candidate)


@pytest.mark.parametrize('mode', [None, 'tolerance'])
@pytest.mark.parametrize('opcode', ['asm', '__asm', '__asm__'])
def test_contextual_inline_assembly_cannot_change_fp_state(opcode, mode):
    from Backend.tsvc_context import split_context
    original = Path('eval/tsvc151/sources/vtv.cpp').read_text(encoding='utf-8')
    prefix, body = split_context(original)
    changed = body.replace('{', '{unsigned csr=0x8040; ' + opcode +
                           '("ldmxcsr %0" :: "m"(csr));', 1)
    with pytest.raises(PatchRejected):
        validate_candidate(original, prefix + changed, contract(mode) if mode else None)


@SIMD_SDK
@pytest.mark.parametrize(
    "dtype,load,operation,store",
    [
        ("float", "_mm_loadu_ps(a)", "_mm_shuffle_ps(v,v,0x1b)", "_mm_storeu_ps"),
        ("double", "_mm_loadu_pd(a)", "_mm_shuffle_pd(v,v,1)", "_mm_storeu_pd"),
        (
            "float", "_mm256_loadu_ps(a)", "_mm256_permute_ps(v,0x1b)",
            "_mm256_storeu_ps",
        ),
        (
            "double", "_mm256_loadu_pd(a)", "_mm256_permute_pd(v,5)",
            "_mm256_storeu_pd",
        ),
        (
            "float", "_mm256_loadu_ps(a)", "_mm256_shuffle_ps(v,v,0x1b)",
            "_mm256_storeu_ps",
        ),
        (
            "double", "_mm256_loadu_pd(a)", "_mm256_shuffle_pd(v,v,5)",
            "_mm256_storeu_pd",
        ),
        ("float", "_mm_loadu_ps(a)", "_mm_permute_ps(v,0x1b)", "_mm_storeu_ps"),
        ("double", "_mm_loadu_pd(a)", "_mm_permute_pd(v,1)", "_mm_storeu_pd"),
        (
            "float", "_mm256_loadu_ps(a)", "_mm256_permute2f128_ps(v,v,0x21)",
            "_mm256_storeu_ps",
        ),
        (
            "double", "_mm256_loadu_pd(a)", "_mm256_permute2f128_pd(v,v,0x21)",
            "_mm256_storeu_pd",
        ),
        (
            "float", "_mm_loadu_ps(a)",
            "_mm_permutevar_ps(v,_mm_set1_epi32(1))", "_mm_storeu_ps",
        ),
        (
            "double", "_mm_loadu_pd(a)",
            "_mm_permutevar_pd(v,_mm_set1_epi32(1))", "_mm_storeu_pd",
        ),
        (
            "float", "_mm256_loadu_ps(a)",
            "_mm256_permutevar_ps(v,_mm256_set1_epi32(1))", "_mm256_storeu_ps",
        ),
        (
            "double", "_mm256_loadu_pd(a)",
            "_mm256_permutevar_pd(v,_mm256_set1_epi32(1))", "_mm256_storeu_pd",
        ),
    ],
)
def test_admitted_public_shuffle_and_permute_macro_lowerings(
    dtype, load, operation, store
):
    original = f"void f({dtype}*a,int n){{for(int i=0;i<n;++i)a[i]=a[i];}}"
    candidate = (
        "#include <immintrin.h>\n"
        f"void f({dtype}*a,int n){{if(n>=8){{auto v={load};"
        f"auto result={operation};{store}(a,result);}}}}"
    )
    assert validate_candidate(original, candidate) == []


@SIMD_SDK
@pytest.mark.parametrize("width", ["", "256"])
@pytest.mark.parametrize("dtype", ["ps", "pd"])
@pytest.mark.parametrize(
    "operation", ["fmadd", "fmsub", "fnmadd", "fnmsub", "fmaddsub", "fmsubadd"]
)
def test_fma_requires_an_exact_validated_tolerance_contract(operation, width, dtype):
    scalar = "float" if dtype == "ps" else "double"
    original = f"void f({scalar}*a,int n){{for(int i=0;i<n;++i)a[i]=a[i]*a[i]+a[i];}}"
    candidate = (
        f"#include <immintrin.h>\nvoid f({scalar}*a,int n){{if(n>=8){{"
        f"auto v=_mm{width}_loadu_{dtype}(a);"
        f"_mm{width}_storeu_{dtype}(a,_mm{width}_{operation}_{dtype}(v,v,v));}}}}"
    )
    with pytest.raises(PatchRejected):
        validate_candidate(original, candidate)
    with pytest.raises(PatchRejected):
        validate_candidate(original, candidate, contract("strict"))
    assert validate_candidate(original, candidate, contract("tolerance")) == []


@SIMD_SDK
@pytest.mark.parametrize("dtype", ["ss", "sd"])
@pytest.mark.parametrize("operation", ["fmadd", "fmsub", "fnmadd", "fnmsub"])
def test_scalar_fma_has_the_same_frozen_contract_gate(operation, dtype):
    scalar = "float" if dtype == "ss" else "double"
    original = f"void f({scalar}*a,int n){{for(int i=0;i<n;++i)a[i]+=1;}}"
    candidate = (
        f"#include <immintrin.h>\nvoid f({scalar}*a,int n){{if(n>=1){{"
        f"auto v=_mm_load_{dtype}(a);"
        f"_mm_store_{dtype}(a,_mm_{operation}_{dtype}(v,v,v));}}}}"
    )
    with pytest.raises(PatchRejected):
        validate_candidate(original, candidate)
    assert validate_candidate(original, candidate, contract("tolerance")) == []


@SIMD_SDK
@pytest.mark.parametrize(
    "width,operation",
    [
        ("", "shuffle_epi32(v,0x1b)"),
        ("256", "shuffle_epi32(v,0x1b)"),
        ("", "shufflehi_epi16(v,0x1b)"),
        ("256", "shufflehi_epi16(v,0x1b)"),
        ("", "shufflelo_epi16(v,0x1b)"),
        ("256", "shufflelo_epi16(v,0x1b)"),
        ("256", "permute2f128_si256(v,v,0x21)"),
        ("256", "permute2x128_si256(v,v,0x21)"),
    ],
)
def test_integer_shuffle_and_permute_macro_lowerings(width, operation):
    vector = "__m256i" if width == "256" else "__m128i"
    suffix = "si256" if width == "256" else "si128"
    original = "void f(int*a,int n){for(int i=0;i<n;++i)a[i]+=1;}"
    candidate = (
        "#include <immintrin.h>\nvoid f(int*a,int n){if(n>=8){"
        f"auto v=_mm{width}_loadu_{suffix}((const {vector}*)a);"
        f"auto result=_mm{width}_{operation};"
        f"_mm{width}_storeu_{suffix}(({vector}*)a,result);}}}}"
    )
    assert validate_candidate(original, candidate) == []


@pytest.mark.parametrize("numeric", [{}, {"mode": "tolerance"}, True])
def test_arbitrary_numeric_switches_cannot_enable_fma_or_other_policy_relaxation(numeric):
    original = "void f(float*a,int n){for(int i=0;i<n;++i)a[i]+=1.0f;}"
    with pytest.raises(PatchRejected):
        validate_candidate(original, original, numeric)


def test_modified_frozen_tolerance_contract_is_rejected():
    numeric = contract("tolerance")
    numeric["zero"] = "ignore zero sign"
    original = "void f(float*a,int n){for(int i=0;i<n;++i)a[i]+=1.0f;}"
    with pytest.raises(PatchRejected):
        validate_candidate(original, original, numeric)


@pytest.mark.parametrize(
    "call", ["__builtin_trap()", "__builtin_popcount(n)", "__builtin_ia32_rdtsc()"]
)
def test_tolerance_does_not_admit_arbitrary_compiler_builtins(call):
    original = "void f(float*a,int n){for(int i=0;i<n;++i)a[i]+=1.0f;}"
    candidate = "void f(float*a,int n){" + call + ";}"
    with pytest.raises(PatchRejected):
        validate_candidate(original, candidate, contract("tolerance"))
