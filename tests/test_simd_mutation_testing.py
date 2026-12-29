import os
import shutil

import pytest

from Backend.verification.simd_mutation_testing import (
    VECTORIZE_DISABLE,
    evaluate_simd_loss_mutations,
    simd_loss_mutants,
)

SOURCE = """void kernel(int n, float *a, float *b, float *c) {
  for (int i = 0; i < n; ++i) {
    a[i] += b[i] * c[i];
  }
  for (int j = 0; j < n; ++j) {
    b[j] += c[j] * c[j];
  }
}
"""

FIXED_SOURCE = """void kernel(
    float *__restrict a, float *__restrict b, float *__restrict c
) {
  const int n = 32;
  for (int i = 0; i < n; ++i) {
    a[i] += b[i] * c[i];
  }
  for (int j = 0; j < n; ++j) {
    b[j] += c[j] * c[j];
  }
}
"""


def attribution(expression_id, destination, vectorized, *, status="resolved"):
    return {
        "expression_id": expression_id,
        "semantic_key": destination,
        "destination": destination,
        "status": status,
        "vectorized": vectorized,
        "reason": "source_ir_machine_agree" if status == "resolved" else "ambiguous",
        "source": None,
        "ir_instructions": [],
        "machine_instructions": [],
    }


def report(*, disabled=False, baseline_status="completed"):
    return {
        "compiler": "Clang",
        "function": "kernel",
        "status": baseline_status,
        "source_sha256": "f" * 64,
        "effects": [
            {"expression_id": "expr_a", "loop_id": "kernel.cpp:2:3"},
            {"expression_id": "expr_b", "loop_id": "kernel.cpp:5:3"},
        ],
        "attributions": [
            attribution("expr_a", "a", not disabled),
            attribution("expr_b", "b", False),
        ],
    }


def test_mutant_targets_only_resolved_vectorized_loop_and_preserves_ids():
    mutants = simd_loss_mutants(SOURCE, report())
    assert len(mutants) == 1
    mutant = mutants[0]
    assert mutant["loop_id"] == "kernel.cpp:2:3"
    assert mutant["target_expression_ids"] == ["expr_a"]
    assert mutant["scoped_expression_ids"] == ["expr_a"]
    assert mutant["source"].splitlines()[1].strip() == VECTORIZE_DISABLE
    assert mutant["source_sha256"] != report()["source_sha256"]


def test_mutation_evaluation_confirms_simd_loss_for_same_expression():
    calls = []

    def builder(source, function, *, flags, timeout):
        calls.append((source, function, flags, timeout))
        return report(disabled=VECTORIZE_DISABLE in source)

    result = evaluate_simd_loss_mutations(SOURCE, "kernel", builder=builder)
    assert len(calls) == 2
    assert result["status"] == "completed"
    assert result["summary"] == {
        "generated": 1,
        "confirmed": 1,
        "partial": 0,
        "not_confirmed": 0,
        "unknown": 0,
        "lost_expressions": 1,
    }
    mutation = result["mutations"][0]
    assert mutation["status"] == "confirmed"
    assert mutation["transitions"]["expr_a"]["transition"] == "lost"
    assert "expr_b" not in mutation["transitions"]
    assert "source" not in mutation


def test_retained_simd_is_not_misreported_as_successful_mutation():
    def builder(*_args, **_kwargs):
        return report()

    result = evaluate_simd_loss_mutations(SOURCE, "kernel", builder=builder)
    assert result["mutations"][0]["status"] == "not_confirmed"
    assert result["mutations"][0]["transitions"]["expr_a"]["transition"] == "retained"
    assert result["summary"]["lost_expressions"] == 0


def test_unknown_baseline_generates_no_guessed_mutants():
    calls = []

    def builder(*args, **_kwargs):
        calls.append(args)
        return report(baseline_status="unknown")

    result = evaluate_simd_loss_mutations(SOURCE, "kernel", builder=builder)
    assert len(calls) == 1
    assert result["status"] == "unknown"
    assert result["mutations"] == []
    assert result["summary"]["generated"] == 0


def test_failed_mutant_build_is_scoped_unknown():
    def builder(source, _function, *, flags, timeout):
        del flags, timeout
        if VECTORIZE_DISABLE in source:
            raise RuntimeError("compiler unavailable")
        return report()

    result = evaluate_simd_loss_mutations(SOURCE, "kernel", builder=builder)
    mutation = result["mutations"][0]
    assert mutation["status"] == "unknown"
    assert mutation["after"] is None
    assert mutation["reason"] == "compiler unavailable"
    assert mutation["transitions"]["expr_a"] == {
        "transition": "unknown",
        "reason": "native_mutation_provenance_unavailable",
    }


@pytest.mark.integration
@pytest.mark.skipif(
    os.name != "posix" or not shutil.which("clang++") or not shutil.which("objdump"),
    reason="native Clang/ELF toolchain is required",
)
def test_native_simd_loss_mutation():
    import clang.cindex

    from Backend.analyzer import setup_clang

    setup_clang()
    try:
        clang.cindex.Index.create()
    except clang.cindex.LibclangError:
        pytest.skip("working libclang is required")
    result = evaluate_simd_loss_mutations(FIXED_SOURCE, "kernel", timeout=60)
    assert result["baseline"]["status"] == "completed"
    assert result["mutations"]
    assert all(item["status"] == "confirmed" for item in result["mutations"])
    assert result["summary"]["lost_expressions"] >= 1
