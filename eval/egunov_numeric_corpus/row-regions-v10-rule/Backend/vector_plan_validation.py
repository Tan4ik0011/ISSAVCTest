"""Static precondition checks for trusted memory-vector plans.

This module does not compile or execute candidates.  It only proves whether a
plan is sufficiently specified to be handed to a deterministic lowerer.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .evidence_pack import EvidencePack
from .vectorization_ir import (
    AlignmentState,
    MemoryVectorPlan,
    VectorAccessKind,
)


class PlanIssueCode(str, Enum):
    INVALID_STRUCTURE = "invalid_structure"
    VOLATILE_ACCESS = "volatile_access"
    LOOP_CARRIED_DEPENDENCE = "loop_carried_dependence"
    UNSUPPORTED_INDIRECT_ACCESS = "unsupported_indirect_access"
    UNKNOWN_STRIDE = "unknown_stride"
    ALIAS_PROOF_REQUIRED = "alias_proof_required"
    ALIGNMENT_CHECK_REQUIRED = "alignment_check_required"
    SCALAR_FALLBACK_REQUIRED = "scalar_fallback_required"
    UNSAFE_MASKED_SPECULATION = "unsafe_masked_speculation"
    REDUCTION_PROOF_REQUIRED = "reduction_proof_required"
    RANGE_PROOF_REQUIRED = "range_proof_required"
    COST_REJECTED = "cost_rejected"


@dataclass(frozen=True, slots=True)
class PlanValidationIssue:
    code: PlanIssueCode
    message: str
    access_ref: str | None = None


@dataclass(frozen=True, slots=True)
class PlanValidationReport:
    accepted: bool
    issues: tuple[PlanValidationIssue, ...] = ()

    @property
    def reason_codes(self) -> tuple[str, ...]:
        return tuple(item.code.value for item in self.issues)


def validate_memory_vector_plan(
    plan: MemoryVectorPlan,
    evidence: EvidencePack,
) -> PlanValidationReport:
    issues: list[PlanValidationIssue] = [
        PlanValidationIssue(PlanIssueCode.INVALID_STRUCTURE, message)
        for message in plan.validation_errors()
    ]
    if not plan.scalar_fallback and (
        plan.alias_guard or plan.remainder == "scalar_epilogue"
    ):
        issues.append(PlanValidationIssue(
            PlanIssueCode.SCALAR_FALLBACK_REQUIRED,
            "guarded or remainder-bearing plans require a scalar fallback",
        ))

    for access in plan.accesses:
        if access.volatile:
            issues.append(PlanValidationIssue(
                PlanIssueCode.VOLATILE_ACCESS,
                "volatile accesses cannot be reordered by a trusted SIMD plan",
                access.ref,
            ))
        if access.kind in {VectorAccessKind.GATHER, VectorAccessKind.SCATTER}:
            issues.append(PlanValidationIssue(
                PlanIssueCode.UNSUPPORTED_INDIRECT_ACCESS,
                "this backend has no trusted gather/scatter lowering",
                access.ref,
            ))
        if access.kind is VectorAccessKind.VARIABLE_STRIDE:
            issues.append(PlanValidationIssue(
                PlanIssueCode.UNKNOWN_STRIDE,
                "variable stride has no proof of a vectorizable runtime value",
                access.ref,
            ))
        if (
            (plan.load_policy == "aligned" or plan.store_policy == "aligned")
            and access.alignment_state is not AlignmentState.ALIGNED
            and not access.runtime_alignment_check
        ):
            issues.append(PlanValidationIssue(
                PlanIssueCode.ALIGNMENT_CHECK_REQUIRED,
                "aligned loads require a static guarantee or runtime check",
                access.ref,
            ))

    blocking = tuple(
        dep for dep in evidence.dependences
        if dep.loop_carried and not dep.reduction_operator
    )
    if blocking:
        alias_only = all("alias" in dep.reason.lower() for dep in blocking)
        if not (alias_only and plan.alias_guard):
            issues.append(PlanValidationIssue(
                PlanIssueCode.LOOP_CARRIED_DEPENDENCE,
                "non-reduction loop-carried dependence is not discharged",
            ))
    if plan.alias_guard and "range_proof" not in plan.required_checks:
        issues.append(PlanValidationIssue(
            PlanIssueCode.ALIAS_PROOF_REQUIRED,
            "alias-guarded plan must require a byte-range proof",
        ))
    if plan.masked and "side_effect_free_branches" not in plan.required_checks:
        issues.append(PlanValidationIssue(
            PlanIssueCode.UNSAFE_MASKED_SPECULATION,
            "masked conversion requires side-effect-free branch proof",
        ))
    if (
        plan.family in {"reduction", "reverse_reduction"}
        and "associative_reduction" not in plan.required_checks
    ):
        issues.append(PlanValidationIssue(
            PlanIssueCode.REDUCTION_PROOF_REQUIRED,
            "reduction requires an explicit reassociation policy",
        ))
    if plan.family == "reverse_reduction":
        reverse = tuple(
            access for access in plan.accesses
            if access.kind is VectorAccessKind.REVERSE
        )
        if not reverse or any(
            access.index_ir is None
            or access.index_ir.coefficient != -1
            or not access.index_ir.range_proven
            for access in reverse
        ):
            issues.append(PlanValidationIssue(
                PlanIssueCode.RANGE_PROOF_REQUIRED,
                "reverse reduction requires a proven coefficient -1 range",
            ))
    if plan.family == "row_major":
        row_accesses = tuple(
            access for access in plan.accesses
            if access.kind is VectorAccessKind.ROW_MAJOR
        )
        if not row_accesses or any(
            access.index_ir is None
            or not access.index_ir.range_proven
            or not access.leading_dimension
            or not access.region_extent
            for access in row_accesses
        ):
            issues.append(PlanValidationIssue(
                PlanIssueCode.RANGE_PROOF_REQUIRED,
                "row-major plan requires a proven index range and matrix extent",
            ))
    if "cost_rejected" in plan.rejection_reasons:
        issues.append(PlanValidationIssue(
            PlanIssueCode.COST_REJECTED,
            "static gather cost model rejected this plan",
        ))
    return PlanValidationReport(accepted=not issues, issues=tuple(issues))
