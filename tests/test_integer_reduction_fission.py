import copy
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from Backend.verification import fission_certificate as fission_module
from Backend.verification.certificate_verifier import verify_certificate
from Backend.verification.fission_certificate import certify_fission

ROOT = Path(__file__).resolve().parents[1]
MINIAERO = json.loads(
    (ROOT / "eval/expression_study/results_rev4_holdout/corpus.json").read_text(
        encoding="utf-8"
    )
)["cases"][0]

POSITIVE = """int kernel(const int *a, const int *b, int n) {
  int total_a = 0;
  int total_b = 0;
  for (int i = 0; i < n; ++i) {
    total_a += a[i];
    total_b += b[i];
  }
  return total_a + total_b;
}
"""
POSITIVE_CANDIDATE = POSITIVE.replace(
    "    total_a += a[i];\n    total_b += b[i];",
    "    total_a += a[i];\n  }\n  for (int i = 0; i < n; ++i) {\n    total_b += b[i];",
)
NEGATIVE = """int kernel(const int *a, const int *b, int n) {
  int x = 0;
  for (int i = 0; i < n; ++i) {
    x += a[i];
    x *= b[i];
  }
  return x;
}
"""
NEGATIVE_CANDIDATE = NEGATIVE.replace(
    "    x += a[i];\n    x *= b[i];",
    "    x += a[i];\n  }\n  for (int i = 0; i < n; ++i) {\n    x *= b[i];",
)


def _decision(original, candidate, **kwargs):
    certificate = certify_fission(original, candidate, **kwargs)
    replay = verify_certificate(certificate, original, candidate)
    return certificate, replay


