"""Bind bounded scalar fission/FP proofs to expression-level SIMD evidence.

The independent ``structural_audit`` trace remains the numerical authority.
This layer recognizes the same fission, binds stable ExpressionIDs and optionally
joins SHA-matched Clang provenance.  Correctness, emitted SIMD and speedup stay
separate; unsupported or ambiguous cases fail closed to ``unknown``.
"""

from __future__ import annotations

import hashlib
import re
import tempfile
from dataclasses import asdict
from pathlib import Path

from ..structural_audit import audit
from .ast_compare import ASTComparator
from .effect_ir import build_effect_ir
from .expression_provenance import attribution_from_dict, simd_transitions
from .loop_split import LoopSplit
from .source_fission import analyze_source_fission

POLICY = "fission_expression_certificate_v3"
CERTIFICATE_SCHEMA = "isac.fission-certificate.v3"


def _digest(source: str) -> str:
    return hashlib.sha256(source.encode()).hexdigest()


def _fp_certificate(original: str, candidate: str, contract: dict | None) -> dict:
    try:
        from ..analyzer import setup_clang

        setup_clang()
        return audit(original, candidate, contract)
    except Exception as exc:
        return {
            "decision": "needs_review",
            "formal_proof": False,
            "reason": f"FP certificate unavailable: {exc}",
        }


def _extract_functions(
    original: str,
    candidate: str,
    function: str | None = None,
    build_context: dict | None = None,
):
    from ..analyzer import setup_clang
    from ..ast.extractor import LoopIRExtractor

    setup_clang()
    with tempfile.TemporaryDirectory(prefix="isac-fission-") as directory:
        original_path = Path(directory) / "original.cpp"
        candidate_path = Path(directory) / "candidate.cpp"
        original_path.write_text(original, encoding="utf-8")
        candidate_path.write_text(candidate, encoding="utf-8")
        context = build_context or {}
        headers = context.get("headers", {})
        defines = context.get("defines", {})
        if not isinstance(headers, dict) or not isinstance(defines, dict):
            raise ValueError("Invalid build context")
        extra_args = []
        for name, value in defines.items():
            if not re.fullmatch(r"[A-Za-z_]\w*", str(name)):
                raise ValueError(f"Invalid command-line macro: {name}")
            extra_args.append(f"-D{name}={value}")
        for name, content in headers.items():
            header = Path(name)
            if (
                header.name != name
                or name in {"", ".", ".."}
                or not isinstance(content, str)
            ):
                raise ValueError(f"Unsupported replay header: {name}")
            (Path(directory) / name).write_text(content, encoding="utf-8")
        original_ir = LoopIRExtractor(original_path, extra_args=extra_args).extract()
        candidate_ir = LoopIRExtractor(candidate_path, extra_args=extra_args).extract()
    if original_ir is None or candidate_ir is None:
        return None
    if function is not None:
        original_function = original_ir.functions.get(function)
        candidate_function = candidate_ir.functions.get(function)
        if original_function is None or candidate_function is None:
            return None
        return original_function, candidate_function
    if len(original_ir.functions) != 1 or len(candidate_ir.functions) != 1:
        return None
    original_function = next(iter(original_ir.functions.values()))
    candidate_function = next(iter(candidate_ir.functions.values()))
    if original_function.signature.name != candidate_function.signature.name:
        return None
    return original_function, candidate_function


def _expression_bindings(
    split,
    original_function,
    candidate_function,
    *,
    allow_scalar: bool = False,
) -> tuple[list, list]:
    original_effects, original_unsupported = build_effect_ir(
        original_function, allow_scalar=allow_scalar
    )
    candidate_effects, candidate_unsupported = build_effect_ir(
        candidate_function, allow_scalar=allow_scalar
    )
    original_by_site = {
        (effect.loop_id, effect.destination): effect for effect in original_effects
    }
    candidate_by_site = {
        (effect.loop_id, effect.destination): effect for effect in candidate_effects
    }
    bindings = []
    for destination, candidate_loop_id in split.updates.items():
        before = original_by_site.get((split.original_loop_id, destination))
        after = candidate_by_site.get((candidate_loop_id, destination))
        if before is None or after is None:
            status = "unknown"
            reason = "effect_ir_expression_not_found"
        elif before.expression_id != after.expression_id:
            status = "unknown"
            reason = "semantic_expression_identity_changed"
        else:
            status = "matched"
            reason = "stable_semantic_expression_identity"
        bindings.append(
            {
                "destination": destination,
                "original_loop_id": split.original_loop_id,
                "candidate_loop_id": candidate_loop_id,
                "original_expression_id": before.expression_id if before else None,
                "candidate_expression_id": after.expression_id if after else None,
                "semantic_key": before.semantic_key if before else None,
                "status": status,
                "reason": reason,
            }
        )
    unsupported = [
        {"revision": revision, **asdict(item)}
        for revision, items in (
            ("original", original_unsupported),
            ("candidate", candidate_unsupported),
        )
        for item in items
    ]
    return bindings, unsupported


