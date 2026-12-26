"""Shared semantic constraints and bounded restart context, without rewrite rules."""
from __future__ import annotations

CONTRACT_SEARCH_POLICY = "contract_family_routes_v1"


def arithmetic_policy(numerical_contract=None):
    """One validated arithmetic policy for every new-policy prompt layer.

    Tolerance changes arithmetic permission, never memory or observation rules.
    A model's claimed error bound cannot substitute for the strict oracle.
    """
    from .numerical_contract import validate

    numerical = validate(numerical_contract) if numerical_contract is not None else None
    tolerance = numerical is not None and numerical["mode"] == "tolerance"
    if tolerance:
        instruction = (
            "Reassociation and FMA may be explored only within the frozen "
            f"atol={numerical['atol']} and rtol={numerical['rtol']} contract: "
            "abs(candidate-strict_reference) <= atol + rtol*abs(strict_reference). "
            "Check against the strict SOURCE oracle. Preserve NaN iff reference "
            "NaN, the same infinity sign, and exact signed zero whenever the "
            "reference is zero. Arithmetic permission does not authorize "
            "changing indices, pointer state, bounds, memory dependences or "
            "termination. Use a legal fallback when a proposed numerical "
            "transformation cannot satisfy these rules. Finite checks are "
            "not a universal numerical error proof."
        )
    else:
        instruction = (
            "No reassociation or FMA. Preserve the exact typed FP operation "
            "tree and scalar accumulation order; a horizontal reduction "
            "cannot replace an ordered FP recurrence. Independent terms may "
            "be packed while the original recurrence stays scalar. Check "
            "against the strict SOURCE oracle, preserving NaN, infinity "
            "sign and signed zero. Preserve indices, pointer state, bounds, "
            "memory dependences and termination exactly."
        )
    return {
        "version": "arithmetic_contract_prompt_v1",
        "mode": "tolerance" if tolerance else "strict",
        "allows_reassociation": tolerance,
        "allows_fma": tolerance,
        "contract_sha256": numerical["sha256"] if numerical else None,
        "instruction": instruction,
    }


def attach_arithmetic_policy(payload, session):
    """Opt-in only: historical protocol messages retain their saved behavior."""
    if session.get("search_policy") != CONTRACT_SEARCH_POLICY:
        return
    policy = arithmetic_policy(session.get("numerical_contract"))
    payload["ARITHMETIC_POLICY"] = policy
    payload["CONTRACT"] = {
        **(payload.get("CONTRACT") or {}), "order_policy": policy["instruction"]
    }


def semantic_contract(contract):
    contract = contract or {}
    result = {**{k: contract.get(k) for k in ("signature", "size_domain", "floating_point_policy")},
            "optimization_objective": "Preserve SOURCE semantics first, then improve performance relative to SOURCE compiled with the same GCC/Clang -O3 -mavx2 settings. Returning SOURCE unchanged is not a new transformation. A scalar/vector cost estimate is not measured additional gain over this compiler baseline.",
            "alias_policy": "Preserve SOURCE semantics for overlapping pointer ranges. const does not imply disjoint storage. Only explicit SOURCE qualifiers constrain aliasing; do not add restrict or assume independence.",
            "memory_policy": "Preserve valid SOURCE accesses, bounds, tails and writes to inactive storage. SIMD alignment is unknown; no extra padding may be required.",
            "order_policy": "Preserve loop-carried dependencies and floating-point evaluation order. No reassociation, FMA or fast-math. Missing dependence evidence is not proof of independence."}
    if contract.get('kind') == 'tsvc_context':
        result.update(context_policy=contract['context_policy'],alias_policy=contract['alias_policy'],argument_policy=contract['argument_policy'])
    if contract.get('numerical_contract'):
        from .numerical_contract import validate
        numeric=validate(contract['numerical_contract'])
        result.update(floating_point_policy=numeric['formula'],
            order_policy='Preserve memory/loop-carried dependencies. Arithmetic reassociation and FMA are allowed only within the frozen tolerance and exact NaN/Inf/signed-zero rules; check against the strict SOURCE oracle.')
    return result


def restart_pending(session):
    policy = session.get("generation_policy") or {}
    attempts = session.get("attempts", [])
    used = sum(bool(a.get("restart_from_source")) for a in attempts)
    return bool(attempts and attempts[-1]["status"] == "duplicate"
                and used < policy.get("max_restarts", 0)
                and len(attempts) < session["max_attempts"])


def apply_restart(payload, session, feedback_formatter):
    if not restart_pending(session):
        return
    # Keep diagnostics and immutable history, omit repeated candidate bodies.
    # Sampling and the total request budget are unchanged.
    if payload.get("PREVIOUS_CANDIDATE"):
        payload["PREVIOUS_CANDIDATE"]["candidate"] = None
        payload["PREVIOUS_CANDIDATE"]["candidate_omitted_reason"] = "bounded restart from SOURCE after duplicate"
    failures = []
    for attempt in session["attempts"]:
        revisions = attempt.get("revisions", [])
        if revisions and attempt.get("checked_revision") == revisions[-1]["number"]:
            feedback = attempt.get("confirmation") or attempt.get("feedback")
            if feedback and feedback.get("validation_passed") is False:
                failures.append({"attempt": attempt["number"], "sha256": revisions[-1]["sha256"],
                                 "feedback": feedback_formatter(feedback)})
    payload["RESTART"] = {"policy": session["generation_policy"].get("version", "bounded_restart_v1"), "used": sum(bool(a.get("restart_from_source")) for a in session["attempts"]),
        "maximum": session["generation_policy"]["max_restarts"],
        "instruction": "Generate a different implementation from the complete SOURCE. Address recorded failures; do not copy the repeated candidate. All semantic constraints still apply.",
        "failures": failures[-3:], "omitted_failure_count": max(0, len(failures) - 3),
        "full_history_saved": True, "counts_within_max_attempts": True}