def _reseal(certificate):
    payload = {key: value for key, value in certificate.items() if key != "evidence_sha256"}
    certificate["evidence_sha256"] = hashlib.sha256(
        json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()
    return certificate


def test_miniaero_integer_reduction_is_independently_replayed_and_bound():
    certificate, replay = _decision(
        MINIAERO["original"], MINIAERO["candidate"], function="kernel"
    )
    assert certificate["status"] == "verified"
    assert certificate["reason"] == (
        "independent_integer_scalar_reduction_fission_preserves_order"
    )
    assert replay["valid"] and replay["replayed"]
    assert replay["status"] == "verified"
    assert certificate["expression_status"] == "matched"
    assert len(certificate["expression_bindings"]) == 2
    assert {item["destination"] for item in certificate["expression_bindings"]} == {
        "total_recvCount",
        "total_sendCount",
    }


def test_read_only_array_alias_is_safe_for_independent_integer_reductions():
    original = MINIAERO["original"].replace(
        "total_recvCount += recvCount[i];", "total_recvCount += sendCount[i];"
    )
    candidate = MINIAERO["candidate"].replace(
        "total_recvCount += recvCount[i];", "total_recvCount += sendCount[i];"
    )
    certificate, replay = _decision(original, candidate, function="kernel")
    assert certificate["status"] == "verified"
    assert replay["valid"] and replay["status"] == "verified"


def test_shared_scalar_noncommutative_fission_has_constructive_rejection():
    certificate, replay = _decision(NEGATIVE, NEGATIVE_CANDIDATE)
    assert certificate["status"] == "rejected"
    assert certificate["reason"] == "shared_scalar_noncommutative_updates_separated"
    witness = certificate["source_schedule"]["counterexample"]
    assert witness["observed_difference"]["original"] == 12
    assert witness["observed_difference"]["candidate"] == 18
    assert replay["valid"] and replay["replayed"]
    assert replay["status"] == "rejected"


@pytest.mark.parametrize(
    "original,candidate",
    [
        (
            POSITIVE.replace("const int *", "const double *").replace(
                "int total_", "double total_"
            ),
            POSITIVE_CANDIDATE.replace("const int *", "const double *").replace(
                "int total_", "double total_"
            ),
        ),
        (
            "using Real = int;\n" + POSITIVE.replace("const int *", "const Real *"),
            "using Real = int;\n"
            + POSITIVE_CANDIDATE.replace("const int *", "const Real *"),
        ),
        (
            POSITIVE.replace(
                "  int total_b = 0;", "  int total_b = 0;\n  int *escape = &total_a;"
            ),
            POSITIVE_CANDIDATE.replace(
                "  int total_b = 0;", "  int total_b = 0;\n  int *escape = &total_a;"
            ),
        ),
        (
            POSITIVE.replace("a[i]", "a[total_a]"),
            POSITIVE_CANDIDATE.replace("a[i]", "a[total_a]"),
        ),
        (
            POSITIVE.replace("total_b += b[i]", "total_a += b[i]"),
            POSITIVE_CANDIDATE.replace("total_b += b[i]", "total_a += b[i]"),
        ),
        (
            POSITIVE,
            POSITIVE_CANDIDATE.replace("int n)", "int n, int m)").replace("i < n", "i < m"),
        ),
    ],
    ids=[
        "floating_accumulators",
        "unknown_array_type",
        "escaping_accumulator_address",
        "scalar_dependent_index",
        "shared_scalar_without_constructive_witness",
        "changed_bound",
    ],
)
def test_uncovered_integer_reduction_shapes_remain_unknown(original, candidate):
    certificate, replay = _decision(original, candidate)
    assert certificate["status"] == "unknown"
    assert replay["valid"]
    assert replay["status"] == "unknown"


def test_declaration_in_closed_nested_scope_is_not_an_initializer():
    original = POSITIVE.replace(
        "  int total_a = 0;", "  int total_a;\n  { int total_a = 0; }"
    )
    candidate = POSITIVE_CANDIDATE.replace(
        "  int total_a = 0;", "  int total_a;\n  { int total_a = 0; }"
    )
    certificate, replay = _decision(original, candidate)
    assert certificate["status"] == "unknown"
    assert replay["valid"] and replay["status"] == "unknown"


def test_induction_variable_cannot_be_reclassified_as_scalar_reduction():
    original = POSITIVE.replace(
        "  int total_a = 0;", "  int i = 0;\n  int total_a = 0;"
    ).replace("total_a += a[i]", "i += a[i]")
    candidate = POSITIVE_CANDIDATE.replace(
        "  int total_a = 0;", "  int i = 0;\n  int total_a = 0;"
    ).replace("total_a += a[i]", "i += a[i]")
    certificate, replay = _decision(original, candidate)
    assert certificate["status"] == "unknown"
    assert replay["valid"] and replay["status"] == "unknown"


def test_integer_reduction_ablation_disables_both_new_decisions():
    for original, candidate in (
        (POSITIVE, POSITIVE_CANDIDATE),
        (NEGATIVE, NEGATIVE_CANDIDATE),
    ):
        certificate = certify_fission(
            original, candidate, disabled_rules=frozenset({"integer_scalar_reduction"})
        )
        assert certificate["status"] == "unknown"
        assert certificate["disabled_rules"] == ["integer_scalar_reduction"]
        assert verify_certificate(certificate, original, candidate)["valid"]


def test_tampered_integer_contract_and_witness_fail_semantic_replay():
    positive, _ = _decision(POSITIVE, POSITIVE_CANDIDATE)
    forged = copy.deepcopy(positive)
    forged["source_schedule"]["contract"]["reductions"][0]["initial"] = 1
    replay = verify_certificate(_reseal(forged), POSITIVE, POSITIVE_CANDIDATE)
    assert not replay["valid"]
    assert "semantic_replay_disagrees" in replay["errors"]

    negative, _ = _decision(NEGATIVE, NEGATIVE_CANDIDATE)
    forged = copy.deepcopy(negative)
    forged["source_schedule"]["counterexample"]["observed_difference"]["original"] = 13
    replay = verify_certificate(_reseal(forged), NEGATIVE, NEGATIVE_CANDIDATE)
    assert not replay["valid"]
    assert "semantic_replay_disagrees" in replay["errors"]


@pytest.mark.skipif(
    os.name != "posix" or not shutil.which("clang++"),
    reason="native C++17 Clang toolchain is required",
)
def test_native_shared_scalar_witness_executes_12_against_18(tmp_path):
    original = NEGATIVE.replace("int kernel(", "int original_kernel(")
    candidate = NEGATIVE_CANDIDATE.replace("int kernel(", "int candidate_kernel(")
    source = (
        "#include <iostream>\n"
        + original
        + "\n"
        + candidate
        + "\nint main() { int a[2] = {1, 2}; int b[2] = {2, 3};\n"
        + "  std::cout << original_kernel(a, b, 2) << ' '\n"
        + "            << candidate_kernel(a, b, 2) << '\\n';\n"
        + "}\n"
    )
    source_path = tmp_path / "witness.cpp"
    executable = tmp_path / "witness"
    source_path.write_text(source, encoding="utf-8")
    subprocess.run(
        ["clang++", "-std=c++17", "-O0", str(source_path), "-o", str(executable)],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    executed = subprocess.run(
        [str(executable)], check=True, capture_output=True, text=True, timeout=10
    )
    assert executed.stdout.split() == ["12", "18"]


def test_incomplete_recognized_schedule_fails_closed_without_key_error(monkeypatch):
    monkeypatch.setattr(
        fission_module,
        "analyze_source_fission",
        lambda *_args, **_kwargs: {"recognized": True, "status": "unknown"},
    )
    certificate = certify_fission(POSITIVE, POSITIVE_CANDIDATE)
    assert certificate["status"] == "unknown"
    assert certificate["source_schedule"] == {"recognized": True, "status": "unknown"}