def _provenance_only_bindings(before: dict, after: dict) -> list[dict]:
    """Match stable effects even when correctness fission recognition fails closed.

    These bindings describe provenance only; they never recognize a transformation
    or upgrade the certificate's correctness verdict.
    """
    try:
        old_items = before.get("effects", [])
        new_items = after.get("effects", [])
        old = {
            item["expression_id"]: item
            for item in old_items
            if isinstance(item, dict) and item.get("expression_id")
        }
        new = {
            item["expression_id"]: item
            for item in new_items
            if isinstance(item, dict) and item.get("expression_id")
        }
    except (AttributeError, TypeError):
        return []
    bindings = []
    for expression_id, source in old.items():
        target = new.get(expression_id)
        if target is None or target.get("semantic_key") != source.get("semantic_key"):
            continue
        bindings.append(
            {
                "destination": source["destination"],
                "original_loop_id": source["loop_id"],
                "candidate_loop_id": target["loop_id"],
                "original_expression_id": expression_id,
                "candidate_expression_id": expression_id,
                "semantic_key": source["semantic_key"],
                "status": "matched",
                "reason": "stable_semantic_expression_identity_provenance_only",
            }
        )
    return bindings


def _integer_reduction_split(source_schedule: dict) -> LoopSplit | None:
    """Bind scalar reductions using the already verified source partition."""
    contract = source_schedule.get("contract", {})
    reductions = contract.get("reductions", [])
    groups = source_schedule.get("groups", [])
    candidate_ids = source_schedule.get("candidate_loop_ids", [])
    owners = {
        statement: pass_index
        for pass_index, group in enumerate(groups)
        for statement in group
    }
    updates = {}
    for statement, reduction in enumerate(reductions):
        destination = reduction.get("scalar")
        pass_index = owners.get(statement)
        if (
            not destination
            or destination in updates
            or pass_index is None
            or pass_index >= len(candidate_ids)
        ):
            return None
        updates[destination] = candidate_ids[pass_index]
    if len(updates) != len(reductions) or not updates:
        return None
    return LoopSplit(
        source_schedule["original_loop_id"],
        updates,
        {
            "status": "preserved",
            "scope": "Independent integer scalar reductions in the bounded source proof",
            "pass_order": list(updates),
            "dependences": [],
        },
    )


def _simd_evidence(
    original: str,
    candidate: str,
    function: str,
    bindings: list[dict],
    before: dict | None,
    after: dict | None,
) -> dict:
    if before is None and after is None:
        return {"status": "not_requested", "transitions": {}}
    if before is None or after is None:
        return {
            "status": "unknown",
            "reason": "paired_provenance_required",
            "transitions": {},
        }
    expected = (original, candidate)
    for source, report, revision in (
        (expected[0], before, "original"),
        (expected[1], after, "candidate"),
    ):
        if (
            report.get("status") != "completed"
            or report.get("function") != function
            or report.get("source_sha256") != _digest(source)
        ):
            return {
                "status": "unknown",
                "reason": f"{revision}_provenance_binding_mismatch",
                "transitions": {},
            }
    try:
        old = [attribution_from_dict(item) for item in before.get("attributions", [])]
        new = [attribution_from_dict(item) for item in after.get("attributions", [])]
        all_transitions = simd_transitions(old, new)
        identifiers = [item["original_expression_id"] for item in bindings]
        transitions = {
            expression_id: all_transitions.get(
                expression_id,
                {
                    "transition": "unknown",
                    "reason": "semantic_expression_not_matched",
                },
            )
            for expression_id in identifiers
            if expression_id
        }
    except (TypeError, ValueError, KeyError) as exc:
        return {
            "status": "unknown",
            "reason": f"invalid_provenance_record: {exc}",
            "transitions": {},
        }
    unknown = any(item["transition"] == "unknown" for item in transitions.values())
    return {
        "status": "unknown" if unknown else "completed",
        "reason": (
            "unresolved_simd_transition" if unknown else "paired_expression_provenance"
        ),
        "before_object_sha256": before.get("object_sha256"),
        "after_object_sha256": after.get("object_sha256"),
        "transitions": transitions,
        "scope": "Emitted SIMD only; no runtime-path or speedup claim",
    }


