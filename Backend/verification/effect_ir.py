"""Stable expression identities and memory effects for supported flat loops.

The supported language is intentionally the same small language recognized by
``loop_split``.  Unsupported loops are reported instead of being approximated.
An ExpressionID is semantic: source lines and induction-variable names do not
participate in it, so fission and induction renaming preserve the identity.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from ..ast.ir import FunctionIR, LoopInfo
from .loop_split import _BINARY, _READ, _signature_with_coverage


@dataclass(frozen=True, slots=True)
class SourceSpan:
    """A half-open source range for one complete update statement."""

    path: str
    line: int
    column_start: int = 1
    column_end: int = 1_000_000

    def contains(self, line: int, column: int = 0) -> bool:
        if line != self.line:
            return False
        return not column or self.column_start <= column < self.column_end


@dataclass(frozen=True, slots=True)
class MemoryRead:
    array: str
    offset: int


@dataclass(frozen=True, slots=True)
class ExpressionEffect:
    """One supported array update and its stable semantic identity."""

    expression_id: str
    semantic_key: str
    function: str
    loop_id: str
    destination: str
    update_operator: str
    rhs: str
    domain: str
    predicate: str
    operations: tuple[str, ...]
    reads: tuple[MemoryRead, ...]
    predicate_reads: tuple[MemoryRead, ...]
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class UnsupportedLoop:
    loop_id: str
    reason: str


def _reads(expression: str) -> tuple[MemoryRead, ...]:
    return tuple(
        MemoryRead(array, int(offset or "0"))
        for array, offset in dict.fromkeys(_READ.findall(expression))
    )


_OPERATOR_FAMILIES = {"+": "add", "-": "sub", "*": "mul", "/": "div"}


def _operations(update_operator: str, rhs: str) -> tuple[str, ...]:
    operations = []
    if update_operator != "=":
        operations.append(_OPERATOR_FAMILIES[update_operator[0]])
    binary = _BINARY.fullmatch(rhs)
    if binary:
        operations.append(_OPERATOR_FAMILIES[binary[2]])
    return tuple(dict.fromkeys(operations))


def _statement_spans(
    loop: LoopInfo,
    destinations: tuple[str, ...],
) -> dict[str, SourceSpan] | None:
    """Locate updates without confusing array reads on the right-hand side."""
    path = loop.id.rsplit(":", 2)[0]
    text = loop.source_text
    cursor = 0
    spans = {}
    for destination in destinations:
        pattern = re.compile(
            rf"\b{re.escape(destination)}(?:\s*\[\s*{re.escape(loop.induction_var)}\s*\])?"
            rf"\s*(?:\+=|-=|\*=|=)"
        )
        match = pattern.search(text, cursor)
        if not match:
            return None
        end = text.find(";", match.end())
        if end < 0:
            return None
        line_start = text.rfind("\n", 0, match.start()) + 1
        line = loop.line + text.count("\n", 0, match.start())
        spans[destination] = SourceSpan(
            path=path,
            line=line,
            column_start=match.start() - line_start + 1,
            column_end=end - line_start + 1,
        )
        cursor = end + 1
    return spans


def effects_for_loop(
    function: str,
    loop: LoopInfo,
    *,
    allow_scalar: bool = False,
) -> tuple[list[ExpressionEffect], str]:
    """Build effects for one loop, or return a conservative rejection reason."""
    signature, complete = _signature_with_coverage(loop, None, allow_scalar=allow_scalar)
    if not signature:
        return [], "unsupported_loop_shape_or_expression"
    domain, predicate, updates = signature
    destinations = tuple(updates)
    spans = _statement_spans(loop, destinations)
    if spans is None:
        return [], "update_source_span_not_found"
    effects = []
    for destination, update in updates.items():
        update_operator = next(
            op for op in ("+=", "-=", "*=", "=") if update.startswith(op)
        )
        rhs = update[len(update_operator) :]
        semantic_key = "\x1f".join((function, domain, predicate, destination, update))
        digest = hashlib.sha256(semantic_key.encode()).hexdigest()[:20]
        effects.append(
            ExpressionEffect(
                expression_id=f"expr_{digest}",
                semantic_key=semantic_key,
                function=function,
                loop_id=loop.id,
                destination=destination,
                update_operator=update_operator,
                rhs=rhs,
                domain=domain,
                predicate=predicate,
                operations=_operations(update_operator, rhs),
                reads=_reads(rhs),
                predicate_reads=_reads(predicate),
                span=spans[destination],
            )
        )
    return effects, "" if complete else "partial_effects_unsupported_statements_excluded"


def build_effect_ir(
    function: FunctionIR,
    *,
    allow_scalar: bool = False,
) -> tuple[list[ExpressionEffect], list[UnsupportedLoop]]:
    """Extract all supported top-level effects from a FunctionIR."""
    effects = []
    unsupported = []
    for loop in function.loops:
        extracted, reason = effects_for_loop(
            function.signature.name, loop, allow_scalar=allow_scalar
        )
        if reason:
            unsupported.append(UnsupportedLoop(loop.id, reason))
        effects.extend(extracted)
    identifiers = [effect.expression_id for effect in effects]
    if len(identifiers) != len(set(identifiers)):
        # Two equal destinations in equal domains are ambiguous, not two unique
        # expressions that can safely be distinguished by encounter order.
        duplicates = {item for item in identifiers if identifiers.count(item) > 1}
        ambiguous_loops = {
            effect.loop_id for effect in effects if effect.expression_id in duplicates
        }
        effects = [effect for effect in effects if effect.expression_id not in duplicates]
        unsupported.extend(
            UnsupportedLoop(loop_id, "duplicate_semantic_expression_identity")
            for loop_id in sorted(ambiguous_loops)
        )
    return effects, unsupported
