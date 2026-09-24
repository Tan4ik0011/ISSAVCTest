"""Select a stable 15-case PolyBench portfolio and attach SIMD plan contracts.

This is intentionally a planning step: it does not generate, compile or run a
candidate.  Eligible cases receive a validated ``MemoryVectorPlan`` snapshot;
negative and baseline-control cases receive an explicit no-plan decision.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import asdict, dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Any

from Backend.analyzer import setup_clang
from Backend.ast.extractor import LoopIRExtractor
from Backend.ast.ir import LoopInfo
from Backend.vectorization_ir import (
    MemoryVectorPlan,
    VectorAccessKind,
    access_pattern_from_memory,
)
from Backend.vector_generators import make_plan
from Backend.vector_portfolio import estimate_vector_plan_cost
from Backend.transformation_region import (
    TransformationRegionIR,
    build_transformation_region,
)


@dataclass(frozen=True, slots=True)
class Selection:
    case_id: str
    cohort: str
    file: str
    function: str
    line: int
    decision: str
    strategy_id: str | None = None
    family: str | None = None
    reason: str = ""
    region_scope: bool = False


# Deliberately diverse rather than lexicographically first.  Lines identify
# loop headers in the unmodified PolyBench/C corpus shipped with the project.
SELECTIONS: tuple[Selection, ...] = (
    Selection("stride_2mm_dot", "stride", "linear-algebra/kernels/2mm/2mm.c", "kernel_2mm", 93, "planned", "trusted.avx2.constant_stride", "constant_stride"),
    Selection("stride_mvt_transposed", "stride", "linear-algebra/kernels/mvt/mvt.c", "kernel_mvt", 92, "planned", "trusted.avx2.constant_stride", "constant_stride"),
    Selection("stride_covariance_dot", "stride", "datamining/covariance/covariance.c", "kernel_covariance", 89, "planned", "trusted.avx2.constant_stride", "constant_stride"),
    Selection("stride_heat3d_plane", "stride", "stencils/heat-3d/heat-3d.c", "kernel_heat_3d", 74, "planned", "trusted.avx2.constant_stride", "constant_stride"),
    Selection("stride_correlation_dot", "stride", "datamining/correlation/correlation.c", "kernel_correlation", 116, "planned", "trusted.avx2.constant_stride", "constant_stride"),

    Selection("alias_jacobi_region", "aliasing", "stencils/jacobi-1d/jacobi-1d.c", "kernel_jacobi_1d", 72, "planned", "trusted.avx2.elementwise.alias_guarded", "elementwise", region_scope=True),
    Selection("alias_mvt_region", "aliasing", "linear-algebra/kernels/mvt/mvt.c", "kernel_mvt", 88, "planned", "trusted.avx2.elementwise.alias_guarded", "elementwise", region_scope=True),
    Selection("alias_deriche_combine", "aliasing", "medley/deriche/deriche.c", "kernel_deriche", 118, "planned", "trusted.avx2.elementwise.alias_guarded", "elementwise", region_scope=True),

    Selection("reduction_gramschmidt_norm", "reduction", "linear-algebra/solvers/gramschmidt/gramschmidt.c", "kernel_gramschmidt", 92, "planned", "trusted.avx2.reduction_sum", "reduction"),
    Selection("reduction_durbin", "reduction", "linear-algebra/solvers/durbin/durbin.c", "kernel_durbin", 80, "planned", "trusted.avx2.reverse_reduction", "reverse_reduction"),

    Selection("branching_correlation_region", "branching", "datamining/correlation/correlation.c", "kernel_correlation", 88, "requires_region_split", reason="branch is outside the inner reduction; whole-region if-conversion is unsafe", region_scope=True),
    Selection("branching_nussinov_split", "branching", "medley/nussinov/nussinov.c", "kernel_nussinov", 102, "policy_rejected", reason="dynamic-programming table updates carry ordering dependencies"),
    Selection("recurrence_ludcmp", "recurrence", "linear-algebra/solvers/ludcmp/ludcmp.c", "kernel_ludcmp", 105, "policy_rejected", reason="loop-carried recurrence must preserve execution order"),

    Selection("control_gemm_vectorized", "already_vectorized", "linear-algebra/blas/gemm/gemm.c", "kernel_gemm", 93, "baseline_only", reason="GCC and Clang already vectorize the loop"),
    Selection("control_jacobi_vectorized", "already_vectorized", "stencils/jacobi-1d/jacobi-1d.c", "kernel_jacobi_1d", 74, "baseline_only", reason="GCC and Clang already vectorize the stencil"),
)


EXPECTED_COHORTS = {
    "stride": 5,
    "aliasing": 3,
    "reduction": 2,
    "branching": 2,
    "recurrence": 1,
    "already_vectorized": 2,
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _json_value(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    return value


def _subtree_accesses(loop: LoopInfo) -> list[Any]:
    result = list(loop.memory_accesses)
    for child in loop.nested:
        result.extend(_subtree_accesses(child))
    return result


def _accesses(
    loop: LoopInfo,
    *,
    function: Any,
    region: TransformationRegionIR | None,
) -> tuple[Any, ...]:
    if region is None:
        memory = list(loop.memory_accesses)
    else:
        # Only leaf-loop accesses are part of vector plans.  Outer-loop copies
        # are normalized against another induction variable and must not be
        # mixed with the target geometry.
        memory = []
        for loop_id in region.target_loop_ids:
            memory.extend(function.loop_map[loop_id].memory_accesses)
    return tuple(
        access_pattern_from_memory(
            item,
            ref=f"polybench:{loop.id}:access:{index}:{item.variable}",
            block_stride=loop.tile_size if loop.is_tiled else None,
            first_block_offset=loop.first_block_offset,
        )
        for index, item in enumerate(memory)
    )


def _plan(
    selection: Selection,
    loop: LoopInfo,
    labels: set[str],
    *,
    function: Any,
    region: TransformationRegionIR | None,
) -> MemoryVectorPlan:
    alias_guard = "aliasing" in labels or selection.cohort == "aliasing"
    required: list[str] = []
    if selection.family == "constant_stride":
        required.extend(("constant_stride_proof", "leading_dimension_proof"))
    if alias_guard:
        required.extend(("alias_fast_path", "alias_fallback_path"))
    if selection.family in {"reduction", "reverse_reduction"}:
        required.extend(("floating_point_tolerance", "horizontal_reduction"))
    if selection.family == "reverse_reduction":
        required.extend(("reverse_range_proof", "lane_permutation"))
    plan = make_plan(
        strategy_id=selection.strategy_id or "",
        level=3,
        family=selection.family or "elementwise",
        backend="avx2",
        accesses=_accesses(loop, function=function, region=region),
        alias_guard=alias_guard,
        reduction_operator=(
            "+" if selection.family in {"reduction", "reverse_reduction"} else None
        ),
        vector_width=None,
        required_checks=tuple(dict.fromkeys(required)),
    )
    estimate = estimate_vector_plan_cost(plan)
    rejection_reasons = plan.rejection_reasons
    if selection.family == "constant_stride" and estimate.expected_benefit <= 0:
        rejection_reasons = tuple(dict.fromkeys((*rejection_reasons, "cost_rejected")))
    plan = replace(
        plan,
        estimated_cost=estimate.score,
        estimated_benefit=estimate.expected_benefit,
        rejection_reasons=rejection_reasons,
    )
    errors = list(plan.validation_errors())
    if not plan.accesses:
        errors.append("plan has no memory accesses")
    if errors:
        raise ValueError(f"{selection.case_id}: invalid MemoryVectorPlan: {errors}")
    return plan


def _plan_readiness(
    selection: Selection,
    plan: MemoryVectorPlan,
    region: TransformationRegionIR | None,
) -> dict[str, Any]:
    """Conservative pre-lowering status without fabricating missing proofs."""
    blockers: list[str] = [*plan.validation_errors(), *plan.rejection_reasons]
    kinds = {access.kind for access in plan.accesses}
    if region is not None:
        blockers.extend(region.rejection_reasons)
    if VectorAccessKind.VARIABLE_STRIDE in kinds:
        blockers.append("access_ir_has_unproven_variable_stride")
    if VectorAccessKind.UNKNOWN in kinds:
        blockers.append("access_ir_has_unknown_access")
    if (
        plan.family == "constant_stride"
        and VectorAccessKind.CONSTANT_STRIDE not in kinds
    ):
        blockers.append("constant_stride_not_yet_proven")
    if plan.family == "reverse_reduction" and any(
        access.kind is VectorAccessKind.REVERSE
        and (access.index_ir is None or not access.index_ir.range_proven)
        for access in plan.accesses
    ):
        blockers.append("reverse_range_not_proven")
    blockers = list(dict.fromkeys(blockers))
    return {
        "structurally_valid": not plan.validation_errors(),
        "lowering_ready": not blockers,
        "blockers": blockers,
    }


def validate_selections() -> None:
    ids = [item.case_id for item in SELECTIONS]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate PolyBench eval case id")
    counts: dict[str, int] = {}
    for item in SELECTIONS:
        counts[item.cohort] = counts.get(item.cohort, 0) + 1
    if counts != EXPECTED_COHORTS:
        raise ValueError(f"invalid selection quotas: {counts}")


def build_manifest(root: Path, profile_path: Path) -> dict[str, Any]:
    validate_selections()
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    profile_rows = {
        (row["file"], row["function"], row["line"]): row
        for row in profile["loops"]
    }
    setup_clang()
    extracted: dict[str, Any] = {}
    cases: list[dict[str, Any]] = []

    for selection in SELECTIONS:
        row = profile_rows.get((selection.file, selection.function, selection.line))
        if row is None:
            raise ValueError(f"profile row not found for {selection.case_id}")
        labels = set(row["static_labels"])
        expected_label = selection.cohort
        if expected_label != "already_vectorized" and expected_label not in labels:
            raise ValueError(f"{selection.case_id}: missing profile label {expected_label}")
        if expected_label == "already_vectorized" and not row["vectorized_by"]:
            raise ValueError(f"{selection.case_id}: compiler-vectorized control lacks evidence")

        source = root / selection.file
        loop_ir = extracted.get(selection.file)
        if loop_ir is None:
            loop_ir = LoopIRExtractor(source).extract()
            if loop_ir is None:
                raise ValueError(f"failed to extract {selection.file}")
            extracted[selection.file] = loop_ir
        function = loop_ir.functions.get(selection.function)
        if function is None:
            raise ValueError(f"missing function {selection.function}")
        loops = [item for item in function.loop_map.values() if item.line == selection.line]
        if len(loops) != 1:
            raise ValueError(f"{selection.case_id}: expected one loop on line {selection.line}")
        loop = loops[0]

        region = (
            build_transformation_region(function, loop.id)
            if selection.region_scope else None
        )
        plan = None
        plan_readiness = None
        if selection.decision == "planned":
            typed_plan = _plan(
                selection, loop, labels, function=function, region=region,
            )
            plan = _json_value(asdict(typed_plan))
            plan_readiness = _plan_readiness(selection, typed_plan, region)
        region_payload = None
        if region is not None:
            region_payload = _json_value(asdict(region))
            region_payload["structurally_valid"] = region.structurally_valid
            region_payload["lowering_mode"] = region.lowering_mode
        cases.append({
            "id": selection.case_id,
            "cohort": selection.cohort,
            "source": {
                "file": selection.file,
                "sha256": _sha256(source),
                "function": selection.function,
                "line": selection.line,
                "loop_id": row["loop_id"],
                "scope": "transformation_region" if selection.region_scope else "loop",
            },
            "evidence": {
                "static_labels": row["static_labels"],
                "primary_status": row["primary_status"],
                "vectorized_by": row["vectorized_by"],
            },
            "decision": selection.decision,
            "reason": selection.reason,
            "memory_vector_plan": plan,
            "plan_readiness": plan_readiness,
            "transformation_region": region_payload,
        })

    return {
        "schema_version": 1,
        "corpus_version": "issavct-polybench-eval-1",
        "description": "15-case planning portfolio selected from the 155 PolyBench kernel loops",
        "source_profile": {
            "file": profile_path.name,
            "sha256": _sha256(profile_path),
            "computational_loops": profile["summary"]["computational_loops"],
        },
        "selection_quotas": EXPECTED_COHORTS,
        "execution": {
            "performed": False,
            "note": "planning artifact only; candidate generation and benchmarking are later stages",
        },
        "cases": cases,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("examples/polybench"))
    parser.add_argument("--profile", type=Path, default=Path("work/polybench-vector-profile.json"))
    parser.add_argument("--output", type=Path, default=Path("eval/polybench/manifest.json"))
    parser.add_argument("--markdown", type=Path, default=Path("eval/polybench/README.md"))
    args = parser.parse_args()
    manifest = build_manifest(args.root.resolve(), args.profile.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "# ISSAVCT PolyBench planning portfolio",
            "",
            "Этот набор фиксирует выбор 15 циклов и план преобразования. "
            "Кандидаты ещё не генерировались и не измерялись.",
            "",
            "| Case | Cohort | Decision | Strategy | Lowering ready |",
            "|---|---|---|---|---|",
        ]
        for case in manifest["cases"]:
            plan = case["memory_vector_plan"] or {}
            readiness = case["plan_readiness"] or {}
            ready = "yes" if readiness.get("lowering_ready") else "no"
            lines.append(
                f"| `{case['id']}` | {case['cohort']} | {case['decision']} | "
                f"`{plan.get('strategy_id', '—')}` | {ready} |"
            )
        lines.extend([
            "",
            "`Lowering ready = no` не означает ошибку выбора. Блокеры сохранены "
            "в `plan_readiness.blockers`; обычно это неполная геометрия многомерного "
            "доступа или необходимость выделить transformation region.",
            "",
        ])
        args.markdown.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({
        "cases": len(manifest["cases"]),
        "planned": sum(case["memory_vector_plan"] is not None for case in manifest["cases"]),
        "lowering_ready": sum(
            bool((case["plan_readiness"] or {}).get("lowering_ready"))
            for case in manifest["cases"]
        ),
        "no_plan": sum(case["memory_vector_plan"] is None for case in manifest["cases"]),
        "quotas": manifest["selection_quotas"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
