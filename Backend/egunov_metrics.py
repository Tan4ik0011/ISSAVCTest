"""Egunov's metrics, with explicit evidence and undefined-value handling.

Source: the user-supplied dissertation, sec. 3.2.1--3.2.2, eqs. 3.28--3.36.
An estimated improvement is a reason to test a candidate, not a legality proof
or a measured speedup. Unknown quantities are never silently replaced by zero.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
import math
from typing import Literal


Evidence = Literal["compiler_cost_model", "operation_count_model", "measured"]


def _nonnegative(value: float | None, label: str) -> None:
    if value is not None and (isinstance(value, bool) or not math.isfinite(value) or value < 0):
        raise ValueError(f"{label}: finite nonnegative value required")


@dataclass(frozen=True)
class VectorMetrics:
    scalar_cost: float | None = None
    vector_cost: float | None = None
    unaligned_accesses: float | None = None
    total_vector_accesses: float | None = None
    evidence: Evidence = "compiler_cost_model"
    scope: str = "loop_iteration"
    provenance: str = ""

    def __post_init__(self):
        for name in ("scalar_cost", "vector_cost", "unaligned_accesses", "total_vector_accesses"):
            _nonnegative(getattr(self, name), name)
        if self.evidence not in ("compiler_cost_model", "operation_count_model", "measured"):
            raise ValueError("unknown evidence type")
        if self.unaligned_accesses is not None and self.total_vector_accesses is not None:
            if self.unaligned_accesses > self.total_vector_accesses:
                raise ValueError("unaligned accesses exceed total accesses")
        if not self.scope:
            raise ValueError("metric scope required")

    @property
    def potential_speedup(self) -> float | None:
        # Eq. 3.34. A zero-work loop has no defined speedup ratio.
        if self.scalar_cost is None or self.vector_cost in (None, 0):
            return None
        return self.scalar_cost / self.vector_cost

    @property
    def unaligned_fraction(self) -> float | None:
        # Eq. 3.36. Instruction mnemonic 'loadu' is NOT an observed address.
        if self.unaligned_accesses is None or self.total_vector_accesses in (None, 0):
            return None
        return self.unaligned_accesses / self.total_vector_accesses

    def to_dict(self) -> dict:
        return {**asdict(self), "SPV": self.potential_speedup, "U": self.unaligned_fraction}


@dataclass(frozen=True)
class MetricChange:
    potential_speedup_gain: float | None
    unaligned_fraction_reduction: float | None
    alignment_change: str
    decision: str
    reasons: tuple[str, ...]


def compare_vector_metrics(before: VectorMetrics, after: VectorMetrics) -> MetricChange:
    """Eqs. 3.33 and 3.35, without treating infinity or missing data as a win."""
    if before.scope != after.scope or before.evidence != after.evidence:
        raise ValueError("metrics must have the same scope and evidence units")
    s1, s2 = before.potential_speedup, after.potential_speedup
    u1, u2 = before.unaligned_fraction, after.unaligned_fraction
    gs = s2 / s1 if s1 is not None and s1 > 0 and s2 is not None else None
    ru = u1 / u2 if u1 is not None and u2 is not None and u2 > 0 else None
    alignment = "unknown"
    if u1 is not None and u2 is not None:
        alignment = "improved" if u2 < u1 else "regressed" if u2 > u1 else "unchanged"
        if u1 == 0 and u2 == 0:
            alignment = "already_aligned"
        elif u1 > 0 and u2 == 0:
            alignment = "all_accesses_aligned"  # RU undefined, no JSON infinity.
    reasons = []
    if gs is not None and gs < 1:
        reasons.append("potential_speedup_regressed")
    if alignment == "regressed":
        reasons.append("unaligned_fraction_regressed")
    if reasons:
        decision = "metric_regression"
    elif gs is not None and gs > 1 or alignment in ("improved", "all_accesses_aligned"):
        decision = "worth_measuring"
    elif gs is not None and alignment != "unknown":
        decision = "no_modelled_improvement"
    else:
        decision = "insufficient_metric_evidence"
    return MetricChange(gs, ru, alignment, decision, tuple(reasons))


@dataclass(frozen=True)
class MemoryGroup:
    accesses: float
    miss_probability: float

    def __post_init__(self):
        _nonnegative(self.accesses, "accesses")
        if not math.isfinite(self.miss_probability) or not 0 <= self.miss_probability <= 1:
            raise ValueError("miss probability must be in [0, 1]")


def estimate_memory_metrics(groups: tuple[MemoryGroup, ...], *, arithmetic_operations: float,
                            operation_time: float, memory_time: float, cache_time: float) -> dict:
    """Single-cache model in eqs. 3.28--3.32; callers supply calibrated inputs."""
    for name, value in (("arithmetic_operations", arithmetic_operations), ("operation_time", operation_time),
                        ("memory_time", memory_time), ("cache_time", cache_time)):
        _nonnegative(value, name)
        if value is None:
            raise ValueError(f"{name} required")
    nmem = sum(g.accesses * g.miss_probability for g in groups)
    ncache = sum(g.accesses * (1 - g.miss_probability) for g in groups)
    tm = nmem * memory_time + ncache * cache_time
    return {"N_MEM": nmem, "N_CACHE": ncache, "P": nmem / (nmem + ncache) if nmem + ncache else None,
            "T_M": tm, "T_P": tm + arithmetic_operations * operation_time,
            "evidence": "single_cache_model", "measured_speedup": None}


def alignment_cycle(*, element_bytes: int, vector_bytes: int, row_stride_elements: int,
                    rows: int, length: int, matrix_offset_bytes: int, vector_offset_bytes: int,
                    start: int = 0) -> dict:
    """Exact modulo-address geometry, independent of source names or algorithms.

    Counts regular full-width blocks. Boundary buffers, guards and preparation
    must be counted separately in the cost model and whole-function measurement.
    """
    vals = (element_bytes, vector_bytes, row_stride_elements, rows, length,
            matrix_offset_bytes, vector_offset_bytes, start)
    if any(type(v) is not int for v in vals) or element_bytes <= 0 or vector_bytes <= 0:
        raise ValueError("integer geometry with positive element/vector width required")
    if vector_bytes % element_bytes or min(vals[2:]) < 0:
        raise ValueError("nonnegative geometry and integral vector width required")
    width = vector_bytes // element_bytes
    period = width // math.gcd(row_stride_elements, width)
    offsets = [(matrix_offset_bytes + (r * row_stride_elements + start) * element_bytes) % vector_bytes
               for r in range(min(rows, period))]
    vector_offset = (vector_offset_bytes + start * element_bytes) % vector_bytes
    blocks = length // width
    # Each row performs one matrix and one common-vector access per full block.
    frequencies = [rows//period + int(k < rows%period) for k in range(min(rows,period))]
    nu = (sum(count for offset,count in zip(offsets,frequencies) if offset != 0) + rows*int(vector_offset != 0))*blocks
    nt = rows * blocks * 2
    return {"vector_width": width, "alignment_period": period, "required_leading_vectors": len(offsets),
            "matrix_offsets_bytes": offsets, "vector_offset_bytes": vector_offset,
            "different_alignment": any(offset != vector_offset for offset in offsets),
            "full_blocks_per_row": blocks, "scalar_tail_per_row": length % width,
            "baseline_N_U": nu, "baseline_N_T": nt, "baseline_U": nu / nt if nt else None,
            "mvv_geometry_candidate": rows > 1 and blocks > 0 and any(offset != vector_offset for offset in offsets),
            "mvv_legality_proven": False, "speedup_confirmed": False}
