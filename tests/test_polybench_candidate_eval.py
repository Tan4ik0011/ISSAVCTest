from subprocess import CompletedProcess

from eval.verify_polybench_candidates import (
    _march,
    _sanitizer_status,
    compare_polybench_output,
)


def test_polybench_output_exact_match() -> None:
    assert compare_polybench_output(
        "==BEGIN DUMP_ARRAYS==\n1.0 2.0\n",
        "==BEGIN DUMP_ARRAYS==\n1.0 2.0\n",
        relative_tolerance=0.0,
    ) == (True, "equivalent")


def test_polybench_output_reduction_tolerance() -> None:
    passed, reason = compare_polybench_output(
        "1.0000000000 -2.0 nan inf -inf",
        "1.0000000001 -2.0 nan inf -inf",
        relative_tolerance=1e-8,
    )
    assert passed, reason


def test_polybench_output_rejects_numeric_mismatch() -> None:
    passed, reason = compare_polybench_output(
        "1.0 2.0", "1.0 3.0", relative_tolerance=0.0,
    )
    assert not passed
    assert reason.startswith("numeric_mismatch:1")


def test_polybench_output_rejects_missing_values() -> None:
    assert compare_polybench_output(
        "1.0 2.0", "1.0", relative_tolerance=0.0,
    ) == (False, "value_count:2!=1")


def test_polybench_fixed_avx2_isa_excludes_native_target_selection() -> None:
    assert _march("avx2") == "-march=x86-64-v3"


def test_sanitizer_failure_is_not_misattributed_to_candidate() -> None:
    compiled = {"ok": True, "diagnostic": ""}
    assert _sanitizer_status(
        {"ok": False, "diagnostic": "cannot find libclang_rt.asan-x86_64.a"},
        None,
    ) == "infrastructure_failed"
    assert _sanitizer_status(
        compiled, CompletedProcess([], -11, "", "AddressSanitizer:DEADLYSIGNAL"),
    ) == "unresolved_runtime_failure"
    assert _sanitizer_status(
        compiled, CompletedProcess([], 124, "", "execution_timeout:30"),
    ) == "timeout"
    assert _sanitizer_status(
        compiled, CompletedProcess([], 1, "", "ERROR: AddressSanitizer: heap-buffer-overflow"),
    ) == "candidate_failed"
