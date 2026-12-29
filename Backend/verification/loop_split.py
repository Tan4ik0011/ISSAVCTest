"""Recognize flat loop distribution and check the order of affine array accesses."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..ast.ir import LoopInfo

_NAME = r"[A-Za-z_]\w*"
_OFFSET = r"[+-]\s*[1-9][0-9]{0,8}"
_CELL = rf"{_NAME}\s*\[\s*@\s*(?:{_OFFSET})?\s*\]"
_READ = re.compile(rf"({_NAME})\[@({_OFFSET})?\]")
_ATOM = rf"(?:{_CELL}|{_NAME}|[0-9]+)"
_TEST = rf"{_ATOM}\s*(?:>=|<=|==|!=|<|>)\s*{_ATOM}"
_LOOP = re.compile(
    rf"for\s*\(\s*(?P<header>int\s+@\s*=\s*0\s*;\s*@\s*<\s*{_NAME}"
    rf"(?:\s*-\s*1)?\s*;\s*(?:@\s*\+\+|\+\+\s*@))\s*\)\s*\{{\s*"
    rf"(?:if\s*\(\s*(?P<condition>{_TEST})\s*\)\s*\{{(?P<guarded>[^{{}}]+)\}}"
    rf"|(?P<plain>[^{{}}]+))\s*\}}",
)
_UPDATE = re.compile(rf"({_NAME})\s*\[\s*@\s*\]\s*(\+=|-=|\*=|=)\s*(.+)", re.S)
_SCALAR_UPDATE = re.compile(rf"({_NAME})\s*(\+=|-=|\*=|=)\s*(.+)", re.S)
_BINARY = re.compile(rf"({_ATOM})\s*([+*/-])\s*({_ATOM})")
_CALL = re.compile(rf"({_NAME})\s*\(\s*({_ATOM})\s*,\s*({_ATOM})\s*\)")
_HELPER = re.compile(
    rf"float\s+({_NAME})\s*\(\s*float\s+({_NAME})\s*,\s*float\s+({_NAME})"
    rf"\s*\)\s*\{{\s*return\s+\2\s*([+*/-])\s*\3\s*;\s*\}}",
)


@dataclass(slots=True)
class LoopSplit:
    original_loop_id: str
    updates: dict[str, str]
    order_analysis: dict


def _signature_with_coverage(
    loop: LoopInfo, helper: re.Match | None, *, allow_scalar: bool = False
):
    """Return a normalized array-update signature and whether coverage is complete.

    Partial coverage is useful for expression provenance only.  Correctness
    callers use ``_signature`` below, which still rejects every skipped statement.
    """
    if not loop.induction_var or loop.nested or "@" in loop.source_text:
        return None, False
    text = re.sub(rf"\b{re.escape(loop.induction_var)}\b", "@", loop.source_text)
    match = _LOOP.fullmatch(text.strip())
    if not match:
        return None, False
    statements = (match["guarded"] or match["plain"]).strip().split(";")
    if statements.pop().strip():
        return None, False
    updates = {}
    complete = True
    for statement in statements:
        update = _UPDATE.fullmatch(statement.strip())
        if update is None and allow_scalar:
            update = _SCALAR_UPDATE.fullmatch(statement.strip())
        if not update:
            complete = False
            continue
        destination, operator, rhs = update.groups()
        if destination in updates:
            return None, False
        call = _CALL.fullmatch(rhs.strip())
        if call and helper and call[1] == helper[1]:
            rhs = call[2] + helper[4] + call[3]
        if not (_BINARY.fullmatch(rhs.strip()) or re.fullmatch(_ATOM, rhs.strip())):
            complete = False
            continue
        updates[destination] = operator + re.sub(r"\s+", "", rhs)
    if not updates:
        return None, False
    # Compare the full iteration domain and predicate, including operand order.
    return (
        re.sub(r"\s+", "", match["header"]),
        re.sub(r"\s+", "", match["condition"] or ""),
        updates,
    ), complete


def _signature(loop: LoopInfo, helper: re.Match | None):
    signature, complete = _signature_with_coverage(loop, helper)
    return signature if complete else None


def _order_analysis(updates, condition, pass_order):
    """Compare accesses to the same cell in different statements of a unit-stride loop."""
    original_rank = {name: rank for rank, name in enumerate(updates)}
    pass_rank = {name: rank for rank, name in enumerate(pass_order)}
    dependences = []
    for reader, expression in updates.items():
        for writer, shift in dict.fromkeys(_READ.findall(expression)):
            if writer == reader or writer not in updates:
                continue
            # read at i addresses the cell written by the other update at i + offset.
            offset = int(shift or "0")
            original_first = offset > 0 or (
                offset == 0 and original_rank[reader] < original_rank[writer]
            )
            split_first = pass_rank[reader] < pass_rank[writer]
            dependences.append({
                "array": writer,
                "reader_update": reader,
                "read_offset": offset,
                "min_iterations": abs(offset) + 1,
                "original_order": "read_before_write" if original_first
                else "write_before_read",
                "split_order": "read_before_write" if split_first else "write_before_read",
                "preserved": original_first == split_first,
            })
    changed = any(not dep["preserved"] for dep in dependences)
    # A write may affect a subsequent evaluation of the duplicated predicate.
    if any(array in updates for array, _ in _READ.findall(condition)):
        status = "unknown"
    elif changed:
        status = "unknown" if condition else "violated"
    else:
        status = "preserved"
    return {
        "status": status,
        "scope": "Array access order between the matched updates",
        "assumption": "Disjoint named arrays, valid accesses, ordinary nonvolatile "
        "memory, invariant external inputs and no intervening mutations; "
        "iteration ranges must overlap.",
        "pass_order": pass_order,
        "dependences": dependences,
    }


def recognize_split(
    source: LoopInfo, destinations: dict[str, LoopInfo], helper_definitions: str,
) -> LoopSplit | None:
    original = _signature(source, None)
    if not original or original[2].keys() != destinations.keys():
        return None
    helper = _HELPER.fullmatch(helper_definitions.strip())
    for name, target in destinations.items():
        edited = _signature(target, helper)
        if edited != (original[0], original[1], {name: original[2][name]}):
            return None
    return LoopSplit(
        source.id, {name: target.id for name, target in destinations.items()},
        _order_analysis(original[2], original[1], list(destinations)),
    )
