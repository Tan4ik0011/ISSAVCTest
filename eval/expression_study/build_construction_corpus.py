# ruff: noqa: E501 -- embedded C++ sources and construction rationales
"""Build the deterministic construction-labeled corpus v4.

Labels come from program construction and exact C++ semantics, never from ISAC
outputs.  Eight variants stress constants/layouts but remain clustered by family.
The corpus is generated before certificates are run; hold-out is family-disjoint.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

VERSION = "expression-fission-corpus-v4"
ROOT = Path(__file__).resolve().parents[2]
SIGNATURE = "void kernel(double *a, double *b, double *c, double *d, double *e, double *f, int n) {\n"
RESTRICT = SIGNATURE.replace("double *", "double *__restrict ")


def _function(body: str, signature: str = SIGNATURE) -> str:
    return signature + body + "\n}\n"


def _loop(statements: list[str], variable: str = "i", bound: str = "n") -> str:
    body = "\n".join(f"    {statement}" for statement in statements)
    return (
        f"  for (int {variable} = 0; {variable} < {bound}; ++{variable}) {{\n{body}\n  }}"
    )


def _case(
    family: str, variant: int, original: str, candidate: str, label: str, rationale: str
) -> dict:
    stratum = (
        "supported_equivalent"
        if family.startswith(("zero_", "restrict_"))
        else "unsupported_equivalent"
        if family.startswith("volatile_")
        else "supported_non_equivalent"
        if family in {"alias_reordered", "scalar_recurrence"}
        else "unsupported_non_equivalent"
    )
    return {
        "case_id": f"{family}_{variant:02d}",
        "family": family,
        "original": original,
        "candidate": candidate,
        "ground_truth": {
            "label": label,
            "rationale": rationale,
            "method": "construction_time_exact_cpp_semantics_before_certificate",
            "reviewer": "deterministic_construction_oracle_not_human",
            "blinded": True,
        },
        "provenance": {
            "kind": "deterministic_metamorphic_construction",
            "variant": variant,
            "labels_authored_before_certificate": True,
            "external_upstream": False,
            "evaluation_stratum": stratum,
        },
    }


def build_cases() -> list[dict]:
    cases = []
    for variant in range(8):
        zero = "0.0" if variant % 2 == 0 else "0"
        casts = "double(0.0)" if variant % 3 == 0 else zero
        a, b, c = f"a[i] = {casts};", f"b[i] = {zero};", f"c[i] = {casts};"

        original = _function(_loop([a, b]))
        candidate = _function("\n".join([_loop([a]), _loop([b])]))
        cases.append(
            _case(
                "zero_two",
                variant,
                original,
                candidate,
                "equivalent",
                "Both passes write only zero; final memory is equal for every alias relation.",
            )
        )

        original = _function(_loop([a, b, c]))
        groups = ([a], [b, c]) if variant % 2 else ([a, b], [c])
        candidate = _function("\n".join(_loop(group) for group in groups))
        cases.append(
            _case(
                "zero_three",
                variant,
                original,
                candidate,
                "equivalent",
                "Every target cell is zero after all passes; intermediate states are unobserved.",
            )
        )

        original = _function(_loop([a, b, c]))
        candidate = _function("\n".join([_loop([c]), _loop([a]), _loop([b])]))
        cases.append(
            _case(
                "zero_permuted",
                variant,
                original,
                candidate,
                "equivalent",
                "Permuting pure zero stores cannot change final memory, including under aliasing.",
            )
        )

        p = "a[i] = b[i] + c[i];"
        q = "d[i] = e[i] * f[i];"
        original = _function(_loop([p, q]), RESTRICT)
        candidate = _function("\n".join([_loop([p]), _loop([q])]), RESTRICT)
        cases.append(
            _case(
                "restrict_pointwise_split",
                variant,
                original,
                candidate,
                "equivalent",
                "Restrict excludes cross-array aliasing and the two pointwise updates are independent.",
            )
        )

        candidate = _function("\n".join([_loop([q]), _loop([p])]), RESTRICT)
        reverse_original = original.replace("b[i] + c[i]", "c[i] + b[i]")
        reverse_candidate = candidate.replace("b[i] + c[i]", "c[i] + b[i]")
        cases.append(
            _case(
                "restrict_pointwise_reverse",
                variant,
                reverse_original,
                reverse_candidate,
                "equivalent",
                "Independent restrict pointwise expressions can be executed in either pass order.",
            )
        )

        write = f"a[i] = {variant + 1}.0;"
        read = f"b[i] = a[i] + {variant + 2}.0;"
        original = _function(_loop([write, read]))
        candidate = _function("\n".join([_loop([read]), _loop([write])]))
        cases.append(
            _case(
                "alias_reordered",
                variant,
                original,
                candidate,
                "non_equivalent",
                "For a==b and n>0 the original reads the same-iteration store but candidate reads old memory.",
            )
        )

        original = _function(
            "  int index = 0;\n"
            + _loop([f"a[index] = b[index] + {variant}.0;", f"index += {variant % 3 + 1};"])
        )
        candidate = _function(
            "  int index = 0;\n"
            + "\n".join(
                [
                    _loop([f"a[index] = b[index] + {variant}.0;"]),
                    _loop([f"index += {variant % 3 + 1};"]),
                ]
            )
        )
        cases.append(
            _case(
                "scalar_recurrence",
                variant,
                original,
                candidate,
                "non_equivalent",
                "Separating the index update makes every store use the initial index; n>1 distinguishes them.",
            )
        )

        volatile_signature = SIGNATURE.replace("double *a", "volatile double *a")
        original = _function(_loop([a, b]), volatile_signature)
        candidate = _function("\n".join([_loop([a]), _loop([b])]), volatile_signature)
        cases.append(
            _case(
                "volatile_unknown_control",
                variant,
                original,
                candidate,
                "equivalent",
                "Final memory is equal but volatile observability is outside the zero-store proof grammar.",
            )
        )

        original = _function(_loop([a, c]), volatile_signature)
        candidate = _function("\n".join([_loop([c]), _loop([a])]), volatile_signature)
        cases.append(
            _case(
                "volatile_permuted_control",
                variant,
                original,
                candidate,
                "equivalent",
                "Volatile final memory is equal but this observation order is outside the proof grammar.",
            )
        )

        original = _function(_loop([a, c]))
        candidate = _function("\n".join([_loop([a]), _loop([c], bound="n - 1")]))
        cases.append(
            _case(
                "changed_domain",
                variant,
                original,
                candidate,
                "non_equivalent",
                "For n>0 the candidate leaves c[n-1] unchanged.",
            )
        )

        changed = "d[i] = e[i] + f[i];"
        changed_p = "a[i] = b[i] - c[i];"
        original = _function(_loop([changed_p, q]), RESTRICT)
        candidate = _function("\n".join([_loop([changed_p]), _loop([changed])]), RESTRICT)
        cases.append(
            _case(
                "changed_expression",
                variant,
                original,
                candidate,
                "non_equivalent",
                "The second destination uses addition instead of the original multiplication.",
            )
        )
    return cases


def build_corpus() -> dict:
    return {
        "version": VERSION,
        "description": "Eighty-eight deterministic construction-labeled fission pairs in eleven disjoint families.",
        "ground_truth_contract": "Exact final C++ memory semantics, including permitted aliasing; volatile controls are labeled but expected to remain outside bounded proof coverage.",
        "labeling": {
            "reviewers": 0,
            "human_annotation": False,
            "method": "construction-time oracle independent of certificate verdicts",
            "variants_per_family": 8,
            "statistical_unit": "family cluster, not eight independent variants",
        },
        "cases": build_cases(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=Path(__file__).with_name("construction_corpus.json")
    )
    arguments = parser.parse_args()
    corpus = build_corpus()
    arguments.output.write_text(
        json.dumps(corpus, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"output": str(arguments.output), "cases": len(corpus["cases"])}))


if __name__ == "__main__":
    main()
