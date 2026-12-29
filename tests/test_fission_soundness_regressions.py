"""Soundness regressions for the rev3 bounded fission rules.

Each case stores two complete C++17 functions.  The expected verdict applies to
both the public producer and the independent public replay.  An ``unknown``
certificate is integrity-valid but is deliberately not semantically replayed.
"""

import pytest

from Backend.verification.certificate_verifier import verify_certificate
from Backend.verification.fission_certificate import certify_fission

SIGNATURE = "void kernel(int *a, int *b, int n) {\n"


def _source(prefix: str, body: str, suffix: str = "") -> str:
    return SIGNATURE + prefix + body + suffix + "\n}\n"


LOOP_A_N = "for (int i = 0; i < n; ++i) { a[0] = 0; }\n"
LOOP_A = "for (int i = 0; i < n; ++i) { a[i] = 0; }\n"
LOOP_B = "for (int i = 0; i < n; ++i) { b[i] = 0; }\n"


SOUNDNESS_CASES = {
    "bound_alias": (
        _source("a = &n;\n", "for (int i = 0; i < n; ++i) { a[0] = 0; b[i] = 0; }"),
        _source("a = &n;\n", LOOP_A_N + LOOP_B),
        "unknown",
        "an integral store can change the bound through a=&n; equivalence is unproved",
    ),
    "conditional_scope": (
        _source("if (n < 2) ", "for (int i = 0; i < n; ++i) { a[i] = 0; b[i] = 0; }"),
        _source("if (n < 2) ", LOOP_A + LOOP_B),
        "unknown",
        "the first candidate pass is conditional and the second is unconditional",
    ),
    "conditional_zero_store": (
        _source("", "for (int i = 0; i < n; ++i) { if (*a) b[i] = 0; a[i] = 0; }"),
        _source("", "for (int i = 0; i < n; ++i) { if (*a) b[i] = 0; }\n" + LOOP_A),
        "unknown",
        "if(*a) is not an unconditional zero-store assignment",
    ),
    "overwritten_initial": (
        _source("int k = 1; k = 0;\n", "for (int i = 0; i < n; ++i) { a[i] = k; k *= 2; }"),
        _source(
            "int k = 1; k = 0;\n",
            "for (int i = 0; i < n; ++i) { a[i] = k; }\n"
            "for (int i = 0; i < n; ++i) { k *= 2; }",
        ),
        "unknown",
        "the last initialization k=0 makes k*=2 an identity, not a counterexample",
    ),
    "bounded_reachable_iterations": (
        _source(
            "int k = 0; if (n > 1) return;\n",
            "for (int i = 0; i < n; ++i) { a[i] = k; k += 1; }",
        ),
        _source(
            "int k = 0; if (n > 1) return;\n",
            "for (int i = 0; i < n; ++i) { a[i] = k; }\n"
            "for (int i = 0; i < n; ++i) { k += 1; }",
        ),
        "unknown",
        "the proposed two-iteration witness n=2 returns before reaching either loop",
    ),
    "overwritten_result": (
        _source(
            "",
            "for (int i = 0; i < n; ++i) { a[i] = 1; b[i] = a[i]; }",
            "\nfor (int i = 0; i < n; ++i) { a[i] = 0; b[i] = 0; }",
        ),
        _source(
            "",
            "for (int i = 0; i < n; ++i) { a[i] = 1; }\n"
            "for (int i = 0; i < n; ++i) { b[i] = a[i]; }",
            "\nfor (int i = 0; i < n; ++i) { a[i] = 0; b[i] = 0; }",
        ),
        "unknown",
        "the common suffix overwrites the difference; no exit counterexample exists",
    ),
}


@pytest.mark.parametrize("name", SOUNDNESS_CASES)
def test_review_soundness_regressions(name):
    original, candidate, expected, rationale = SOUNDNESS_CASES[name]
    certificate = certify_fission(original, candidate)
    replay = verify_certificate(certificate, original, candidate)
    assert certificate["status"] == expected, rationale
    assert replay["valid"], replay["errors"]
    assert replay["status"] == expected, rationale
    if expected == "unknown":
        assert not replay["replayed"]


