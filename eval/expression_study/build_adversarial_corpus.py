# ruff: noqa: E501 -- embedded C++ sources and construction rationales
"""Build unique construction-labeled adversarial fission pairs (corpus v5).

Every source/candidate byte pair occurs once. Labels and native input contracts
are fixed before certificates are run. This is an adversarial regression corpus,
not an unseen external benchmark and not a source of broad statistical claims.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

VERSION = "expression-fission-corpus-v5"
SIGNATURE = "void kernel(double *a, double *b, double *c, double *d, double *e, double *f, int n) {\n"
RESTRICT = SIGNATURE.replace("double *", "double *__restrict ")


def _function(body: str, signature: str = SIGNATURE) -> str:
    return signature + body + "\n}\n"


def _loop(statements: list[str], bound: str = "n") -> str:
    body = "\n".join(f"    {statement}" for statement in statements)
    return f"  for (int i = 0; i < {bound}; ++i) {{\n{body}\n  }}"


def _split(prefix: str, statements: list[list[str]], signature: str = SIGNATURE) -> str:
    return _function(prefix + "\n".join(_loop(group) for group in statements), signature)


def _case(
    family: str,
    original: str,
    candidate: str,
    label: str,
    stratum: str,
    rationale: str,
    *,
    native_input: str = "default",
) -> dict:
    return {
        "case_id": family,
        "family": family,
        "original": original,
        "candidate": candidate,
        "ground_truth": {
            "label": label,
            "rationale": rationale,
            "method": "construction_time_exact_cpp_semantics_before_certificate_v5",
            "reviewer": "deterministic_construction_oracle_not_human",
            "blinded": True,
        },
        "provenance": {
            "kind": "unique_adversarial_construction",
            "variant": 0,
            "labels_authored_before_certificate": True,
            "external_upstream": False,
            "evaluation_stratum": stratum,
            "native_input": native_input,
        },
    }


def build_cases() -> list[dict]:
    cases = []

    def add(*args, **kwargs):
        cases.append(_case(*args, **kwargs))

    for family, left, right in (
        ("zero_simple", "a[i] = 0.0;", "b[i] = 0;"),
        ("zero_cast", "a[i] = double(0.0);", "b[i] = 0.0;"),
        ("zero_affine", "a[2 * i + 1] = 0.0;", "b[i] = 0.0;"),
        ("zero_parenthesized", "a[(i + 1) * 3] = 0.0;", "b[i] = 0.0;"),
    ):
        add(
            family,
            _function(_loop([left, right])),
            _split("", [[left], [right]]),
            "equivalent",
            "supported_equivalent",
            "All statements are pure zero stores over identical bounded domains; final memory is equal under aliasing.",
        )

    zero3 = ["a[i] = 0.0;", "b[i] = 0.0;", "c[i] = 0.0;"]
    add(
        "zero_permuted",
        _function(_loop(zero3)),
        _split("", [[zero3[2]], [zero3[0]], [zero3[1]]]),
        "equivalent",
        "supported_equivalent",
        "Permutation of pure zero stores preserves the final all-zero target cells.",
    )

    p, q = "a[i] = b[i] + c[i];", "d[i] = e[i] * f[i];"
    for family, groups in (
        ("restrict_pointwise", [[p], [q]]),
        ("restrict_reverse", [[q], [p]]),
    ):
        add(
            family,
            _function(_loop([p, q]), RESTRICT),
            _split("", groups, RESTRICT),
            "equivalent",
            "supported_equivalent",
            "Declared restrict and disjoint pointwise dependences make the split exact; alias inputs are forbidden.",
        )

    for family, groups in (
        ("volatile_zero", [["a[i] = 0.0;"], ["b[i] = 0.0;"]]),
        ("volatile_permuted", [["b[i] = 0.0;"], ["a[i] = 0.0;"]]),
    ):
        signature = SIGNATURE.replace("double *a", "volatile double *a")
        add(
            family,
            _function(_loop(["a[i] = 0.0;", "b[i] = 0.0;"]), signature),
            _split("", groups, signature),
            "equivalent",
            "unsupported_equivalent",
            "Final memory is equal, but volatile observation order is intentionally outside the bounded proof.",
        )

    for family, initial, update in (
        ("identity_add_zero", "1", "k += 0;"),
        ("identity_sub_zero", "3", "k -= 0;"),
        ("identity_mul_one", "1", "k *= 1;"),
        ("identity_div_one", "2", "k /= 1;"),
        ("identity_mul_at_zero", "0", "k *= 2;"),
    ):
        prefix = f"  int k = {initial};\n"
        reader = "a[i] = k;"
        add(
            family,
            _function(prefix + _loop([reader, update])),
            _split(prefix, [[reader], [update]]),
            "equivalent",
            "unsupported_equivalent",
            "The concrete integer update is an identity at the declared initial state and remains so on every iteration.",
        )

    prefix = "  int k = 1;\n"
    stores = ["a[i] = 0.0;", "b[k] = 0.0;"]
    add(
        "scalar_read_index_zero",
        _function(prefix + _loop(stores)),
        _split(prefix, [[stores[1]], [stores[0]]]),
        "equivalent",
        "unsupported_equivalent",
        "The unchanged scalar index is read but not modified; zero stores still commute, while the strict grammar declines proof.",
    )

    write, masked = "a[i] = 1.0;", "b[i] = 0.0 * a[i];"
    add(
        "masked_alias_read",
        _function(_loop([write, masked])),
        _split("", [[masked], [write]]),
        "non_equivalent",
        "unsupported_non_equivalent",
        "The reordered read observes old a rather than the same-iteration 1.0; NaN/Inf and signed-zero inputs distinguish the final bitwise state.",
    )

    prefix = "  int k = 1;\n"
    masked_scalar, update = "a[i] = 0 * k;", "k += 1;"
    add(
        "masked_scalar_read",
        _function(prefix + _loop([masked_scalar, update])),
        _split(prefix, [[masked_scalar], [update]]),
        "equivalent",
        "unsupported_equivalent",
        "The changing scalar is masked by zero in the only memory store, so final memory is unchanged by fission.",
    )

    first, second, third = "a[i] = 1.0;", "b[i] = a[i];", "b[i] = 0.0;"
    add(
        "overwritten_alias_read",
        _function(_loop([first, second, third])),
        _split("", [[second], [first, third]]),
        "equivalent",
        "unsupported_equivalent",
        "Any transient difference in b is overwritten by the final zero store; final memory is equal.",
    )

    for family, write, read in (
        ("alias_direct", "a[i] = 1.0;", "b[i] = a[i];"),
        ("alias_translated", "a[i] = 2.0;", "b[i] = a[i] + 3.0;"),
    ):
        add(
            family,
            _function(_loop([write, read])),
            _split("", [[read], [write]]),
            "non_equivalent",
            "supported_non_equivalent",
            "With initially distinct, pairwise-disjoint arrays and n==1, the original stores the same-iteration constant in b[0], whereas the candidate preserves the old b[0]; exact a==b is not a witness because both versions leave the newly written constant in the shared cell.",
        )

    for family, initial, update in (
        ("scalar_add", "1", "k += 1;"),
        ("scalar_multiply", "1", "k *= -1;"),
        ("scalar_divide", "4", "k /= 2;"),
    ):
        prefix = f"  int k = {initial};\n"
        reader = "a[i] = k;"
        add(
            family,
            _function(prefix + _loop([reader, update])),
            _split(prefix, [[reader], [update]]),
            "non_equivalent",
            "supported_non_equivalent",
            "For n>=2 the original stores a changing defined integer sequence, whereas the separated reader stores the initial value.",
        )

    for family, declaration, update in (
        ("scalar_complex_delta", "  int k = 1;\n  int delta = 1;\n", "k += delta;"),
        ("scalar_float", "  double k = 1.0;\n", "k *= 2.0;"),
    ):
        reader = "a[i] = k;"
        add(
            family,
            _function(declaration + _loop([reader, update])),
            _split(declaration, [[reader], [update]]),
            "non_equivalent",
            "unsupported_non_equivalent",
            "The separated recurrence changes the stored sequence for n>=2, but its type/RHS is outside the constructive integer rule.",
        )

    memory_stores = ["a[i] = 0.0;", "b[(int)*a] = 0.0;"]
    add(
        "memory_read_index",
        _function(_loop(memory_stores)),
        _split("", [[memory_stores[1]], [memory_stores[0]]]),
        "non_equivalent",
        "unsupported_non_equivalent",
        "With initial a[0]==1 and n==1, the original writes b[0], while the reversed candidate writes b[1] before clearing a[0].",
        native_input="unit_initial_a",
    )

    original = _function(_loop(["a[i] = 0.0;", "c[i] = 0.0;"]))
    candidate = _function(_loop(["a[i] = 0.0;"]) + "\n" + _loop(["c[i] = 0.0;"], "n - 1"))
    add(
        "changed_domain",
        original,
        candidate,
        "non_equivalent",
        "unsupported_non_equivalent",
        "For n>0 the candidate leaves c[n-1] unchanged; this is not a recognized identical-domain fission.",
    )

    changed_p, changed_q = "a[i] = b[i] - c[i];", "d[i] = e[i] + f[i];"
    add(
        "changed_expression",
        _function(_loop([changed_p, q]), RESTRICT),
        _split("", [[changed_p], [changed_q]], RESTRICT),
        "non_equivalent",
        "unsupported_non_equivalent",
        "The candidate replaces multiplication by addition, so it is not the same computation.",
    )
    return cases


def build_corpus() -> dict:
    cases = build_cases()
    pairs = [(case["original"], case["candidate"]) for case in cases]
    if len(pairs) != len(set(pairs)):
        raise ValueError("Corpus v5 forbids duplicate source/candidate byte pairs")
    return {
        "version": VERSION,
        "description": "Unique adversarial construction pairs for soundness, coverage and fail-closed evaluation.",
        "ground_truth_contract": "Exact final C++17 memory semantics on defined inputs; native differential evidence remains bounded.",
        "labeling": {
            "reviewers": 0,
            "human_annotation": False,
            "method": "construction-time oracle fixed before certificate execution",
            "variants_per_family": 1,
            "statistical_unit": "unique pair and family cluster",
            "unseen_external_holdout": False,
        },
        "cases": cases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).with_name("adversarial_corpus.json"),
    )
    arguments = parser.parse_args()
    corpus = build_corpus()
    arguments.output.write_text(
        json.dumps(corpus, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"output": str(arguments.output), "cases": len(corpus["cases"])}))


if __name__ == "__main__":
    main()
