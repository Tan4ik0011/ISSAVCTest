from eval.verify_polybench_candidates import compare_polybench_output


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
