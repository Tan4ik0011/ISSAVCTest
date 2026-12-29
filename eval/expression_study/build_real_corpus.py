"""Build the v2 corpus with TSVC-derived cases and independent source labels.

New labels are authored from the source semantics before the v2 certificate is
run.  They are single-reviewer labels, not human annotation.  The original v1
file is preserved; its retrospective labels are explicitly marked unblinded.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSION = "expression-fission-corpus-v2"


def _source(parameters, prelude, original, candidate, *, restrict=True, domain="n"):
    qualifier = " __restrict" if restrict else ""
    signature = ", ".join([f"float*{qualifier} {name}" for name in parameters] + ["int n"])
    lines = [f"void kernel({signature}) {{"]
    if prelude:
        lines.append(f"  {prelude}")
    if original is not None:
        lines.append(f"  for (int i = 0; i < {domain}; ++i) {{")
        lines.extend(f"    {statement}" for statement in original)
        lines.append("  }")
    for index, statements in enumerate(candidate):
        variable = chr(ord("j") + index)
        lines.append(f"  for (int {variable} = 0; {variable} < {domain}; ++{variable}) {{")
        lines.extend(
            "    " + re.sub(r"\bi\b", variable, statement) for statement in statements
        )
        lines.append("  }")
    lines.append("}")
    return "\n".join(lines) + "\n"


def _provenance(kernels, adaptation):
    return {
        "benchmark": "TSVC 2.0, normalized sources bundled with ISAC",
        "sources": [
            {
                "kernel": kernel,
                "path": f"eval/tsvc151/sources/{kernel}.cpp",
            }
            for kernel in kernels
        ],
        "adaptation": adaptation,
    }


def _case(
    case_id,
    family,
    parameters,
    original,
    candidate,
    label,
    rationale,
    kernels,
    adaptation,
    *,
    restrict=True,
    domain="n",
    prelude="",
):
    return {
        "case_id": case_id,
        "family": family,
        "original": _source(
            parameters,
            prelude,
            original,
            [],
            restrict=restrict,
            domain=domain,
        ),
        "candidate": _source(
            parameters,
            prelude,
            None,
            candidate,
            restrict=restrict,
            domain=domain,
        ),
        "ground_truth": {
            "label": label,
            "rationale": rationale,
            "method": "source_semantics_review_before_v2_certificate",
            "reviewer": "single_agent_source_review_not_human",
            "blinded": True,
        },
        "provenance": _provenance(kernels, adaptation),
    }


def _fused(
    case_id,
    family,
    statements,
    label,
    rationale,
    kernels,
    *,
    candidate=None,
    restrict=True,
    domain="n",
):
    candidate = candidate or [[statement] for statement in statements]
    return _case(
        case_id,
        family,
        ["a", "b", "c", "d", "e", "x"],
        statements,
        candidate,
        label,
        rationale,
        kernels,
        "Two TSVC update statements are fused; the second output is renamed to d, "
        "its independent inputs to e/x, and loop fission is applied.",
        restrict=restrict,
        domain=domain,
    )


def _real_cases():
    vpvtv = "a[i] += b[i] * c[i];"
    vpvpv = "d[i] += e[i] + x[i];"
    vpv = "d[i] += a[i];"
    vtv = "d[i] *= e[i];"
    cases = [
        _fused(
            "tsvc_vpvtv_vpvpv_safe",
            "tsvc_vpvtv_vpvpv",
            [vpvtv, vpvpv],
            "equivalent",
            "Disjoint restrict arrays make the two pointwise updates independent.",
            ["vpvtv", "vpvpv"],
        ),
        _fused(
            "tsvc_vpv_vtv_safe",
            "tsvc_vpv_vtv",
            ["a[i] += b[i];", vtv],
            "equivalent",
            "The updates touch different restrict outputs and no statement reads d.",
            ["vpv", "vtv"],
        ),
        _fused(
            "tsvc_vpvtv_vpv_raw_safe",
            "tsvc_vpvtv_vpv",
            [vpvtv, vpv],
            "equivalent",
            "Fission preserves read-after-write: d reads a only after the full a pass.",
            ["vpvtv", "vpv"],
        ),
        _fused(
            "tsvc_vpvpv_vtv_safe",
            "tsvc_vpvpv_vtv",
            ["a[i] += b[i] + c[i];", vtv],
            "equivalent",
            "Independent restrict outputs allow distribution without changing "
            "FP operations.",
            ["vpvpv", "vtv"],
        ),
        _fused(
            "tsvc_vtv_vpvpv_safe",
            "tsvc_vtv_vpvpv",
            ["a[i] *= b[i];", vpvpv],
            "equivalent",
            "The multiplicative a update and additive d update are independent "
            "under restrict.",
            ["vtv", "vpvpv"],
        ),
        _fused(
            "tsvc_vpvtv_vtv_safe",
            "tsvc_vpvtv_vtv",
            [vpvtv, vtv],
            "equivalent",
            "The multiply-add and multiply updates have disjoint restrict destinations.",
            ["vpvtv", "vtv"],
        ),
        _fused(
            "tsvc_vpvtv_vpv_reversed",
            "tsvc_vpvtv_vpv",
            [vpvtv, vpv],
            "non_equivalent",
            "Reversing the split passes makes d read the old a instead of the updated a.",
            ["vpvtv", "vpv"],
            candidate=[[vpv], [vpvtv]],
        ),
        _fused(
            "tsvc_vpvtv_vpvpv_alias",
            "tsvc_vpvtv_vpvpv",
            [vpvtv, vpvpv],
            "non_equivalent",
            "Without restrict, forward overlap can make the second pass observe "
            "new values.",
            ["vpvtv", "vpvpv"],
            restrict=False,
        ),
        _fused(
            "tsvc_vpvtv_vpvpv_changed_expression",
            "tsvc_vpvtv_vpvpv",
            [vpvtv, vpvpv],
            "non_equivalent",
            "The candidate replaces an e input by x and changes the arithmetic expression.",
            ["vpvtv", "vpvpv"],
            candidate=[[vpvtv], ["d[i] += x[i] + x[i];"]],
        ),
        _fused(
            "tsvc_vpvtv_vpvpv_changed_domain",
            "tsvc_vpvtv_vpvpv",
            [vpvtv, vpvpv],
            "non_equivalent",
            "The candidate omits the final d iteration.",
            ["vpvtv", "vpvpv"],
            domain="n",
        ),
        _case(
            "tsvc_s1244_split",
            "tsvc_s1244",
            ["a", "b", "c", "d"],
            [
                "a[i] = b[i] + c[i] * c[i] + b[i] * b[i] + c[i];",
                "d[i] = a[i] + a[i + 1];",
            ],
            [
                ["a[i] = b[i] + c[i] * c[i] + b[i] * b[i] + c[i];"],
                ["d[i] = a[i] + a[i + 1];"],
            ],
            "non_equivalent",
            "The second pass reads a[i+1] after it was overwritten, unlike the original.",
            ["s1244"],
            "Only the TSVC context and signature are adapted; arithmetic and fission "
            "statement order are preserved.",
            domain="n - 1",
        ),
        _case(
            "tsvc_s2251_split",
            "tsvc_s2251",
            ["a", "b", "c", "d", "e"],
            ["a[i] = s * e[i];", "s = b[i] + c[i];", "b[i] = a[i] + d[i];"],
            [["a[i] = s * e[i];"], ["s = b[i] + c[i];"], ["b[i] = a[i] + d[i];"]],
            "non_equivalent",
            "Distribution destroys the iteration-carried scalar s and a/b ordering.",
            ["s2251"],
            "The scalar recurrence and all three updates are retained; only the "
            "standalone signature is adapted.",
            prelude="float s = 0.0f;",
        ),
        _case(
            "tsvc_s252_split",
            "tsvc_s252",
            ["a", "b", "c"],
            ["s = b[i] * c[i];", "a[i] = s + t;", "t = s;"],
            [["s = b[i] * c[i];"], ["a[i] = s + t;"], ["t = s;"]],
            "non_equivalent",
            "The scalar t recurrence cannot be distributed into three independent passes.",
            ["s252"],
            "The scalar recurrence is retained with a standalone array signature.",
            prelude="float s = 0.0f; float t = 0.0f;",
        ),
        _case(
            "tsvc_s281_split",
            "tsvc_s281",
            ["a", "b", "c"],
            ["x = a[n - i - 1] + b[i] * c[i];", "a[i] = x - 1.0f;", "b[i] = x;"],
            [
                ["x = a[n - i - 1] + b[i] * c[i];", "a[i] = x - 1.0f;"],
                ["x = a[n - i - 1] + b[i] * c[i];", "b[i] = x;"],
            ],
            "non_equivalent",
            "The second pass recomputes x after a was modified and b reads differ.",
            ["s281"],
            "The reverse a read, temporary x and update order are preserved.",
            prelude="float x = 0.0f;",
        ),
        _case(
            "tsvc_s1281_split",
            "tsvc_s1281",
            ["a", "b", "c", "d", "e"],
            ["x = b[i] * c[i] + a[i] * d[i] + e[i];", "a[i] = x - 1.0f;", "b[i] = x;"],
            [
                ["x = b[i] * c[i] + a[i] * d[i] + e[i];", "a[i] = x - 1.0f;"],
                ["x = b[i] * c[i] + a[i] * d[i] + e[i];", "b[i] = x;"],
            ],
            "non_equivalent",
            "Recomputing x in the b pass observes the already updated a values.",
            ["s1281"],
            "The temporary and all arithmetic operations are preserved.",
            prelude="float x = 0.0f;",
        ),
        _case(
            "tsvc_s258_split",
            "tsvc_s258",
            ["a", "b", "c", "d", "e", "x"],
            [
                "if (a[i] > 0.0f) { s = d[i] * d[i]; }",
                "b[i] = s * c[i] + d[i];",
                "e[i] = (s + 1.0f) * x[i];",
            ],
            [
                ["if (a[i] > 0.0f) { s = d[i] * d[i]; }", "b[i] = s * c[i] + d[i];"],
                ["if (a[i] > 0.0f) { s = d[i] * d[i]; }", "e[i] = (s + 1.0f) * x[i];"],
            ],
            "non_equivalent",
            "The two passes do not preserve the conditional scalar-s recurrence.",
            ["s258"],
            "The two-dimensional aa[0][i] input is flattened to x[i]; control flow "
            "and scalar state are otherwise preserved.",
            prelude="float s = 0.0f;",
        ),
    ]
    # Give the changed-domain case its actual shortened candidate domain.
    changed = next(
        case for case in cases if case["case_id"] == "tsvc_vpvtv_vpvpv_changed_domain"
    )
    boundary = changed["candidate"].rfind(" < n;")
    changed["candidate"] = (
        changed["candidate"][:boundary]
        + " < n - 1;"
        + changed["candidate"][boundary + len(" < n;") :]
    )
    return cases


def _retrospective_label(case_id):
    equivalent = {
        "restrict_independent_a",
        "restrict_independent_b",
        "restrict_read_after_write",
    }
    label = "equivalent" if case_id in equivalent else "non_equivalent"
    rationales = {
        "restrict_independent_a": (
            "Independent restrict updates preserve per-element semantics."
        ),
        "restrict_independent_b": (
            "Independent restrict updates preserve per-element semantics."
        ),
        "restrict_read_after_write": (
            "The a pass precedes b reads, preserving read-after-write."
        ),
        "alias_independent": (
            "Permitted forward aliasing makes the split passes observably different."
        ),
        "alias_read_after_write": (
            "Aliasing and read-after-write ordering are not preserved "
            "for all inputs."
        ),
        "reordered_read_after_write": (
            "The reversed passes read a before its original update."
        ),
        "changed_iteration_domain": "The candidate omits one update iteration.",
        "changed_fp_expression": (
            "The candidate changes an input and the FP expression."
        ),
    }
    return {
        "label": label,
        "rationale": rationales[case_id],
        "method": "retrospective_source_semantics_review",
        "reviewer": "single_agent_source_review_not_human",
        "blinded": False,
    }


def build_corpus(root=ROOT):
    old = json.loads((root / "eval/expression_study/corpus.json").read_text())
    cases = []
    for case in old["cases"]:
        cases.append(
            {
                **case,
                "ground_truth": _retrospective_label(case["case_id"]),
                "provenance": {
                    "benchmark": "ISAC synthetic v1",
                    "sources": [],
                    "adaptation": "Original synthetic pair preserved byte-for-byte.",
                },
            }
        )
    cases.extend(_real_cases())
    return {
        "version": VERSION,
        "description": (
            "Eight synthetic v1 pairs plus sixteen TSVC-derived fission pairs "
            "with independent source-semantics labels."
        ),
        "ground_truth_contract": (
            "Exact output equality for all defined inputs. Restrict pointers are "
            "disjoint; ordinary pointers permit aliasing. FP operation identity, "
            "iteration domains and read/write order are part of the contract."
        ),
        "labeling": {
            "reviewers": 1,
            "human_annotation": False,
            "new_cases": "Source labels authored before running the v2 certificate.",
            "synthetic_v1": "Retrospective unblinded labels; reported separately.",
        },
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "eval/expression_study/real_corpus.json",
    )
    arguments = parser.parse_args()
    corpus = build_corpus()
    arguments.output.write_text(
        json.dumps(corpus, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"output": str(arguments.output), "cases": len(corpus["cases"])}))


if __name__ == "__main__":
    main()
