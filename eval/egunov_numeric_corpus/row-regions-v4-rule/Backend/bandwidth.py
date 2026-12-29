"""Memory bandwidth estimation + Roofline model for Level 7 — Architectural.

Estimates the memory bandwidth required by a loop, compares it to
theoretical peak bandwidth, and provides a roofline analysis that
identifies whether a loop is compute-bound or memory-bound.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

# Theoretical peak bandwidth (GB/s) per memory channel configuration
_PEAK_BANDWIDTH: dict[str, float] = {
    "DDR4-3200_1ch": 25.6,
    "DDR4-3200_2ch": 51.2,
    "DDR5-4800_2ch": 76.8,
    "DDR5-5600_2ch": 89.6,
    "HBM2e_1ch": 460.0,
    "HBM3_1ch": 819.0,
}

# Peak FLOPS (GFLOPS/s) for common architectures
_PEAK_FLOPS: dict[str, float] = {
    "skylake_avx512_1c": 64.0,     # 1 core @ 3.0 GHz, AVX512 FMA
    "skylake_avx512_2c": 128.0,
    "skylake_avx2_1c": 32.0,       # 1 core, AVX2 FMA
    "zen4_avx512_1c": 96.0,        # 1 core @ 3.0 GHz
    "graviton3_neon_1c": 48.0,     # 1 core, NEON
    "a100_tensor_1c": 312.0,       # 1 SM, Tensor Core
}


@dataclass(slots=True, frozen=True)
class RooflineProfile:
    """Predefined roofline profile for a CPU/GPU architecture."""
    name: str
    peak_fp_gflops: float      # peak compute — GFLOPS/s
    peak_bw_gbs: float          # peak memory bandwidth — GB/s
    description: str = ""


_ROOFLINE_PROFILES: dict[str, RooflineProfile] = {
    "skylake_avx512": RooflineProfile(
        name="Skylake AVX-512",
        peak_fp_gflops=64.0,
        peak_bw_gbs=_PEAK_BANDWIDTH["DDR4-3200_2ch"],
        description="Intel Skylake, 1 core, AVX-512 FMA, DDR4-3200 2ch",
    ),
    "skylake_avx2": RooflineProfile(
        name="Skylake AVX2",
        peak_fp_gflops=32.0,
        peak_bw_gbs=_PEAK_BANDWIDTH["DDR4-3200_2ch"],
        description="Intel Skylake, 1 core, AVX2 FMA, DDR4-3200 2ch",
    ),
    "zen4_avx512": RooflineProfile(
        name="Zen 4 AVX-512",
        peak_fp_gflops=96.0,
        peak_bw_gbs=_PEAK_BANDWIDTH["DDR5-5600_2ch"],
        description="AMD Zen 4, 1 core, AVX-512 FMA, DDR5-5600 2ch",
    ),
    "graviton3": RooflineProfile(
        name="Graviton3 NEON",
        peak_fp_gflops=48.0,
        peak_bw_gbs=_PEAK_BANDWIDTH["DDR5-4800_2ch"],
        description="AWS Graviton3, 1 core, NEON, DDR5-4800 2ch",
    ),
    "nvidia_a100": RooflineProfile(
        name="NVIDIA A100",
        peak_fp_gflops=312.0,
        peak_bw_gbs=_PEAK_BANDWIDTH["HBM2e_1ch"],
        description="NVIDIA A100, 1 SM, Tensor Core, HBM2e",
    ),
}


def get_roofline_profile(name: str) -> RooflineProfile | None:
    """Look up a roofline profile by name (case-insensitive prefix match)."""
    name_lower = name.lower()
    for key, profile in _ROOFLINE_PROFILES.items():
        if key == name_lower or name_lower.startswith(key):
            return profile
    return None


# ── Roofline analysis ────────────────────────────────────────────────────


@dataclass(slots=True, frozen=True)
class RooflineResult:
    """Result of a roofline analysis for one loop."""
    loop_id: str = ""
    flops_per_iter: int = 0
    bytes_per_iter: int = 0
    operational_intensity: float = 0.0        # FLOPs/Byte
    ridge_point: float = 0.0                  # OI where compute=memory bound
    predicted_gflops: float = 0.0
    bound_by: str = "unknown"                 # "compute" | "memory" | "unknown"
    bottleneck_detail: str = ""
    profile_name: str = ""


def analyze_roofline(
    flops_per_iter: int,
    bytes_per_iter: int,
    profile: RooflineProfile,
    loop_id: str = "",
) -> RooflineResult:
    """Run roofline analysis on loop metrics.

    Args:
        flops_per_iter: FLOPs executed per loop iteration.
        bytes_per_iter: bytes moved between memory and CPU per iteration.
        profile: target architecture profile.
        loop_id: optional identifier for the loop.

    Returns:
        RooflineResult with predicted performance and bottleneck classification.
    """
    if bytes_per_iter <= 0 or flops_per_iter <= 0:
        return RooflineResult(
            loop_id=loop_id,
            bound_by="unknown",
            bottleneck_detail="Недостаточно данных для анализа",
            profile_name=profile.name,
        )

    oi = flops_per_iter / bytes_per_iter
    ridge = profile.peak_fp_gflops / profile.peak_bw_gbs if profile.peak_bw_gbs > 0 else float("inf")

    # Memory-bound ceiling: BW * OI
    memory_bound_gflops = profile.peak_bw_gbs * oi
    predicted = min(profile.peak_fp_gflops, memory_bound_gflops)

    if oi < ridge:
        bound_by = "memory"
        detail = (
            f"Операционная интенсивность {oi:.2f} FLOPs/Byte "
            f"(ниже ridge-точки {ridge:.2f}). "
            f"Пик: {predicted:.1f} GFLOPS/s (ограничение по памяти)."
        )
    else:
        bound_by = "compute"
        detail = (
            f"Операционная интенсивность {oi:.2f} FLOPs/Byte "
            f"(выше ridge-точки {ridge:.2f}). "
            f"Пик: {predicted:.1f} GFLOPS/s (ограничение по вычислениям)."
        )

    return RooflineResult(
        loop_id=loop_id,
        flops_per_iter=flops_per_iter,
        bytes_per_iter=bytes_per_iter,
        operational_intensity=round(oi, 2),
        ridge_point=round(ridge, 2),
        predicted_gflops=round(predicted, 1),
        bound_by=bound_by,
        bottleneck_detail=detail,
        profile_name=profile.name,
    )


def roofline_to_fact(result: RooflineResult) -> dict[str, object] | None:
    """Convert a roofline result into a fact dict for the analysis pipeline."""
    if result.bound_by == "unknown":
        return None
    return {
        "fact": "roofline_analysis",
        "attributes": {
            "loop_id": result.loop_id,
            "flops_per_iter": result.flops_per_iter,
            "bytes_per_iter": result.bytes_per_iter,
            "operational_intensity": result.operational_intensity,
            "predicted_gflops": result.predicted_gflops,
            "bound_by": result.bound_by,
            "profile": result.profile_name,
        },
        "confidence": 0.85,
        "source": "bandwidth",
    }


def roofline_to_annotation(result: RooflineResult) -> str | None:
    """Format a roofline result as a diagnostic annotation string."""
    if result.bound_by == "unknown":
        return None

    emoji = "💾" if result.bound_by == "memory" else "⚡"
    return (
        f"ROOF01: {emoji} {result.bound_by.upper()}-bound "
        f"(OI={result.operational_intensity:.2f} FLOPs/Byte, "
        f"~{result.predicted_gflops:.0f} GFLOPS/s). "
        f"{result.bottleneck_detail.split('.')[0]}."
    )


# ── Original bandwidth estimation (kept for backward compat) ────────────


def estimate_bandwidth(
    source_lines: list[str],
    for_line: int,
    *,
    clock_ghz: float = 3.0,
    bytes_per_element: int = 8,
) -> dict[str, object]:
    """Estimate memory bandwidth for a for-loop.

    Returns a dict with estimated bandwidth and comparison to peak.
    """
    # Count array accesses in the loop body
    body = _extract_loop_body(source_lines, for_line)
    if not body:
        return {}

    # Count distinct array reads and writes
    reads = set()
    writes = set()
    for m in re.finditer(r"(\w+)\s*\[", body):
        name = m.group(1)
        if name in {"if", "for", "while", "sizeof", "switch", "return"}:
            continue
        # Determine if it's a write (LHS of assignment)
        pos = m.end()
        after = body[pos:pos + 20]
        writes.add(name)  # Simplification: treat all array refs as potential reads+writes

    total_accesses = len(reads | writes)

    # Estimate flops per iteration from operators
    flop_count = len(re.findall(r"[+\-*/]", body))

    # Rough bandwidth estimate: each distinct array accessed once per iteration
    # at 8 bytes per element
    bytes_per_iter = total_accesses * bytes_per_element
    # Assume typical loop runs ~1024 iterations
    assumed_iters = 1024
    total_bytes = bytes_per_iter * assumed_iters

    # Rough time estimate based on flops
    assumed_flops = flop_count * assumed_iters
    time_seconds = assumed_flops / (clock_ghz * 1e9) if assumed_flops > 0 else 1e-6

    bw_gbs = (total_bytes / 1e9) / max(time_seconds, 1e-9) if time_seconds > 0 else 0

    return {
        "arrays_detected": total_accesses,
        "bytes_per_iteration": bytes_per_iter,
        "estimated_flops": flop_count,
        "estimated_bandwidth_gbs": round(bw_gbs, 1),
        "ddr4_2ch_peak": _PEAK_BANDWIDTH["DDR4-3200_2ch"],
        "ddr5_2ch_peak": _PEAK_BANDWIDTH["DDR5-5600_2ch"],
    }


def _extract_loop_body(
    source_lines: list[str], for_line: int
) -> str:
    """Extract the body of a for-loop starting at for_line (1-indexed)."""
    if for_line < 1 or for_line > len(source_lines):
        return ""
    # Find the opening brace
    brace_line = None
    for i in range(for_line - 1, len(source_lines)):
        if "{" in source_lines[i]:
            brace_line = i
            break
    if brace_line is None:
        return ""

    # Count braces to find the closing one
    depth = 0
    body_lines = []
    started = False
    for i in range(brace_line, len(source_lines)):
        line = source_lines[i]
        for ch in line:
            if ch == "{":
                depth += 1
                started = True
            elif ch == "}":
                depth -= 1
        if started:
            body_lines.append(line)
            if depth == 0:
                break

    return "\n".join(body_lines)


def bandwidth_to_annotation(
    bw_estimate: dict[str, object], for_line: int
) -> str | None:
    """Generate an annotation string from a bandwidth estimate."""
    if not bw_estimate:
        return None

    bw = bw_estimate.get("estimated_bandwidth_gbs", 0)
    ddr4 = bw_estimate.get("ddr4_2ch_peak", 51.2)
    ddr5 = bw_estimate.get("ddr5_2ch_peak", 89.6)

    if isinstance(bw, (int, float)) and bw > ddr5:
        return (
            f"BAN01: оценка пропускной способности ~{bw:.0f} ГБ/с "
            f"(выше DDR5-5600 2ch ~{ddr5:.0f} ГБ/с). "
            f"Возможно, данные помещаются в кэш."
        )
    elif isinstance(bw, (int, float)) and bw > ddr4:
        return (
            f"BAN01: оценка пропускной способности ~{bw:.0f} ГБ/с "
            f"(выше DDR4-3200 2ch ~{ddr4:.0f} ГБ/с, "
            f"но в пределах DDR5 ~{ddr5:.0f} ГБ/с)."
        )
    elif isinstance(bw, (int, float)) and bw > 0:
        return (
            f"BAN01: оценка пропускной способности ~{bw:.0f} ГБ/с "
            f"(в пределах DDR4 ~{ddr4:.0f} ГБ/с)."
        )
    return None
