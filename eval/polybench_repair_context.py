"""Compact, source-bound repair context; never changes the comparison oracle."""

from __future__ import annotations

import json
import re

from eval.tsvc151.source_patch_tools import identity


def fingerprint(code):
    """Ignore comments/spacing, retain braces, operators, literals and directives.

    Keeping braces is intentional: dropping them can change scope or dangling else.
    This detects token-equivalent answers, not arbitrary semantic equivalence.
    """
    code = re.sub(r"/\*.*?\*/|//[^\n]*", " ", code, flags=re.S)
    tokens = re.findall(r'"(?:\\.|[^"\\])*"|\w+|[^\s]', code)
    return identity(tokens)


def compact_feedback(feedback):
    if not isinstance(feedback, dict):
        return feedback
    result = {
        k: feedback[k]
        for k in ("stage", "error", "correctness_passed", "stand_error", "speed_decisions")
        if k in feedback
    }
    rows = []
    for compiler in feedback.get("compilers", []):
        row = {"compiler": compiler["compiler"]}
        failures = [c for c in compiler.get("correctness", []) if c.get("passed") is False]
        if failures:
            row["counterexample"] = failures[0]
        if compiler.get("error"):
            row["error"] = compiler["error"]
        row["simd_instruction_count"] = compiler.get("candidate_emission", {}).get(
            "packed_compute_count"
        )
        row["timings"] = [
            {
                k: t[k]
                for k in ("phase", "speedup", "speedup_ci_low", "speedup_cv")
                if k in t
            }
            for t in compiler.get("timings", [])
        ]
        rows.append(row)
    if rows:
        result["compilers"] = rows
    diagnostics = feedback.get("compile_diagnostics", [])
    if diagnostics:
        result["compile_diagnostics"] = diagnostics[:2]
    return result


def candidate_id(source, replacement):
    return identity({"source_id": identity({"source": source}), "replacement": replacement})


def messages(source, header, previous, feedback, remaining, *, system, best_correct=None):
    start = source.index("#pragma scop") + len("#pragma scop")
    end = source.index("#pragma endscop")
    declarations = list(re.finditer(r"\bvoid\s+kernel_\w+\s*\(", source[:start]))
    if len(declarations) != 1 or source.count("#pragma scop") != 1:
        raise ValueError("Require one unambiguous marked PolyBench kernel")
    source_id = identity({"source": source})
    region_id = identity({"source_id": source_id, "start": start, "end": end})
    current = (
        None
        if previous is None
        else {
            "candidate_id": candidate_id(source, previous),
            "replacement": previous,
            "role": "Edit this candidate; its explanation does not certify correctness",
        }
    )
    packet = {
        "context_version": "compact-repair-v2",
        "reference": {
            "source_id": source_id,
            "region_id": region_id,
            "kernel_declaration_and_existing_locals": source[
                declarations[0].start() : start
            ],
            "original_region": source[start:end],
        },
        "environment": {
            "header": header,
            "preserved": "All source outside the marked region stays byte-for-byte",
            "allocations": "Existing PolyBench main allocates distinct arrays",
        },
        "current_candidate": current,
        "best_correct_candidate": best_correct,
        "latest_feedback": compact_feedback(feedback),
        "remaining_resources": remaining,
    }
    instruction = (
        "\nOn repair, edit current_candidate, not the original reference. "
        "Do not repeat an already checked replacement or merely change formatting. "
        "All comparisons remain against the immutable original reference."
    )
    return [
        {"role": "system", "content": system + instruction},
        {"role": "user", "content": json.dumps(packet, ensure_ascii=False)},
    ]
