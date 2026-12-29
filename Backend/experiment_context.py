"""Compact, source-bound task facts for the standalone experiment agent.

Selection changes prompt size only. Native validation always uses the complete
pinned SOURCE and its original immutable environment.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from .candidate_patch import function_contract, harness_contract
from .generation_context import semantic_contract

VERSION = "experiment-task-brief-v1"


def _fact(value: Any, *, basis: str, status: str = "observed", **extra) -> dict:
    return {"status": status, "value": value, "basis": basis, **extra}


def _text(raw: bytes, node) -> str:
    return raw[node.extent.start.offset : node.extent.end.offset].decode()


def _selected_source(source: str, tu, target) -> tuple[str, dict]:
    """Follow source declaration references transitively, preserving source tokens."""
    raw = source.encode()
    filename = target.location.file.name
    top = [
        node
        for node in tu.cursor.get_children()
        if node.location.file and node.location.file.name == filename
    ]
    selected = {target.hash: target}
    pending = [target]
    external_call = False
    while pending:
        current = pending.pop()
        for node in current.walk_preorder():
            referenced = node.referenced
            if node.kind.name == "CALL_EXPR" and (
                referenced is None
                or not referenced.location.file
                or referenced.location.file.name != filename
            ):
                external_call = True
            if referenced is None or not referenced.location.file:
                continue
            if referenced.location.file.name != filename:
                external_call = True
                continue
            # Referenced local variables are already part of their function.
            owner = next(
                (
                    declaration
                    for declaration in top
                    if declaration.extent.start.offset <= referenced.extent.start.offset
                    and referenced.extent.end.offset <= declaration.extent.end.offset
                ),
                None,
            )
            if owner is not None and owner.hash not in selected:
                selected[owner.hash] = owner
                pending.append(owner)
    intervals = sorted(
        (node.extent.start.offset, node.extent.end.offset) for node in selected.values()
    )
    merged: list[list[int]] = []
    for lower, upper in intervals:
        if merged and lower <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], upper)
        else:
            merged.append([lower, upper])
    chunks = []
    for lower, upper in merged:
        chunk = raw[lower:upper].decode()
        # Clang declaration extents omit semicolons, function definitions do not.
        if not chunk.rstrip().endswith("}") or raw[upper : upper + 1] == b";":
            chunk += ";"
        chunks.append(chunk)
    # Keep headers only when a referenced declaration comes from a header.
    headers = (
        re.findall(r"(?m)^\s*#\s*include\s*[<\"].*?[>\"]\s*$", source)
        if external_call
        else []
    )
    # Preserve source macros only when selected tokens refer to them. No invented
    # replacement declarations or guessed types are introduced.
    macros = re.findall(r"(?m)^\s*#\s*define\s+[^\n]*(?:\\\n[^\n]*)*", source)
    selected_text = "\n".join(chunks)
    retained_macros = []
    for _ in range(len(macros) + 1):
        new = [
            macro
            for macro in macros
            if macro not in retained_macros
            and re.search(
                r"\b" + re.escape(re.match(r"\s*#\s*define\s+(\w+)", macro)[1]) + r"\b",
                selected_text,
            )
        ]
        if not new:
            break
        retained_macros.extend(new)
        selected_text += "\n" + "\n".join(new)
    compact = "\n".join([*headers, *retained_macros, *chunks]) + "\n"
    return compact, {
        "policy": "transitive_source_declaration_references",
        "original_bytes": len(raw),
        "selected_bytes": len(compact.encode()),
        "target_lines": [target.extent.start.line, target.extent.end.line],
        "complete_source_required_for_native_validation": True,
        "limit": (
            "Selected declarations are prompt context, "
            "not a replacement harness or alias proof."
        ),
    }


def _accesses(source: str, target) -> list[dict]:
    """Describe source lvalues without claiming dynamic bounds or independence."""
    raw = source.encode()
    accesses = []

    def walk(node, mode="read"):
        children = list(node.get_children())
        kind = node.kind.name
        if (
            kind in {"BINARY_OPERATOR", "COMPOUND_ASSIGNMENT_OPERATOR"}
            and len(children) == 2
        ):
            between = (
                raw[children[0].extent.end.offset : children[1].extent.start.offset]
                .decode()
                .strip()
            )
            if between == "=" or kind == "COMPOUND_ASSIGNMENT_OPERATOR":
                walk(children[0], "write" if between == "=" else "read_write")
                walk(children[1], "read")
                return
        if kind == "ARRAY_SUBSCRIPT_EXPR":
            accesses.append(
                {"expression": _text(raw, node), "mode": mode, "line": node.location.line}
            )
            # Indices always read; a pointer expression may contain another
            # subscript. Its geometry cannot be inferred as an independent access.
            for child in children:
                walk(child, "read")
            return
        if kind == "UNARY_OPERATOR" and any(
            t.spelling in {"++", "--"} for t in node.get_tokens()
        ):
            mode = "read_write"
        for child in children:
            walk(child, mode)

    walk(target)
    return accesses


def _bound(document: dict | None, digest: str, case_id: str | None) -> dict | None:
    if not isinstance(document, dict):
        return None
    if document.get("source_sha256") == digest:
        return document
    # A complete baseline report contains per-case entries, not one source hash.
    for row in document.get("cases", []):
        if (
            isinstance(row, dict)
            and row.get("source_sha256") == digest
            and row.get("case_id") == case_id
        ):
            return row
    return None


def build_brief(
    source: str, *, baseline: dict | None = None, compiler_reports: dict | None = None
) -> dict:
    """Build common A input and additional B/C facts with explicit provenance.

    Caller-supplied compiler/measurement documents must contain source_sha256.
    Facts from unbound documents stay unknown rather than silently borrowing
    measurements from a different revision.
    """
    tu, target, signature = function_contract(source)
    digest = hashlib.sha256(source.encode()).hexdigest()
    context = harness_contract(source)
    contract = semantic_contract(context)
    compact, selection = _selected_source(source, tu, target)
    basis = f"SOURCE sha256:{digest}"
    raw = source.encode()
    accesses = _accesses(source, target)
    loops = [
        {
            "kind": node.kind.name,
            "line": node.location.line,
            "header": _text(raw, node).partition("{")[0].strip()[:240],
        }
        for node in target.walk_preorder()
        if node.kind.name in {"FOR_STMT", "WHILE_STMT", "DO_STMT"}
    ]
    measured = _bound(baseline, digest, context.get("case_id"))
    compiled = _bound(compiler_reports, digest, context.get("case_id"))
    if compiled is None and measured:
        compiled = measured
    lower, upper = selection["target_lines"]
    report_rows = []
    if compiled:
        for row in (compiled.get("reports") or compiled.get("compilers") or [])[:4]:
            report_rows.append(
                {
                    "compiler": row.get("compiler"),
                    "compile_ok": row.get("compile_ok"),
                    "remarks": [
                        remark
                        for remark in row.get("remarks", [])
                        if isinstance(remark.get("line"), int)
                        and lower <= remark["line"] <= upper
                    ][:8],
                }
            )
    measurement_values = {
        key: measured[key]
        for key in ("timings", "runtime", "speedup", "benchmark")
        if measured
        and key in measured
        and measured[key] is not None
        and not (
            isinstance(measured[key], dict)
            and measured[key].get("status") in {"not_measured", "not_run", "unknown"}
        )
    }
    facts = {
        "signature": _fact(signature, basis=basis + ": typed source AST"),
        "size_domain": _fact(
            contract.get("size_domain"), basis="Existing harness contract for " + basis
        ),
        "aliasing": _fact(
            contract.get("alias_policy"), basis="Existing harness contract for " + basis
        ),
        "arithmetic": _fact(
            {key: contract.get(key) for key in ("floating_point_policy", "order_policy")},
            basis="Existing strict arithmetic contract for " + basis,
        ),
        "memory_accesses": _fact(
            accesses[:48],
            basis=basis + ": target AST lvalues; syntactic accesses only",
            omitted=max(0, len(accesses) - 48),
        ),
        "loop_structure": _fact(
            loops[:12],
            basis=basis + ": target AST; not a dependence proof",
            omitted=max(0, len(loops) - 12),
        ),
        "dependencies": _fact(
            None,
            status="unknown",
            basis=basis + ": no dependence proof is available",
            limit="Preserve source inter-iteration order; access summaries are syntactic.",
        ),
        "baseline_validation": _fact(
            measured.get("correctness") if measured else None,
            status="observed" if measured and measured.get("correctness") else "unknown",
            basis="Source-bound baseline report"
            if measured
            else "No source-bound baseline report supplied",
        ),
        "iteration_independence": _fact(
            None,
            status="unknown",
            basis=basis + ": independence has not been established",
            limit=(
                "Read/write expressions and an absent compiler remark "
                "do not establish iteration independence."
            ),
        ),
        "compiler_diagnostics": _fact(
            report_rows,
            status="observed" if report_rows else "unknown",
            basis="Source-bound compiler report, target lines only"
            if report_rows
            else "No source-bound target compiler report supplied",
            flags=compiled.get("flags") if compiled else None,
        ),
        "measurements": _fact(
            measurement_values or None,
            status="observed" if measurement_values else "unknown",
            basis="Source-bound native baseline"
            if measurement_values
            else "No source-bound native measurement supplied",
            limit=(
                "Finite tests and compiler SIMD presence do not prove "
                "equivalence or useful speedup."
            ),
        ),
    }
    return {
        "version": VERSION,
        "source_sha256": digest,
        "source": compact,
        "base": {"source": compact, "contract": contract},
        "facts": facts,
        "selection": selection,
    }
