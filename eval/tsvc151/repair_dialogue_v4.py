"""Short unambiguous model-facing identifiers; backend SHA bindings stay exact."""

from __future__ import annotations

import copy
import json

from eval.tsvc151.repair_dialogue import EDIT_LIMITS as EDIT_LIMITS
from eval.tsvc151.repair_dialogue import apply_revision as apply_revision
from eval.tsvc151.repair_dialogue import build_messages as original_messages
from eval.tsvc151.repair_dialogue import parse_action as original_action


def parse_action(text):
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("One JSON action required")
    if value.get("action") == "analyze":
        value.setdefault("region_id", "SOURCE")
    if value.get("action") == "revise":
        value.setdefault("patch_id", "current")
    return original_action(json.dumps(value))


def compact_result(result):
    keys = {
        "status",
        "error",
        "compiled",
        "compilation_attempted",
        "experiments_executed",
        "counterexample",
        "diagnostics",
        "error_focus",
        "revision",
        "proof",
        "public_passed",
        "closed_passed",
        "substantive_simd",
        "speed",
        "timings",
        "failure",
        "failure_stage",
        "exact_probe_candidate_reused",
        "model_assumptions_unverified",
    }
    out = {k: copy.deepcopy(v) for k, v in result.items() if k in keys}
    # Native metadata retains the SHA; the model sees a historical parent label.
    if isinstance(out.get("revision"), dict) and "parent_patch_id" in out["revision"]:
        out["revision"]["parent_patch_id"] = "previous"
    out["reports"] = [
        {
            k: v
            for k, v in r.items()
            if k in {"compiler", "compiled", "stage", "error", "runtime_error_origin"}
        }
        for r in result.get("reports", [])
    ]
    for r in out["reports"]:
        if isinstance(r.get("error"), str) and len(r["error"]) > 700:
            r["error"] = r["error"][:700] + " [full diagnostic saved]"
    return out


def _proposal(value, aliases, *, label="current"):
    if not value:
        return None
    req = copy.deepcopy(value.get("request", {}))
    req["region_id"] = aliases.get(req.get("region_id"), req.get("region_id"))
    return {"patch_id": label, "request": req}


def render_context(context):
    value = copy.deepcopy(context)
    desc = value.get("source_regions", {})
    aliases = {r["region_id"]: f"R{i}" for i, r in enumerate(desc.get("regions", []))}

    def decl(row):
        return {k: v for k, v in row.items() if k in {"names", "type", "code", "category"}}

    region_keys = {
        "kind",
        "code",
        "range",
        "replacement_rule",
        "preserved_before",
        "preserved_after",
        "already_declared_names",
    }
    regions = []
    for r in desc.get("regions", []):
        regions.append(
            {
                **{k: v for k, v in r.items() if k in region_keys},
                "region_id": aliases[r["region_id"]],
                "visible_declarations": [
                    decl(d) for d in r.get("visible_declarations", [])
                ],
                "declarations_inside_replacement": [
                    decl(d) for d in r.get("declarations_inside_replacement", [])
                ],
            }
        )
    value["source_regions"] = {
        "regions": regions,
        "environment_declarations": [
            decl(d) for d in desc.get("environment_declarations", [])
        ],
        "basis": "Exact source AST spans; aliases bind to backend source hashes",
    }
    seed = value.get("debug_failed_seed")
    if seed:
        value["debug_failed_seed"] = {
            "proposal": _proposal(seed["proposal"], aliases),
            "result": compact_result(seed["result"]),
            "note": (
                "Failed historical code. After repair use current_saved_proposal "
                "in the latest feedback."
            ),
        }
    remaining = value.get("remaining", {})
    if remaining.get("current_patch_id"):
        remaining["current_patch_id"] = "current"
    return value, aliases


def build_messages(system, context, history):
    safe, aliases = render_context(context)
    seed_failure = None
    if history and history[-1].get("proposal"):
        # Raw context remains immutable; later inputs contain only the current code.
        safe.pop("debug_failed_seed", None)
        raw_seed = context.get("debug_failed_seed")
        if raw_seed:
            seed_proposal = raw_seed.get("proposal") or {}
            current = history[-1]["proposal"]
            seed_failure = {
                "origin": copy.deepcopy(
                    raw_seed.get("origin", "initialization: paid debug seed replay")
                ),
                "originating_proposal_still_current": (
                    seed_proposal.get("patch_id") == current.get("patch_id")
                ),
                "result": compact_result(raw_seed["result"]),
                "scope": (
                    "Historical evidence for the initial debug seed; applies to the "
                    "current proposal only while originating_proposal_still_current. "
                    "Use the latest saved proposal for edits."
                ),
            }
    messages = original_messages(system, safe, history)
    if not history:
        return messages
    memory = json.loads(messages[2]["content"])
    if seed_failure is not None:
        memory["initial_debug_seed_failure"] = seed_failure
    for row in memory.get("previous_concrete_errors", []):
        row.pop("patch_id", None)
    if memory.get("preserved_counterexample"):
        old = memory["preserved_counterexample"]
        old.pop("patch_id", None)
        old["proposal"] = _proposal(old.get("proposal"), aliases, label="previous")
    messages[2]["content"] = json.dumps(memory, ensure_ascii=False, separators=(",", ":"))
    latest = history[-1]
    shown = copy.deepcopy(latest.get("model_action", latest["action"]))
    if shown.get("action") in {"revise", "candidate"}:
        shown["patch_id"] = "current"
    if "region_id" in shown:
        shown["region_id"] = aliases.get(shown["region_id"], shown["region_id"])
    messages[-2]["content"] = json.dumps(shown, ensure_ascii=False, separators=(",", ":"))
    packet = json.loads(messages[-1]["content"])
    packet["result"] = compact_result(latest["result"])
    packet["current_saved_proposal"] = _proposal(latest.get("proposal"), aliases)
    resources = packet["remaining"]
    current = (latest.get("proposal") or {}).get("patch_id")
    resources["eligible_patch_ids"] = (
        ["current"]
        if current and current in resources.get("eligible_patch_ids", [])
        else []
    )
    if resources.get("current_patch_id"):
        resources["current_patch_id"] = "current"
    if "analyze" in resources.get("allowed_actions", []):
        packet["repair_instruction"] = (
            "FIRST analyze SOURCE: explain element addresses and index changes in words, "
            "plus reads,writes,index_updates,dependencies. "
            "No identifier needed. Code repair is not yet allowed."
        )
    elif latest["result"].get("status") in {"invalid_action", "invalid_tool_request"}:
        packet["repair_instruction"] = (
            "Correct ACTION FORMAT using allowed_actions. Code unchanged. "
            "Use region R0/R1/... or patch_id current, not backend hashes."
        )
    else:
        packet["repair_instruction"] = (
            "Minimally revise current_saved_proposal; retain existing fixes. "
            "All old fragments match this SAME code simultaneously and must not overlap. "
            "Submit candidate current after an early pass."
        )
    messages[-1]["content"] = json.dumps(packet, ensure_ascii=False, separators=(",", ":"))
    return messages