def _certify_fission(
    original: str,
    candidate: str,
    *,
    contract: dict | None = None,
    before_provenance: dict | None = None,
    after_provenance: dict | None = None,
    function: str | None = None,
    disabled_rules: frozenset[str] | None = None,
    build_context: dict | None = None,
) -> dict:
    """Certify one supported fission and optionally attach paired SIMD evidence."""
    fp_certificate = _fp_certificate(original, candidate, contract)
    result = {
        "policy": POLICY,
        "status": "unknown",
        "reason": "fission_not_recognized",
        "formal_proof": False,
        "source_sha256": _digest(original),
        "candidate_sha256": _digest(candidate),
        "fp_certificate": fp_certificate,
        "expression_bindings": [],
        "simd_evidence": {
            "status": "not_requested",
            "transitions": {},
        },
        "scope": (
            "Bounded source-level fission/FP certificate with optional expression "
            "SIMD evidence; native execution and measured speedup are separate"
        ),
    }
    try:
        functions = _extract_functions(original, candidate, function, build_context)
    except Exception as exc:
        result["reason"] = f"loop_ir_extraction_failed: {exc}"
        return result
    if functions is None:
        result["reason"] = "one_same_named_function_with_loop_ir_required"
        return result
    original_function, candidate_function = functions
    source_schedule = analyze_source_fission(
        original_function,
        candidate_function,
        source_context=original,
        candidate_source_context=candidate,
        contract=contract,
        disabled_rules=disabled_rules,
        build_context=build_context,
    )
    if source_schedule["recognized"]:
        result["source_schedule"] = source_schedule
        result["function"] = original_function.signature.name
        result["reason"] = source_schedule.get(
            "reason", "recognized_fission_requires_general_fp_proof"
        )
        if source_schedule.get("reason") in {
            "effective_loop_bound_not_proven",
            "effective_loop_bound_context_unavailable",
        }:
            return result
        if source_schedule["status"] in {"verified", "rejected"}:
            result["status"] = source_schedule["status"]
            result["reason"] = source_schedule["reason"]
            result["fp_status"] = (
                "not_applicable_no_fp_operations"
                if source_schedule["status"] == "verified"
                else "not_required_for_counterexample"
            )
            result["expression_status"] = "not_applicable_source_schedule"
            if source_schedule["reason"] == (
                "independent_integer_scalar_reduction_fission_preserves_order"
            ):
                split = _integer_reduction_split(source_schedule)
                if split is None:
                    result["expression_status"] = "unknown"
                    result["reason"] = "integer_reduction_expression_binding_unavailable"
                    return result
                bindings, unsupported = _expression_bindings(
                    split, original_function, candidate_function, allow_scalar=True
                )
                result.update(
                    {
                        "fission": {
                            "original_loop_id": split.original_loop_id,
                            "updates": split.updates,
                            "order_analysis": split.order_analysis,
                        },
                        "expression_bindings": bindings,
                        "unsupported_loops": unsupported,
                        "simd_evidence": _simd_evidence(
                            original,
                            candidate,
                            original_function.signature.name,
                            bindings,
                            before_provenance,
                            after_provenance,
                        ),
                    }
                )
                result["expression_status"] = (
                    "unknown"
                    if disabled_rules and "expression_identity" in disabled_rules
                    else "matched"
                    if bindings and all(item["status"] == "matched" for item in bindings)
                    else "unknown"
                )
                return result
            if source_schedule["reason"] == (
                "disjoint_coupled_reduction_fission_preserves_order"
            ):
                result["fp_status"] = "verified_by_bounded_reduction_order_rule"
                result["expression_status"] = "optional_provenance_binding"
            else:
                result["simd_evidence"] = {
                    "status": "not_applicable",
                    "reason": "source_schedule_decision_without_expression_bindings",
                    "transitions": {},
                }
                return result
    comparison = ASTComparator().compare(original_function, candidate_function)
    if len(comparison.loop_splits) != 1:
        if before_provenance is not None and after_provenance is not None:
            bindings = _provenance_only_bindings(before_provenance, after_provenance)
            result.update(
                {
                    "function": original_function.signature.name,
                    "expression_bindings": bindings,
                    "expression_status": (
                        "matched_provenance_only" if bindings else "unknown"
                    ),
                    "simd_evidence": _simd_evidence(
                        original,
                        candidate,
                        original_function.signature.name,
                        bindings,
                        before_provenance,
                        after_provenance,
                    ),
                }
            )
            result["simd_evidence"]["evidence_scope"] = (
                "Stable ExpressionID SIMD evidence only; "
                "fission correctness remains unknown"
            )
        return result
    split = comparison.loop_splits[0]
    bindings, unsupported = _expression_bindings(
        split,
        original_function,
        candidate_function,
    )
    result.update(
        {
            "function": original_function.signature.name,
            "fission": {
                "original_loop_id": split.original_loop_id,
                "updates": split.updates,
                "order_analysis": split.order_analysis,
            },
            "expression_bindings": bindings,
            "unsupported_loops": unsupported,
            "simd_evidence": _simd_evidence(
                original,
                candidate,
                original_function.signature.name,
                bindings,
                before_provenance,
                after_provenance,
            ),
        }
    )
    order_status = split.order_analysis["status"]
    fp_verified = (
        fp_certificate.get("decision") == "accepted"
        and fp_certificate.get("family") == "pointwise_fission"
    )
    result["fp_status"] = "verified" if fp_verified else "unknown"
    result["expression_status"] = (
        "unknown"
        if disabled_rules and "expression_identity" in disabled_rules
        else "matched"
        if bindings and all(item["status"] == "matched" for item in bindings)
        else "unknown"
    )
    if order_status == "violated":
        result.update(status="rejected", reason="dependence_order_changed")
    elif order_status != "preserved":
        result["reason"] = "dependence_order_unknown"
    elif not fp_verified:
        result["reason"] = "independent_fp_trace_not_verified"
    elif result["expression_status"] != "matched":
        result["reason"] = "expression_identity_not_matched"
    else:
        result.update(
            status="verified",
            reason="fp_trace_order_and_expression_ids_verified",
        )
    return result


