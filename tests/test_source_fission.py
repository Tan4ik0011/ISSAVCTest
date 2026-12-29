import json
from pathlib import Path

import pytest

from Backend.verification.experiment_matrix import run_matrix
from Backend.verification.fission_certificate import certify_fission

ROOT = Path(__file__).resolve().parents[1]


def _certificate(original_body: str, candidate_body: str, prefix: str = "") -> dict:
    signature = "void kernel(double *a, double *b, int n) {\n"
    original = prefix + signature + original_body + "\n}\n"
    candidate = prefix + signature + candidate_body + "\n}\n"
    return certify_fission(original, candidate)


def test_zero_store_fission_is_verified_with_arithmetic_alias_cast():
    result = _certificate(
        "  for (int i = 0; i < n; ++i) {\n    a[i] = Real_t(0.0);\n    b[i] = 0.0;\n  }",
        "  for (int i = 0; i < n; ++i) { a[i] = Real_t(0.0); }\n"
        "  for (int i = 0; i < n; ++i) { b[i] = 0.0; }",
        "using Real_t = double;\n",
    )
    assert result["status"] == "verified"
    assert result["reason"] == "zero_store_fission_preserves_final_state"
    assert result["source_schedule"]["groups"] == [[0], [1]]
    assert result["formal_proof"] is False


def test_volatile_and_user_defined_zero_casts_do_not_get_zero_proof():
    volatile_loop = _certificate(
        "  for (int i = 0; i < n; ++i) {\n"
        "    *((volatile double*)a + i) = 0.0;\n"
        "    b[i] = 0.0;\n"
        "  }",
        "  for (int i = 0; i < n; ++i) { *((volatile double*)a + i) = 0.0; }\n"
        "  for (int i = 0; i < n; ++i) { b[i] = 0.0; }",
    )
    assert volatile_loop["source_schedule"]["status"] == "unknown"
    user_type = _certificate(
        "  for (int i = 0; i < n; ++i) { a[i] = UserType(0.0); b[i] = 0.0; }",
        "  for (int i = 0; i < n; ++i) { a[i] = UserType(0.0); }\n"
        "  for (int i = 0; i < n; ++i) { b[i] = 0.0; }",
        "struct UserType { UserType(double); operator double() const; };\n",
    )
    assert user_type["source_schedule"]["status"] == "unknown"

    user_destination_original = (
        "struct UserType { UserType(double); };\n"
        "void kernel(UserType *a, double *b, int n) {\n"
        "  for (int i = 0; i < n; ++i) { a[i] = 0.0; b[i] = 0.0; }\n"
        "}\n"
    )
    user_destination_candidate = user_destination_original.replace(
        "a[i] = 0.0; b[i] = 0.0;",
        "a[i] = 0.0; }\n  for (int i = 0; i < n; ++i) { b[i] = 0.0;",
    )
    user_destination = certify_fission(
        user_destination_original, user_destination_candidate
    )
    assert user_destination["source_schedule"]["status"] == "unknown"


def test_alias_sensitive_reordering_is_rejected_but_restrict_is_not_aliased():
    original = (
        "  for (int i = 0; i < n; ++i) {\n    a[i] = 1.0;\n    b[i] = a[i] + 2.0;\n  }"
    )
    reversed_passes = (
        "  for (int i = 0; i < n; ++i) { b[i] = a[i] + 2.0; }\n"
        "  for (int i = 0; i < n; ++i) { a[i] = 1.0; }"
    )
    result = _certificate(original, reversed_passes)
    assert result["status"] == "rejected"
    counterexample = result["source_schedule"]["counterexample"]
    assert counterexample["kind"] == "unrestricted_same_cell_read_write_reordering"
    assert counterexample["index"] == "i"

    cross_array = original.replace("b[i] = a[i]", "b[i] = external[i]")
    cross_candidate = reversed_passes.replace("b[i] = a[i]", "b[i] = external[i]")

    def three_parameter(body: str, qualifier: str = "") -> str:
        return (
            f"void kernel(double *{qualifier} a, double *{qualifier} b, "
            f"double *{qualifier} external, int n) {{\n" + body + "\n}\n"
        )

    unrestricted = certify_fission(
        three_parameter(cross_array), three_parameter(cross_candidate)
    )
    assert unrestricted["status"] == "rejected"

    restricted_result = certify_fission(
        three_parameter(cross_array, "__restrict"),
        three_parameter(cross_candidate, "__restrict"),
    )
    assert restricted_result["source_schedule"]["status"] == "unknown"


