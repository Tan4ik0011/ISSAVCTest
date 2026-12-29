"""Conservative selection scoped to an explicit matrix, never to all inputs."""
from __future__ import annotations

import math

from .benchmark_stats import summarize_paired_timings
from .checked_row_simd import ROW_VARIANTS

ROW_BENCH_GEOMETRIES = tuple((64,n,n+pad,1) for n in (64,256,1024) for pad in (0,1,2))
COMPILERS = ("GCC", "Clang")


def select_row_candidate(performance, validated_variants):
    if not isinstance(performance,list):
        performance = []
    expected = {(compiler,*geometry) for compiler in COMPILERS for geometry in ROW_BENCH_GEOMETRIES}
    evaluations = {}
    accepted = []
    for variant in ROW_VARIANTS:
        rows = [p for p in performance if isinstance(p,dict) and p.get("variant") == variant]
        reasons = []
        if variant not in validated_variants:
            reasons.append("verification_missing")
        keys = [(p.get("compiler"),p.get("rows"),p.get("n"),p.get("lda"),p.get("start")) for p in rows]
        well_formed = all(isinstance(key[0],str) and all(type(v) is int for v in key[1:]) for key in keys)
        if not well_formed or len(keys) != len(expected) or set(keys) != expected:
            reasons.append("incomplete_measurements")
        scores = []
        bounds = []
        for p in rows:
            try:
                original = p["original_samples_us"]
                candidate = p["optimized_samples_us"]
                if p.get("valid") is not True or len(original) < 9 or len(original)%2 == 0:
                    raise ValueError("insufficient validated paired samples")
                stats = summarize_paired_timings(original,candidate)
            except (KeyError,TypeError,ValueError):
                reasons.append("invalid_samples")
                continue
            if min(stats["original_median_us"],stats["optimized_median_us"]) < 1.0:
                reasons.append("clock_limited")
            if stats["speedup_cv"] > 0.10:
                reasons.append("unstable")
            if stats["speedup_ci_low"] <= 1.0:
                reasons.append("no_confirmed_gain")
            scores.append(stats["speedup"])
            bounds.append(stats["speedup_ci_low"])
        score = math.exp(sum(math.log(s) for s in scores)/len(scores)) if scores else None
        eligible = not reasons and len(scores) == len(expected)
        evaluations[variant] = {"eligible": eligible, "reasons": sorted(set(reasons)),
                                "measurement_count": len(rows), "geometric_mean_speedup": score,
                                "worst_ci_low": min(bounds) if bounds else None}
        if eligible:
            accepted.append((score,-ROW_VARIANTS.index(variant),variant))
    selected = max(accepted)[2] if accepted else "original"
    return {"selected_variant": selected,
            "decision": "confirmed_gain" if accepted else "keep_original",
            "reason": "Ускорение подтверждено на всей проверенной матрице GCC/Clang."
                      if accepted else "Ни один кандидат не подтвердил устойчивое ускорение на всей проверенной матрице GCC/Clang; исходный код сохранён.",
            "candidates": evaluations,
            "scope": {"compilers": list(COMPILERS), "geometries": [list(g) for g in ROW_BENCH_GEOMETRIES],
                      "criterion": "all CI low > 1; robust CV <= 0.10; both medians >= 1us; >=9 odd paired samples",
                      "ranking": "geometric mean speedup, equally weighted measured configurations",
                      "preparation_in_timing": True,
                      "generalizes_to_unmeasured_inputs": False}}
