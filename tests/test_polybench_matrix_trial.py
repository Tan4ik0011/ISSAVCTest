import pytest

from eval.polybench_matrix_trial import (
    assembly_inventory,
    compare_outputs,
    instrument,
    instrument_timer,
    output_values,
)


def test_timer_replaces_only_upstream_clock_and_requires_unique_function():
    source = "static\ndouble rtclock()\n{\n return 0;\n}\nvoid unchanged(){}"
    changed = instrument_timer(source)
    assert "CLOCK_MONOTONIC" in changed and "tv_nsec" in changed
    assert "void unchanged(){}" in changed
    with pytest.raises(ValueError):
        instrument_timer("void unchanged(){}")


def dump(values):
    return (
        "==BEGIN DUMP_ARRAYS==\nbegin dump: C\n"
        + values
        + "\nend dump: C\n==END   DUMP_ARRAYS=="
    )


def test_hex_comparison_keeps_float_rounding_sign_zero_nan_and_infinity():
    assert compare_outputs(dump("0x1.000002p+0 nan -inf"), dump("0x1.000002p+0 -nan -inf"))[
        "passed"
    ]
    assert not compare_outputs(dump("-0x0p+0"), dump("0x0p+0"))["passed"]
    assert not compare_outputs(dump("0x1.000002p+0"), dump("0x1p+0"))["passed"]
    assert not compare_outputs(dump("inf"), dump("-inf"))["passed"]


def test_missing_or_incomplete_dumps_never_pass():
    with pytest.raises(ValueError):
        output_values("0x1p+0")
    with pytest.raises(ValueError):
        output_values(dump(""))
    assert not compare_outputs(dump("0x1p+0"), dump("0x1p+0 0x2p+0"))["passed"]


def test_instrumentation_changes_only_print_format_and_target_call_boundary():
    source = (
        "static void kernel_gemm(int n){ C[0]=A[0]+B[0]; } "
        "fprintf(stderr, DATA_PRINTF_MODIFIER,C[0]);"
    )
    changed = instrument(source)
    assert "C[0]=A[0]+B[0];" in changed
    assert '"%a "' in changed
    assert "__attribute__((noinline)) void kernel_gemm" in changed


def test_simd_inventory_excludes_helpers_and_scalar_instructions(tmp_path):
    asm = tmp_path / "target.s"
    asm.write_text(
        "helper:\n vaddps %ymm0,%ymm1,%ymm2\n.size helper,.-helper\n"
        "kernel_gemm:\n vaddss %xmm0,%xmm1,%xmm2\n.size kernel_gemm,.-kernel_gemm\n"
    )
    assert assembly_inventory(asm)["packed_compute_count"] == 0


def test_all_main_arrays_including_unprinted_inputs_are_observed_and_profiled():
    source = (
        "void kernel_x(){ } int main(){ "
        "POLYBENCH_2D_ARRAY_DECL(A,DATA_TYPE,N,M,n,m); "
        "POLYBENCH_1D_ARRAY_DECL(x,DATA_TYPE,N,n); "
        "polybench_start_instruments; polybench_print_instruments; "
        "fprintf(stderr,DATA_PRINTF_MODIFIER,x[0]); }"
    )
    transformed = instrument(source)
    assert "ISAC_ALL_BEGIN" in transformed
    assert "(POLYBENCH_ARRAY(A))[isac_idx_0][isac_idx_1]" in transformed
    assert "(POLYBENCH_ARRAY(x))[isac_idx_0]" in transformed
    assert "ISAC_INPUT_PROFILE == 1" in transformed
    assert transformed.index("ISAC_ALL_BEGIN") > transformed.index(
        "polybench_print_instruments;"
    )


def test_all_array_section_excludes_legacy_partial_output():
    first = dump("0x1p+0") + "\nISAC_ALL_BEGIN\n0x2p+0\nISAC_ALL_END\n"
    second = dump("0x9p+0") + "\nISAC_ALL_BEGIN\n0x2p+0\nISAC_ALL_END\n"
    assert compare_outputs(first, second)["passed"]