def test_loop_carried_scalar_index_update_cannot_move_to_another_pass():
    result = _certificate(
        "  int index = 0;\n"
        "  for (int i = 0; i < n; ++i) {\n"
        "    a[index] = b[index];\n"
        "    index += 2;\n"
        "  }",
        "  int index = 0;\n"
        "  for (int i = 0; i < n; ++i) { a[index] = b[index]; }\n"
        "  for (int i = 0; i < n; ++i) { index += 2; }",
    )
    assert result["status"] == "rejected"
    counterexample = result["source_schedule"]["counterexample"]
    assert {
        key: counterexample[key]
        for key in (
            "kind",
            "scalar",
            "reader_statement",
            "update_statement",
            "reader_pass",
            "update_pass",
        )
    } == {
        "kind": "loop_carried_scalar_update_separated",
        "scalar": "index",
        "reader_statement": 0,
        "update_statement": 1,
        "reader_pass": 0,
        "update_pass": 1,
    }
    assert counterexample["input"]["n"] == 2
    assert counterexample["observed_difference"]["updated_scalar"] == 2


def test_changed_code_outside_zero_loop_is_not_certified_by_schedule_proof():
    result = _certificate(
        "  for (int i = 0; i < n; ++i) { a[i] = 0.0; b[i] = 0.0; }",
        "  n = 0;\n"
        "  for (int i = 0; i < n; ++i) { a[i] = 0.0; }\n"
        "  for (int i = 0; i < n; ++i) { b[i] = 0.0; }",
    )
    assert result.get("source_schedule", {}).get("recognized") is not True
    assert result["status"] != "verified"


def test_tokenization_change_outside_zero_loop_is_not_hidden():
    result = _certificate(
        "  int x = 0;\n"
        "  int y = 0;\n"
        "  int z = x + ++y;\n"
        "  (void)z;\n"
        "  for (int i = 0; i < n; ++i) { a[i] = 0.0; b[i] = 0.0; }",
        "  int x = 0;\n"
        "  int y = 0;\n"
        "  int z = x++ + y;\n"
        "  (void)z;\n"
        "  for (int i = 0; i < n; ++i) { a[i] = 0.0; }\n"
        "  for (int i = 0; i < n; ++i) { b[i] = 0.0; }",
    )
    assert result.get("source_schedule", {}).get("recognized") is not True
    assert result["status"] != "verified"


def test_namespace_and_explicit_target_with_helpers_are_supported():
    original = (
        "namespace example {\n"
        "void helper() {}\n"
        "void kernel(double *a, double *b, int n) {\n"
        "  for (int i = 0; i < n; ++i) { a[i] = 0.0; b[i] = 0.0; }\n"
        "}\n"
        "}\n"
    )
    candidate = (
        "namespace example {\n"
        "void helper() {}\n"
        "void kernel(double *a, double *b, int n) {\n"
        "  for (int i = 0; i < n; ++i) { a[i] = 0.0; }\n"
        "  for (int i = 0; i < n; ++i) { b[i] = 0.0; }\n"
        "}\n"
        "}\n"
    )
    result = certify_fission(original, candidate, function="kernel")
    assert result["status"] == "verified"
    assert result["source_schedule"]["recognized"] is True
    assert result["source_schedule"]["status"] == "verified"


@pytest.mark.parametrize(
    ("corpus", "saved"),
    [
        ("eval/expression_study/corpus.json", "eval/expression_study/results/matrix.json"),
        (
            "eval/expression_study/real_corpus.json",
            "eval/expression_study/results_real/matrix.json",
        ),
    ],
)
def test_source_schedule_fallback_preserves_v1_v2_decisions(corpus, saved):
    previous = json.loads((ROOT / saved).read_text(encoding="utf-8"))
    current = run_matrix(ROOT / corpus)
    before = {
        record["case_id"]: record["certificate"]["status"] for record in previous["records"]
    }
    after = {
        record["case_id"]: record["certificate"]["status"] for record in current["records"]
    }
    assert after == before


def test_zero_store_index_must_not_read_memory_or_scalars():
    result = _certificate(
        "  for (int i = 0; i < n; ++i) {\n    a[i] = 0.0;\n    b[*a] = 0.0;\n  }",
        "  for (int i = 0; i < n; ++i) { b[*a] = 0.0; }\n"
        "  for (int i = 0; i < n; ++i) { a[i] = 0.0; }",
    )
    assert result["source_schedule"]["recognized"] is True
    assert result["status"] == "unknown"
    assert result["status"] != "verified"


