"""Keep actual declarations used by a task; this never transforms kernel code."""

from __future__ import annotations

import copy
import re

from Backend.candidate_patch import function_contract


def relevant_declarations(source, replacement):
    tu, function, _ = function_contract(source)
    raw = source.encode()
    nodes = {
        node.spelling: node
        for node in tu.cursor.get_children()
        if node.kind.name in {"VAR_DECL", "TYPE_ALIAS_DECL", "TYPEDEF_DECL"}
        and node.location.file
        and node.location.file.name == function.location.file.name
    }

    def statement(node):
        start, end = node.extent.start.offset, node.extent.end.offset
        semicolon = raw.find(b";", end)
        if semicolon < 0:
            raise ValueError("Source declaration statement boundary not established")
        return raw[start : semicolon + 1].decode()

    used = (
        set(
            re.findall(
                r"\b[A-Za-z_]\w*\b",
                raw[function.extent.start.offset : function.extent.end.offset].decode()
                + "\n"
                + replacement,
            )
        )
        & nodes.keys()
    )
    pending = list(used)
    while pending:
        text = statement(nodes[pending.pop()])
        dependencies = set(re.findall(r"\b[A-Za-z_]\w*\b", text)) & nodes.keys()
        for name in dependencies - used:
            used.add(name)
            pending.append(name)
    ordered = sorted(
        (nodes[name] for name in used),
        key=lambda n: (n.extent.start.offset, n.location.offset, n.spelling),
    )
    declarations = list(dict.fromkeys(statement(node) for node in ordered))
    types = {
        node.spelling: node.type.get_canonical().spelling
        for node in ordered
        if node.kind.name == "VAR_DECL"
    }
    return {
        "declarations": declarations,
        "types": types,
        "uses_matrix": any("[" in value for value in types.values()),
        "basis": (
            "Declarations and canonical types from fixed SOURCE AST; not a dependence proof"
        ),
    }


def relevant_contract(contract, facts):
    result = copy.deepcopy(contract)
    if not facts["uses_matrix"]:
        # Do not distract a one-dimensional task with unused global matrix extents.
        if "size_domain" in result:
            result["size_domain"] = re.sub(
                r";\s*LEN_2D=\d+(?: \(fixed upstream extent\))?",
                "",
                result["size_domain"],
            )
        if "context_policy" in result:
            result["context_policy"] = re.sub(
                r"; five matrix/flat arrays have \d+\*\d+ elements\.",
                ".",
                result["context_policy"],
            )
    return result
