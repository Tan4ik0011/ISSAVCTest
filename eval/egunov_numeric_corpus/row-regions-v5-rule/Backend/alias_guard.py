"""Deterministic range proofs for guarded element-wise vectorization.

The proof is deliberately small: it accepts one half-open affine loop and
describes the exact element ranges touched by its destination and read-only
source arrays.  Code generation may use the proof to emit a runtime
``no-overlap`` check and retain the original scalar loop as a fallback.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Mapping


_BOUND = re.compile(r"(?:0|[1-9]\d*|[A-Za-z_]\w*)")


@dataclass(frozen=True, slots=True)
class AliasAccessRange:
    """One proven half-open element range ``array[begin:end]``."""

    array: str
    begin: str
    end: str
    min_offset: int
    max_offset: int


@dataclass(frozen=True, slots=True)
class AliasRangeProof:
    """Ranges whose disjointness is sufficient for the SIMD fast path."""

    destination: AliasAccessRange
    sources: tuple[AliasAccessRange, ...]
    lower: str
    upper: str

    @property
    def arrays(self) -> tuple[str, ...]:
        return (self.destination.array, *(item.array for item in self.sources))

    def summary(self) -> str:
        ranges = (self.destination, *self.sources)
        return "; ".join(
            f"{item.array}[{item.begin},{item.end})" for item in ranges
        )


def prove_elementwise_alias_ranges(
    *,
    destination: str,
    reads: Iterable[tuple[str, int]],
    lower: str,
    upper: str,
    pointer_types: Mapping[str, str],
) -> AliasRangeProof | None:
    """Prove ranges for a simple ``for (i=lower; i<upper; ++i)`` loop.

    The accepted bound grammar intentionally excludes calls, dereferences and
    arithmetic with side effects.  A different source pointer may have affine
    constant offsets.  An offset access through the destination itself is a
    real in-place recurrence and cannot be repaired by a pointer-alias guard.
    """

    lower = _clean_bound(lower)
    upper = _clean_bound(upper)
    if lower is None or upper is None:
        return None
    # A non-negative literal lower bound makes the generated pointer
    # arithmetic valid.  Symbolic lower bounds require stronger preconditions
    # than are currently represented by EvidencePack.
    if not lower.isdigit():
        return None
    if destination not in pointer_types:
        return None

    grouped: dict[str, list[int]] = {}
    for array, offset in reads:
        if array not in pointer_types:
            return None
        grouped.setdefault(array, []).append(int(offset))

    if any(offset != 0 for offset in grouped.get(destination, ())):
        return None

    destination_type = pointer_types[destination]
    source_ranges: list[AliasAccessRange] = []
    for array in sorted(grouped):
        if array == destination:
            continue
        # Comparing address intervals in bytes supports different pointee
        # types, but the trusted SIMD renderer currently requires one element
        # type.  Keep that invariant explicit in the proof.
        if pointer_types[array] != destination_type:
            return None
        offsets = grouped[array]
        source_ranges.append(_range(array, lower, upper, min(offsets), max(offsets)))

    if not source_ranges:
        return None
    return AliasRangeProof(
        destination=_range(destination, lower, upper, 0, 0),
        sources=tuple(source_ranges),
        lower=lower,
        upper=upper,
    )


def _clean_bound(value: str) -> str | None:
    compact = re.sub(r"\s+", "", value.strip())
    while compact.startswith("(") and compact.endswith(")"):
        compact = compact[1:-1]
    return compact if _BOUND.fullmatch(compact) else None


def _range(
    array: str,
    lower: str,
    upper: str,
    min_offset: int,
    max_offset: int,
) -> AliasAccessRange:
    return AliasAccessRange(
        array=array,
        begin=_offset_expression(lower, min_offset),
        # The loop upper bound is exclusive.  The largest accessed index is
        # upper-1+max_offset, hence the half-open end is upper+max_offset.
        end=_offset_expression(upper, max_offset),
        min_offset=min_offset,
        max_offset=max_offset,
    )


def _offset_expression(base: str, offset: int) -> str:
    if offset == 0:
        return base
    operator = "+" if offset > 0 else "-"
    return f"({base} {operator} {abs(offset)})"
