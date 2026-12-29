"""Minimal literal repairs and persistent, source-separated failure feedback."""

from __future__ import annotations

import copy
import json
import math

from eval.tsvc151.source_request import bounded_feedback

EDIT_LIMITS = {
    "hunks": 8,
    "review_fraction": 0.4,
    "small_body_chars": 80,
    "new_chars_floor": 4096,
    "replacement_chars": 16000,
}


def parse_action(text):
    if not isinstance(text, str) or len(text) > 100000:
        raise ValueError("Return one bounded JSON action")
    value = json.loads(text)
    if not isinstance(value, dict) or not isinstance(value.get("action"), str):
        raise ValueError("Return one JSON action object")
    if "original" in value:
        raise ValueError("SOURCE is immutable; original is not a model argument")
    required = {
        "analyze": ("region_id", "reads", "writes", "index_updates", "dependencies"),
        "hypothesis": ("claim", "region_id", "replacement"),
        "revise": ("patch_id", "reason", "edits"),
        "candidate": ("patch_id",),
        "lookup": ("name",),
        "finish": ("reason",),
    }
    kind = value["action"]
    if kind not in required:
        raise ValueError("Unknown action")
    optional = {"explanation"}
    if kind in {"hypothesis", "revise"}:
        optional |= {"headers", "inputs"}
    if kind == "revise":
        optional.add("claim")
    if not set(required[kind]) <= value.keys():
        raise ValueError("Missing required fields for " + kind)
    if set(value) - {"action", *required[kind], *optional}:
        raise ValueError("Unknown fields; no full candidate regeneration")
    for key in required[kind]:
        item = value[key]
        if key == "edits":
            if not isinstance(item, list) or len(item) > EDIT_LIMITS["hunks"]:
                raise ValueError("edits must contain at most eight literal changes")
        elif kind == "analyze" and key != "region_id":
            if not (
                (isinstance(item, str) and item.strip())
                or (
                    isinstance(item, list)
                    and item
                    and all(isinstance(s, str) and s.strip() for s in item)
                )
            ):
                raise ValueError("Explain " + key + " briefly, including unknowns")
        elif not isinstance(item, str) or not item.strip():
            raise ValueError("Expected nonempty " + key)
    return value


def apply_revision(previous, action):
    if previous.get("patch_id") != action.get("patch_id"):
        raise ValueError("Revise the displayed current patch_id")
    request = copy.deepcopy(previous["request"])
    original = request["replacement"]
    edits = action.get("edits")
    if not isinstance(edits, list) or len(edits) > EDIT_LIMITS["hunks"]:
        raise ValueError("At most eight literal edit hunks")
    spans = []
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"old", "new"}:
            raise ValueError("Each edit has exactly old and new")
        old, new = edit["old"], edit["new"]
        if not isinstance(old, str) or not old or not isinstance(new, str) or old == new:
            raise ValueError("Use a nonempty old excerpt and a real literal change")
        if original.count(old) != 1:
            raise ValueError(
                "Old excerpt must occur exactly once in the current replacement"
            )
        start = original.index(old)
        spans.append((start, start + len(old), new))
    spans.sort()
    if any(a[1] > b[0] for a, b in zip(spans, spans[1:], strict=False)):
        raise ValueError("Edit excerpts overlap")
    removed = sum(end - start for start, end, _ in spans)
    inserted = sum(len(new) for _, _, new in spans)
    if (
        len(original) > EDIT_LIMITS["small_body_chars"] and removed >= len(original)
    ) or inserted > max(EDIT_LIMITS["new_chars_floor"], 2 * len(original)):
        raise ValueError(
            "Repair exceeds declared minimal-edit limit; use smaller focused changes"
        )
    changed = original
    for start, end, new in reversed(spans):
        changed = changed[:start] + new + changed[end:]
    if not changed.strip() or len(changed) > EDIT_LIMITS["replacement_chars"]:
        raise ValueError("Replacement became empty or too long")
    request["replacement"] = changed
    for key in ("headers", "inputs"):
        if key in action:
            request[key] = copy.deepcopy(action[key])
    if request == previous["request"]:
        raise ValueError("Revision makes no code, header or explicit-input change")
    request["claim"] = action.get("claim") or (
        request["claim"][:800] + " Correction: " + action["reason"][:700]
    )
    return request, {
        "parent_patch_id": previous["patch_id"],
        "reason": action["reason"],
        "edits": copy.deepcopy(edits),
        "old_characters": removed,
        "new_characters": inserted,
        "code_changed": changed != original,
        "region_unchanged": True,
        "large_edit_requires_review": removed
        > max(
            EDIT_LIMITS["small_body_chars"],
            math.ceil(len(original) * EDIT_LIMITS["review_fraction"]),
        ),
    }


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def build_messages(system, context, history):
    messages = [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": context if isinstance(context, str) else _json(context),
        },
    ]
    if not history:
        return messages
    plans = [
        {"turn": r["turn"], "model_assumptions_unverified": r["action"]}
        for r in history
        if r["action"].get("action") == "analyze"
    ]
    failures = []
    last_witness = None
    for row in history:
        result = row["result"]
        diagnostics = result.get("diagnostics") or []
        if isinstance(diagnostics, str):
            diagnostics = [diagnostics]
        errors = [r.get("error") for r in result.get("reports", []) if r.get("error")]
        cause = (
            next(iter(diagnostics), None) or result.get("error") or next(iter(errors), None)
        )
        if cause:
            cause = str(cause)
            failures.append(
                {
                    "turn": row["turn"],
                    "patch_id": result.get("patch_id"),
                    "status": result.get("status"),
                    "concrete_error": cause[:900],
                    "error_truncated": len(cause) > 900,
                }
            )
        if result.get("counterexample"):
            last_witness = {
                "turn": row["turn"],
                "patch_id": result.get("patch_id"),
                "counterexample": copy.deepcopy(result["counterexample"]),
                "proposal": copy.deepcopy(row.get("proposal")),
                "scope": "Evidence for its originating patch, not another patch",
            }
    memory = {"model_analysis": plans, "previous_concrete_errors": failures}
    if last_witness and not history[-1]["result"].get("counterexample"):
        memory["preserved_counterexample"] = last_witness
    messages.append({"role": "user", "content": _json(memory)})
    latest = history[-1]
    proposal = latest.get("proposal") or {}
    lines = proposal.get("request", proposal).get("replacement", "").splitlines()
    messages.append({"role": "assistant", "content": _json(latest["action"])})
    messages.append(
        {
            "role": "user",
            "content": _json(
                {
                    "turn": latest["turn"],
                    "result": bounded_feedback(latest["result"]),
                    "current_saved_proposal": latest.get("proposal"),
                    "current_replacement_numbered": [
                        {"line": i + 1, "code": line} for i, line in enumerate(lines[:60])
                    ],
                    "numbered_view_truncated": len(lines) > 60,
                    "remaining": latest.get("remaining"),
                    "repair_instruction": (
                        "For a concrete error, revise the current saved proposal; "
                        "do not regenerate it"
                    ),
                }
            ),
        }
    )
    return messages
