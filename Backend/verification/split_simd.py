"""Attribute loop-level compiler diagnostics to structurally matched split updates."""

from __future__ import annotations

import tempfile
from collections import Counter
from pathlib import Path

from ..compiler_report import CompilerReportEngine, compiler_evidence_for_loop


def _statuses(loop_ir, reports):
    loops = [loop for f in loop_ir.functions.values() for loop in f.loop_map.values()]
    line_counts = Counter(loop.line for loop in loops)
    statuses = {}
    for loop in loops:
        evidence = compiler_evidence_for_loop(
            reports, start_line=loop.line, end_line=loop.line,
        )
        statuses[loop.id] = {
            c["compiler"]: c["status"] if line_counts[loop.line] == 1 else "unavailable"
            for c in evidence["compilers"]
        }
    return statuses


def split_compiler_evidence(matches, original, edited, original_ir, edited_ir):
    if not matches:
        return []
    engine = CompilerReportEngine()
    engine.compilers = [
        (name, exe, (*flags, "-ffp-contract=off")) for name, exe, flags in engine.compilers
    ]
    before = _statuses(original_ir, engine.analyze(original))
    after = _statuses(edited_ir, engine.analyze(edited))
    transitions = {
        ("vectorized", "not_vectorized"): "lost",
        ("vectorized", "vectorized"): "retained",
        ("not_vectorized", "vectorized"): "gained",
        ("not_vectorized", "not_vectorized"): "unchanged_scalar",
    }
    evidence = []
    for fname, match in matches:
        old = before[match.original_loop_id]
        updates = {}
        for destination, edited_id in match.updates.items():
            statuses = {}
            for compiler, previous in old.items():
                current = after[edited_id].get(compiler, "unavailable")
                statuses[compiler] = {
                    "before": previous, "after": current,
                    "transition": transitions.get((previous, current), "unknown"),
                }
            updates[destination] = {"edited_loop_id": edited_id, "compilers": statuses}
        evidence.append({
            "function": fname, "original_loop_id": match.original_loop_id,
            "scope": "fused_loop_to_single_update_loop_compiler_remarks",
            "order_analysis": match.order_analysis,
            "updates": updates,
        })
    return evidence


def compare_split_revisions(original_source, edited_source, *, helper_definitions=""):
    """Compare two C++ source revisions using the normal rewrite verification path."""
    from ..analysis_pipeline import AnalysisPipeline
    from ..analyzer import setup_clang

    setup_clang()
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "original.cpp"
        path.write_text(original_source, encoding="utf-8")
        result = AnalysisPipeline()._verify_rewrite(
            original_source, edited_source, path, helper_definitions=helper_definitions,
        )
        return list(result.loop_splits)