@pytest.mark.parametrize(
    "index", ["a[0]", "*a", "k", "i + k", "offset(i)", "i++", "++i", "i--"]
)
def test_zero_store_index_rejects_unproved_dependencies(index):
    result = _certificate(
        "  int k = 1;\n"
        "  for (int i = 0; i < n; ++i) {\n"
        f"    a[i] = 0.0; b[{index}] = 0.0;\n"
        "  }",
        "  int k = 1;\n"
        f"  for (int i = 0; i < n; ++i) {{ b[{index}] = 0.0; }}\n"
        "  for (int i = 0; i < n; ++i) { a[i] = 0.0; }",
    )
    assert result["status"] == "unknown"


@pytest.mark.parametrize("index", ["i", "2 * i + 1", "(i + 1) * 3"])
def test_zero_store_index_accepts_pure_induction_arithmetic(index):
    result = _certificate(
        f"  for (int i = 0; i < n; ++i) {{ a[{index}] = 0.0; b[i] = 0.0; }}",
        f"  for (int i = 0; i < n; ++i) {{ a[{index}] = 0.0; }}\n"
        "  for (int i = 0; i < n; ++i) { b[i] = 0.0; }",
    )
    assert result["status"] == "verified"


@pytest.mark.parametrize(
    ("initial", "update"),
    [("1", "k *= 1;"), ("0", "k += 0;"), ("3", "k -= 0;"), ("2", "k /= 1;")],
)
def test_identity_scalar_recurrence_is_not_rejected(initial, update):
    result = _certificate(
        f"  int k = {initial};\n"
        "  for (int i = 0; i < n; ++i) {\n"
        "    a[i] = k;\n"
        f"    {update}\n"
        "  }",
        f"  int k = {initial};\n"
        "  for (int i = 0; i < n; ++i) { a[i] = k; }\n"
        f"  for (int i = 0; i < n; ++i) {{ {update} }}",
    )
    assert result["status"] == "unknown"
    assert result["status"] != "rejected"


def test_zero_store_requires_a_stable_by_value_loop_bound():
    original = (
        "int n = 2;\n"
        "void kernel(double *a, double *b) {\n"
        "  for (int i = 0; i < n; ++i) { a[i] = 0.0; b[i] = 0.0; }\n"
        "}\n"
    )
    candidate = original.replace(
        "a[i] = 0.0; b[i] = 0.0;",
        "a[i] = 0.0; }\n  for (int i = 0; i < n; ++i) { b[i] = 0.0;",
    )
    assert certify_fission(original, candidate)["status"] == "unknown"


@pytest.mark.parametrize("update", ["k /= 0;", "k += delta;", "k += 2147483647;"])
def test_unproved_scalar_update_is_not_a_counterexample(update):
    result = _certificate(
        "  int k = 1;\n  int delta = 1;\n"
        "  for (int i = 0; i < n; ++i) { a[i] = k; " + update + " }",
        "  int k = 1;\n  int delta = 1;\n"
        "  for (int i = 0; i < n; ++i) { a[i] = k; }\n"
        f"  for (int i = 0; i < n; ++i) {{ {update} }}",
    )
    assert result["status"] == "unknown"


def test_masked_reads_and_later_overwrites_are_not_rejected():
    masked_read = _certificate(
        "  for (int i = 0; i < n; ++i) { a[i] = 1.0; b[i] = 0.0 * a[i]; }",
        "  for (int i = 0; i < n; ++i) { b[i] = 0.0 * a[i]; }\n"
        "  for (int i = 0; i < n; ++i) { a[i] = 1.0; }",
    )
    assert masked_read["status"] == "unknown"

    masked_scalar = _certificate(
        "  int k = 1;\n  for (int i = 0; i < n; ++i) { a[i] = 0 * k; k += 1; }",
        "  int k = 1;\n"
        "  for (int i = 0; i < n; ++i) { a[i] = 0 * k; }\n"
        "  for (int i = 0; i < n; ++i) { k += 1; }",
    )
    assert masked_scalar["status"] == "unknown"

    overwritten = _certificate(
        "  for (int i = 0; i < n; ++i) { a[i] = 1.0; b[i] = a[i]; b[i] = 0.0; }",
        "  for (int i = 0; i < n; ++i) { b[i] = a[i]; }\n"
        "  for (int i = 0; i < n; ++i) { a[i] = 1.0; b[i] = 0.0; }",
    )
    assert overwritten["source_schedule"]["recognized"] is True
    assert overwritten["status"] == "unknown"