_PROOF_RULES = {
    "zero_store_fission_preserves_final_state": "bounded.zero-store-fission.v2",
    "alias_sensitive_read_write_order_changed": (
        "bounded.alias-read-write-counterexample.v2"
    ),
    "loop_carried_scalar_update_separated": "bounded.scalar-recurrence-counterexample.v2",
    "independent_integer_scalar_reduction_fission_preserves_order": (
        "bounded.independent-integer-scalar-reduction-fission.v1"
    ),
    "shared_scalar_noncommutative_updates_separated": (
        "bounded.shared-scalar-noncommutative-counterexample.v1"
    ),
    "disjoint_coupled_reduction_fission_preserves_order": (
        "bounded.disjoint-coupled-reduction-fission.v1"
    ),
    "fp_trace_order_and_expression_ids_verified": "bounded.fp-order-expression.v1",
    "dependence_order_changed": "bounded.dependence-order-counterexample.v1",
}


def _finalize_certificate(result: dict) -> dict:
    """Attach a self-describing, integrity-bound evidence envelope on every exit."""
    result["certificate_schema"] = CERTIFICATE_SCHEMA
    result["proof_rule_id"] = _PROOF_RULES.get(
        result.get("reason", ""), "bounded.fail-closed.v1"
    )
    result["supported_grammar"] = {
        "language": "C++17 subset; complete supported fission only",
        "domains": "identical normalized loop headers; no changed iteration domain",
        "statements": (
            "pure nonvolatile arithmetic zero stores, bounded independent integer "
            "scalar reductions, or separately audited pointwise fission with stable "
            "Effect IR ExpressionIDs"
        ),
        "excluded": [
            "volatile zero-store proof",
            "user-defined conversion in zero-store proof",
            "changed loop domains or surrounding tokens",
            "unresolved aliasing and loop-carried scalar recurrence",
            "general C++ interprocedural equivalence",
        ],
    }
    result["assumptions"] = [
        "Source and candidate bytes are bound by SHA-256.",
        "Exact FP and no additional FMA/fast-math contract for FP proofs.",
        "No aliasing restriction is invented; declared restrict is part of the source.",
        "SIMD evidence is emitted-code evidence, not a runtime-path or speedup claim.",
        (
            "A certificate with formal_proof=false is bounded evidence, "
            "not a mechanized proof."
        ),
    ]
    result["evidence_records"] = {
        key: key in result
        for key in (
            "source_schedule",
            "fp_certificate",
            "fission",
            "expression_bindings",
            "simd_evidence",
        )
    }
    result["evidence_sha256"] = _digest(
        __import__("json").dumps(
            result, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
    )
    return result


def certify_fission(
    original: str,
    candidate: str,
    *,
    contract: dict | None = None,
    before_provenance: dict | None = None,
    after_provenance: dict | None = None,
    function: str | None = None,
    disabled_rules: frozenset[str] | None = None,
    build_context: dict | None = None,
) -> dict:
    """Return a versioned certificate; semantic replay is a separate module."""
    result = _certify_fission(
        original,
        candidate,
        contract=contract,
        before_provenance=before_provenance,
        after_provenance=after_provenance,
        function=function,
        disabled_rules=disabled_rules,
        build_context=build_context,
    )
    if disabled_rules:
        result["disabled_rules"] = sorted(disabled_rules)
    return _finalize_certificate(result)