def test_zero_rule_correct_wrong_and_unknown():
    correct = certify_fission(
        "void kernel(double *a, double *b, int n) {\n"
        "for (int i=0; i<n; ++i) { a[i]=0.0; b[i]=0.0; }\n}\n",
        "void kernel(double *a, double *b, int n) {\n"
        "for (int i=0; i<n; ++i) { a[i]=0.0; }\n"
        "for (int i=0; i<n; ++i) { b[i]=0.0; }\n}\n",
    )
    assert correct["status"] == "verified"
    assert (
        verify_certificate(
            correct,
            "void kernel(double *a, double *b, int n) {\n"
            "for (int i=0; i<n; ++i) { a[i]=0.0; b[i]=0.0; }\n}\n",
            "void kernel(double *a, double *b, int n) {\n"
            "for (int i=0; i<n; ++i) { a[i]=0.0; }\n"
            "for (int i=0; i<n; ++i) { b[i]=0.0; }\n}\n",
        )["status"]
        == "verified"
    )
    assert SOUNDNESS_CASES["bound_alias"][2] == "unknown"  # wrong transformation
    assert SOUNDNESS_CASES["conditional_zero_store"][2] == "unknown"  # insufficient data


def _alias_pair(qualifier: str = "") -> tuple[str, str]:
    signature = (
        f"void kernel(int *{qualifier}a, int *{qualifier}b, "
        f"int *{qualifier}external, int n) {{\n"
    )
    original = signature + "for (int i=0; i<n; ++i) { a[i]=1; b[i]=external[i]+2; }\n}\n"
    candidate = (
        signature
        + "for (int i=0; i<n; ++i) { b[i]=external[i]+2; }\n"
        + "for (int i=0; i<n; ++i) { a[i]=1; }\n}\n"
    )
    return original, candidate


def test_alias_rule_correct_wrong_and_unknown():
    original, candidate = _alias_pair()
    wrong = certify_fission(original, candidate)
    replay = verify_certificate(wrong, original, candidate)
    assert wrong["status"] == replay["status"] == "rejected"
    assert replay["replayed"]
    witness = wrong["source_schedule"]["counterexample"]
    assert witness["input"]["n"] == 1
    assert witness["observed_difference"] == {
        "root": "b",
        "index": "i",
        "original": 3.0,
        "candidate": 7.0,
    }

    correct = certify_fission(*_alias_pair("__restrict "))
    assert correct["source_schedule"]["status"] != "rejected"
    assert correct["reason"] != "alias_sensitive_read_write_order_changed"
    original, candidate, expected, _ = SOUNDNESS_CASES["overwritten_result"]
    overwritten = certify_fission(original, candidate)
    assert overwritten["status"] == expected == "unknown"


def test_scalar_rule_correct_wrong_and_unknown():
    original, candidate = (
        _source("int k=0;\n", "for (int i=0; i<n; ++i) { a[i]=k; k+=1; }"),
        _source(
            "int k=0;\n",
            "for (int i=0; i<n; ++i) { a[i]=k; }\nfor (int i=0; i<n; ++i) { k+=1; }",
        ),
    )
    wrong = certify_fission(original, candidate)
    replay = verify_certificate(wrong, original, candidate)
    assert wrong["status"] == replay["status"] == "rejected"
    assert replay["replayed"]
    witness = wrong["source_schedule"]["counterexample"]
    assert witness["input"]["n"] == 2
    assert witness["observed_difference"]["initial_scalar"] == 0
    assert witness["observed_difference"]["updated_scalar"] == 1

    correct = certify_fission(
        _source("int k=1;\n", "for (int i=0; i<n; ++i) { a[i]=k; k*=1; }"),
        _source(
            "int k=1;\n",
            "for (int i=0; i<n; ++i) { a[i]=k; }\nfor (int i=0; i<n; ++i) { k*=1; }",
        ),
    )
    assert correct["status"] == "unknown"
    original, candidate, expected, _ = SOUNDNESS_CASES["bounded_reachable_iterations"]
    assert certify_fission(original, candidate)["status"] == expected == "unknown"
