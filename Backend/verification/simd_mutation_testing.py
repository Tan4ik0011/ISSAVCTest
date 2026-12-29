"""Deterministic SIMD-loss controls for expression-level provenance.

Each mutant disables Clang vectorization and unrolling for one loop that had
resolved baseline SIMD.  Disabling unrolling prevents immediate SLP vectorization
from bypassing the loop-vectorization control.  Semantic ExpressionIDs must
survive the added pragma.  A lost transition is evidence about emitted
instructions, never a correctness or speedup claim.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter

from .expression_provenance import (
    DEFAULT_CLANG_FLAGS,
    attribution_from_dict,
    build_clang_provenance,
    simd_transitions,
)

VECTORIZE_DISABLE = "#pragma clang loop vectorize(disable) unroll(disable)"
MUTATION_KIND = "disable_vectorization"


def _loop_line(loop_id: str) -> int:
    parts = loop_id.rsplit(":", 2)
    if len(parts) != 3:
        raise ValueError(f"Invalid LoopID: {loop_id}")
    return int(parts[1])


def _baseline_targets(baseline: dict) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Return all and resolved-vector ExpressionIDs grouped by LoopID."""
    effects = {
        effect["expression_id"]: effect["loop_id"]
        for effect in baseline.get("effects", [])
    }
    all_ids: dict[str, list[str]] = {}
    vector_ids: dict[str, list[str]] = {}
    for expression_id, loop_id in effects.items():
        all_ids.setdefault(loop_id, []).append(expression_id)
    if baseline.get("status") != "completed":
        return all_ids, {}
    for attribution in baseline.get("attributions", []):
        if (
            attribution.get("status") != "resolved"
            or attribution.get("vectorized") is not True
        ):
            continue
        loop_id = effects.get(attribution.get("expression_id"))
        if loop_id:
            vector_ids.setdefault(loop_id, []).append(attribution["expression_id"])
    return all_ids, vector_ids


def simd_loss_mutants(source: str, baseline: dict) -> list[dict]:
    """Create one independent control per loop with resolved baseline SIMD."""
    all_ids, vector_ids = _baseline_targets(baseline)
    lines = source.splitlines(keepends=True)
    mutants = []
    for loop_id, target_ids in vector_ids.items():
        line = _loop_line(loop_id)
        if not 1 <= line <= len(lines):
            raise ValueError(f"LoopID is outside the source: {loop_id}")
        indentation = re.match(r"[ \t]*", lines[line - 1]).group()
        mutated_lines = [
            *lines[:line - 1],
            indentation + VECTORIZE_DISABLE + "\n",
            *lines[line - 1:],
        ]
        mutated_source = "".join(mutated_lines)
        mutants.append({
            "mutation_id": f"{MUTATION_KIND}:{loop_id}",
            "kind": MUTATION_KIND,
            "loop_id": loop_id,
            "line": line,
            "target_expression_ids": target_ids,
            "scoped_expression_ids": all_ids[loop_id],
            "source": mutated_source,
            "source_sha256": hashlib.sha256(mutated_source.encode()).hexdigest(),
        })
    return mutants


def _transitions(before: dict, after: dict, expression_ids: list[str]) -> dict:
    old = [attribution_from_dict(item) for item in before.get("attributions", [])]
    new = [attribution_from_dict(item) for item in after.get("attributions", [])]
    transitions = simd_transitions(old, new)
    return {expression_id: transitions.get(expression_id, {
        "transition": "unknown",
        "reason": "semantic_expression_not_matched",
    }) for expression_id in expression_ids}


def _mutation_status(transitions: dict, target_ids: list[str]) -> str:
    if not transitions or any(
        item["transition"] == "unknown" for item in transitions.values()
    ):
        return "unknown"
    losses = sum(
        transitions[expression_id]["transition"] == "lost"
        for expression_id in target_ids
    )
    if losses == len(target_ids):
        return "confirmed"
    return "partial" if losses else "not_confirmed"


def evaluate_simd_loss_mutations(
    source: str,
    function: str,
    *,
    flags: tuple[str, ...] = DEFAULT_CLANG_FLAGS,
    timeout: int = 60,
    builder=build_clang_provenance,
) -> dict:
    """Build baseline and independent controls, retaining all unknown outcomes."""
    baseline = builder(source, function, flags=flags, timeout=timeout)
    mutants = simd_loss_mutants(source, baseline)
    records = []
    for mutant in mutants:
        try:
            after = builder(
                mutant["source"], function, flags=flags, timeout=timeout,
            )
            transitions = _transitions(
                baseline, after, mutant["scoped_expression_ids"],
            )
            status = _mutation_status(transitions, mutant["target_expression_ids"])
            reason = ""
        except Exception as exc:
            after = None
            transitions = {
                expression_id: {
                    "transition": "unknown",
                    "reason": "native_mutation_provenance_unavailable",
                }
                for expression_id in mutant["scoped_expression_ids"]
            }
            status = "unknown"
            reason = str(exc)
        records.append({
            key: value for key, value in {
                **mutant,
                "status": status,
                "reason": reason,
                "after": after,
                "transitions": transitions,
            }.items() if key != "source"
        })
    statuses = Counter(record["status"] for record in records)
    losses = sum(
        transition["transition"] == "lost"
        for record in records for transition in record["transitions"].values()
    )
    return {
        "compiler": "Clang",
        "function": function,
        "status": "completed" if baseline.get("status") == "completed" else "unknown",
        "baseline": baseline,
        "mutations": records,
        "summary": {
            "generated": len(records),
            "confirmed": statuses["confirmed"],
            "partial": statuses["partial"],
            "not_confirmed": statuses["not_confirmed"],
            "unknown": statuses["unknown"],
            "lost_expressions": losses,
        },
        "scope": (
            "Deterministic Clang vectorize(disable) controls bound by semantic "
            "ExpressionID; no correctness, runtime-path or speedup claim"
        ),
    }
