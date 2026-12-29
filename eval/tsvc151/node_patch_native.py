"""Current-node metadata and structural checks inside the existing runner only.

Parsing uses libclang and the runner's real intrinsic headers. No candidate is
compiled or executed here; unchanged repair hypothesis/promote tools own those
stages. Recovery targets describe uncertain OLD syntax explicitly, while NEW code
must occupy exactly one recognized expression or simple statement.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest, function_contract
from Backend.tsvc_context import source_case
from eval.tsvc151.node_edits import apply_edit, build_catalog
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize
from eval.tsvc151.source_patch_tools import identity, read, validate_request

SIMPLE_STATEMENTS = {"DECL_STMT", "RETURN_STMT", "BREAK_STMT", "CONTINUE_STMT", "NULL_STMT"}
CONTROL_WORDS = {
    "for",
    "while",
    "do",
    "if",
    "else",
    "switch",
    "case",
    "default",
    "try",
    "catch",
    "goto",
}
NESTED_DEFINITIONS = {
    "LAMBDA_EXPR",
    "FUNCTION_DECL",
    "FUNCTION_TEMPLATE",
    "CLASS_DECL",
    "STRUCT_DECL",
    "UNION_DECL",
    "ENUM_DECL",
    "TYPEDEF_DECL",
    "TYPE_ALIAS_DECL",
}


def metadata_metrics(parses):
    return {
        "ast_parse_invocations": parses,
        "compiler_invocations": 0,
        "runtime_invocations": 0,
        "compilation_attempted": False,
        "experiments_executed": 0,
        "executed": False,
        "proof": False,
    }


def _tokens(fn):
    return [
        {
            "code": t.spelling,
            "start": t.extent.start.offset,
            "end": t.extent.end.offset,
            "kind": t.kind.name,
        }
        for t in fn.get_tokens()
        if t.kind.name != "COMMENT"
    ]


def _diagnostics(tu, start, end):
    result = []
    for diagnostic in tu.diagnostics:
        if diagnostic.severity < 3:
            continue
        location = diagnostic.location
        offset = (
            location.offset if location.file and location.file.name == tu.spelling else None
        )
        result.append(
            {
                "diagnostic": str(diagnostic),
                "severity": diagnostic.severity,
                "line": location.line,
                "column": location.column,
                "replacement_byte_offset": offset - start
                if offset is not None and start <= offset <= end
                else None,
            }
        )
    return result


def _statement_position(node, parents):
    parent = parents.get(node.hash)
    if parent is None:
        return False
    if parent.kind.name == "COMPOUND_STMT":
        return True
    children = list(parent.get_children())
    if not children:
        return False
    if parent.kind.name in {"FOR_STMT", "WHILE_STMT", "SWITCH_STMT"}:
        return children[-1].hash == node.hash
    if parent.kind.name == "DO_STMT":
        return children[0].hash == node.hash
    if parent.kind.name == "IF_STMT":
        return any(n.hash == node.hash for n in children[1:])
    return False


def _simple(node):
    descendants = list(node.walk_preorder())
    if any(n.kind.name in NESTED_DEFINITIONS for n in descendants):
        return False
    if node.kind.name == "DECL_STMT":
        return all(n.kind.name == "VAR_DECL" for n in node.get_children())
    return node.kind.name in SIMPLE_STATEMENTS or node.kind.is_expression()


def _semicolon_end(end, tokens):
    following = next((t for t in tokens if t["start"] >= end), None)
    if following is not None and following["code"] == ";":
        return following["end"]
    return end


def _recovery_statements(tokens):
    """Only balanced, brace-free, semicolon-terminated lexical statements.

    Parentheses prevent for-header semicolons from becoming statement targets.
    Braces delimit blocks; they can never enter a recovery target. This is a
    conservative selection boundary, not a claim that the old code is valid C++.
    """
    start = None
    parens = brackets = 0
    invalid = False
    for index, token in enumerate(tokens):
        code = token["code"]
        if code in {"{", "}"}:
            start = None
            invalid = parens != 0 or brackets != 0
            continue
        if start is None:
            start = index
        if code == "(":
            parens += 1
        elif code == ")":
            parens -= 1
        elif code == "[":
            brackets += 1
        elif code == "]":
            brackets -= 1
        if parens < 0 or brackets < 0:
            invalid = True
        if code != ";" or parens or brackets:
            continue
        group = tokens[start : index + 1]
        if (
            not invalid
            and group[0]["code"] not in CONTROL_WORDS
            and not any(t["code"] in {"{", "}", ":"} for t in group)
        ):
            yield group[0]["start"], token["end"]
        start = None
        invalid = False


def collect_targets(
    candidate, tu, fn, start, end, *, recovery=True, allow_entire_replacement=False
):
    """Return exact byte ranges relative to the CURRENT replacement."""
    raw = candidate.encode()
    nodes = list(fn.walk_preorder())
    parents = {child.hash: node for node in nodes for child in node.get_children()}
    tokens = _tokens(fn)
    diagnostics = _diagnostics(tu, start, end)
    errors = [
        d["replacement_byte_offset"] + start
        for d in diagnostics
        if d["replacement_byte_offset"] is not None
    ]
    rows = {}

    def add(left, right, kind, cursor_kind, basis, declaration_names=None):
        if not start <= left < right <= end:
            return
        if (
            not allow_entire_replacement
            and not raw[start:left].strip()
            and not raw[right:end].strip()
        ):
            return
        text = raw[left:right].decode()
        inside = [t for t in tokens if left <= t["start"] < right]
        if any(t["code"] in {"{", "}"} for t in inside):
            return
        key = kind, left - start, right - start
        existing = rows.get(key)
        if existing and existing["cursor_kind"] != "UNEXPOSED_EXPR":
            return
        row = {
            "kind": kind,
            "start_byte": left - start,
            "end_byte": right - start,
            "code": text,
            "cursor_kind": cursor_kind,
            "selection_basis": basis,
        }
        if declaration_names:
            row["declaration_names"] = declaration_names
        rows[key] = row

    for node in nodes:
        left, right = node.extent.start.offset, node.extent.end.offset
        if (
            not node.location.file
            or node.location.file.name != fn.location.file.name
            or not start <= left < right <= end
            or not _simple(node)
        ):
            continue
        uncertain = any(left <= offset < right for offset in errors)
        if node.kind.is_expression() and not uncertain:
            add(left, right, "expression", node.kind.name, "clang_ast")
        if _statement_position(node, parents):
            right = (
                _semicolon_end(right, tokens) if raw[right - 1 : right] != b";" else right
            )
            # A recovered declaration ending before an unexpected token is not
            # a complete statement. Only an immediate semicolon qualifies.
            if raw[right - 1 : right] == b";" and not any(
                left <= offset < right for offset in errors
            ):
                names = [
                    n.spelling for n in node.get_children() if n.kind.name == "VAR_DECL"
                ]
                add(left, right, "statement", node.kind.name, "clang_ast", names)
    if recovery:
        for left, right in _recovery_statements(tokens):
            if any(left <= offset < right for offset in errors):
                add(
                    left,
                    right,
                    "statement",
                    "RECOVERY_STATEMENT",
                    "conservative_statement_tokens",
                )
    return sorted(rows.values(), key=lambda r: (r["start_byte"], r["end_byte"], r["kind"]))


def _current_context(source, current):
    if not isinstance(current, dict) or not isinstance(current.get("request"), dict):
        raise ValueError("Use a saved current proposal")
    case = source_case(source)
    patch = validate_request(current["request"], case["minimum_n"] if case else 40)
    description = describe_source(source)
    candidate = materialize(source, description, patch)
    if digest(candidate) != current.get("candidate_sha256"):
        raise ValueError("Current candidate bytes differ from the saved candidate hash")
    region = next(r for r in description["regions"] if r["region_id"] == patch["region_id"])
    prefix = "".join("#include <" + h + ">\n" for h in patch["headers"])
    start = len(prefix.encode()) + region["start"]
    end = start + len(patch["replacement"].encode())
    tu, fn, signature = function_contract(candidate)
    return candidate, description, start, end, tu, fn, signature


def describe_nodes(source, current):
    candidate, _, start, end, tu, fn, _ = _current_context(source, current)
    return {
        **build_catalog(current, collect_targets(candidate, tu, fn, start, end)),
        **metadata_metrics(2),
        "status": "nodes_described",
        "diagnostics": _diagnostics(tu, start, end),
        "scope": "CURRENT expression/simple-statement metadata; no equivalence claim",
    }


def validate_nodes(source, current, catalog, action):
    candidate, description, start, end, tu, fn, signature = _current_context(
        source, current
    )
    parses = 2
    diagnostics = _diagnostics(tu, start, end)
    try:
        trusted = build_catalog(current, collect_targets(candidate, tu, fn, start, end))
        supplied = build_catalog(current, catalog["targets"])
        if supplied != trusted or any(
            catalog.get(k) != trusted[k]
            for k in ("patch_id", "candidate_sha256", "replacement_sha256")
        ):
            raise ValueError(
                "Target catalog differs from the current isolated AST metadata"
            )
        patch, revision = apply_edit(current, trusted, action)
        case = source_case(source)
        patch = validate_request(patch, case["minimum_n"] if case else 40)
        updated = materialize(source, description, patch)
        updated_end = start + len(patch["replacement"].encode())
        parses += 1
        updated_tu, updated_fn, updated_signature = function_contract(updated)
        diagnostics = _diagnostics(updated_tu, start, updated_end)
        if updated_signature != signature:
            raise ValueError("Node edit changed the fixed function signature")
        recognized = collect_targets(
            updated,
            updated_tu,
            updated_fn,
            start,
            updated_end,
            recovery=False,
            allow_entire_replacement=True,
        )
        delta = 0
        for edit in sorted(revision["edits"], key=lambda e: e["start_byte"]):
            code = edit["code"]
            left = edit["start_byte"] + delta
            right = left + len(code.encode())
            left += len(code.encode()) - len(code.lstrip().encode())
            right -= len(code.encode()) - len(code.rstrip().encode())
            if not any(
                t["kind"] == edit["kind"]
                and t["start_byte"] == left
                and t["end_byte"] == right
                for t in recognized
            ):
                raise ValueError(
                    "Updated code is not exactly one recognized " + edit["kind"]
                )
            if any(
                d["replacement_byte_offset"] is not None
                and left <= d["replacement_byte_offset"] < right
                for d in diagnostics
            ):
                raise ValueError("Updated node has a local C++ parse/type diagnostic")
            delta += len(code.encode()) - (edit["end_byte"] - edit["start_byte"])
        return {
            **metadata_metrics(parses),
            "status": "node_validated",
            "structural_validated": True,
            "updated_request": patch,
            "revision": revision,
            "candidate_sha256": digest(updated),
            "diagnostics": diagnostics,
        }
    except (KeyError, TypeError, ValueError) as exc:
        return {
            **metadata_metrics(parses),
            "status": "node_rejected",
            "structural_validated": False,
            "reason": str(exc),
            "diagnostics": diagnostics,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    folder = parser.parse_args().output
    if os.name != "posix" or os.environ.get("LLM_ENABLED") != "0":
        raise RuntimeError("Use the existing isolated runner only")
    # Import after the isolation guard: host adapters never parse CURRENT.
    from eval.tsvc151.node_patch_tools import node_binding

    request = read(folder / "request.json")
    source = (folder / "source.cpp").read_bytes().decode("utf-8")
    current = request["current"]
    case = source_case(source)
    if case is None:
        raise ValueError("Node metadata requires pinned SOURCE")
    binding = node_binding(source, case["id"], current)
    if request.get("binding") != binding:
        raise ValueError("Node metadata source/current/helper binding differs")
    if digest((folder / "candidate.cpp").read_bytes().decode("utf-8")) != current.get(
        "candidate_sha256"
    ):
        raise ValueError("Saved CURRENT candidate artifact bytes differ")
    if request["action"] == "describe_nodes":
        result = describe_nodes(source, current)
    elif request["action"] == "validate_nodes":
        result = validate_nodes(source, current, request["catalog"], request["edit_action"])
        if result["structural_validated"]:
            description = describe_source(source)
            candidate = materialize(source, description, result["updated_request"])
            # This extra trusted SOURCE parse only materializes an audit artifact.
            result["ast_parse_invocations"] += 1
            (folder / "updated-candidate.cpp").write_bytes(candidate.encode())
    else:
        raise ValueError("Unknown node metadata action")
    write_json(
        folder / "result.json",
        {**result, "binding": binding, "request_sha256": identity(request)},
    )


if __name__ == "__main__":
    main()
