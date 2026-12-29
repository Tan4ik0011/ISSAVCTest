"""Pure model-action adapter for source-derived matrix schedule candidates.

The caller owns durable dispatch accounting, receipt validation, native execution
and context/token limits. Rejected answers still spend the already-reserved model
call. This adapter never performs execution, generation or an automatic retry.
"""

from __future__ import annotations

import copy
import json
import re

from Backend.candidate_patch import digest
from Backend.numerical_contract import contract as numerical_contract
from Backend.tsvc_context import contract as source_contract
from Backend.tsvc_context import source_case, split_context
from eval.tsvc151.source_patch_native import materialize
from eval.tsvc151.source_patch_tools import identity, validate_request

BUDGET_KEYS = frozenset(
    {
        "calls_remaining",
        "tokens_remaining",
        "checks_remaining",
        "total_tools_remaining",
    }
)
SYSTEM = """Choose actions for source-derived matrix candidates using measured feedback.
Return exactly one JSON object, without Markdown, code changes or extra fields.
Available actions:
{"action":"check_candidate","proposal_id":"a supplied proposal_id"}
{"action":"finish","choice":"keep or a checked accepted proposal_id","reason":"brief"}
Candidate plans are generated hypotheses, not proofs or measured successes.
Use check_candidate to obtain native correctness, SIMD review and timing feedback.
Do not claim a plan passed before checking it. Only the controller can supply
verification results; an explanation cannot certify correctness or acceleration.
Choose keep if no checked candidate is accepted. Every answer spends a model call,
including invalid JSON, unknown identifiers and exhausted-budget tool requests.
Checks spend both a full-check slot and a tool slot. Do not repeat a previous check.
Preserve the supplied numerical/alias contract; the source is always the reference.
"""


class ActionRejectedError(ValueError):
    """An invalid response; its existing model dispatch must remain charged."""

    model_call_spent = True


def _source_only_metadata(value):
    if isinstance(value, dict):
        if set(value) & {
            "speed",
            "timings",
            "public_passed",
            "closed_passed",
            "compiled",
            "useful_simd",
            "accepted",
            "manual_review_accepted",
        }:
            raise ValueError("Initial proposal metadata must not contain measured results")
        for item in value.values():
            _source_only_metadata(item)
    elif isinstance(value, list):
        for item in value:
            _source_only_metadata(item)


def prepare_context(source: str, description: dict, registry: dict) -> dict:
    """Bind proposals to the pinned source and exact materialized candidate bytes."""
    case = source_case(source)
    if case is None or description.get("source_sha256") != digest(source):
        raise ValueError("Require a pinned source and matching source description")
    candidates = []
    seen = set()
    for item in registry["proposals"]:
        request = validate_request(item["request"], case["minimum_n"])
        proposal_id = item["proposal_id"]
        if proposal_id != identity(request) or proposal_id in seen:
            raise ValueError("Proposal identifier is unknown, duplicated or changed")
        if item["metadata"].get("source_sha256") != digest(source):
            raise ValueError("Proposal metadata belongs to a different source")
        _source_only_metadata(item["metadata"])
        regions = [
            r for r in description["regions"] if r.get("region_id") == request["region_id"]
        ]
        if len(regions) != 1:
            raise ValueError("Require one exact source-bound replacement region")
        region = regions[0]
        fields = {
            "source_sha256": digest(source),
            "start": region["start"],
            "end": region["end"],
            "kind": region["kind"],
        }
        if (
            region["region_id"] != identity(fields)[:24]
            or type(region["start"]) is not int
            or type(region["end"]) is not int
            or not 0 <= region["start"] < region["end"] <= len(source.encode())
            or source.encode()[region["start"] : region["end"]].decode() != region["code"]
        ):
            raise ValueError("Source region identity or bytes differ")
        candidate = materialize(source, description, request)
        candidates.append(
            {
                "proposal_id": proposal_id,
                "candidate_sha256": digest(candidate),
                "claim_unverified": request["claim"],
                "replacement": request["replacement"],
                "metadata_unverified": copy.deepcopy(item["metadata"]),
            }
        )
        seen.add(proposal_id)
    context = {
        "case": case["id"],
        "source_sha256": digest(source),
        "source_function": split_context(source)[1],
        "source_conditions": source_contract(source),
        "numerical_contract": numerical_contract("strict"),
        "proposals": candidates,
        "scope": "Generated plan selection; not free candidate generation",
    }
    return {**context, "context_id": identity(context)}


def _validate_context(context):
    if not isinstance(context, dict) or context.get("context_id") != identity(
        {k: v for k, v in context.items() if k != "context_id"}
    ):
        raise ValueError("Source/proposal context changed after preparation")
    return {p["proposal_id"]: p for p in context["proposals"]}


def _budget(budget):
    if not isinstance(budget, dict) or set(budget) != BUDGET_KEYS:
        raise ValueError("Supply every explicit remaining resource budget")
    if any(type(value) is not int or value < 0 for value in budget.values()):
        raise ValueError("Remaining resources must be nonnegative integers")
    return copy.deepcopy(budget)


def _checks(context, checked):
    proposals = _validate_context(context)
    if not isinstance(checked, list):
        raise ValueError("Checked results must be a list")
    rows = {}
    for row in checked:
        if not isinstance(row, dict):
            raise ValueError("Check result must be an object")
        proposal_id = row.get("proposal_id")
        if (
            not isinstance(proposal_id, str)
            or proposal_id not in proposals
            or proposal_id in rows
        ):
            raise ValueError("Unknown or duplicate checked proposal")
        if (
            row.get("receipt_validated") is not True
            or row.get("requested_in_this_run") is not True
            or row.get("source_sha256") != context["source_sha256"]
            or row.get("candidate_sha256") != proposals[proposal_id]["candidate_sha256"]
        ):
            raise ValueError("Check receipt must bind this exact source and candidate")
        rows[proposal_id] = row
    return rows


def _accepted(row):
    return (
        row.get("public_passed") is True
        and row.get("closed_passed") is True
        and row.get("useful_simd") is True
        and row.get("manual_review_accepted") is True
        and isinstance(row.get("speed"), dict)
        and row["speed"].get("status") == "confirmed"
    )


def build_messages(context: dict, checked: list, budget: dict) -> list[dict]:
    """Show only already checked results; initial prompts contain no measurements."""
    rows = _checks(context, checked)
    remaining = _budget(budget)
    if not remaining["calls_remaining"] or not remaining["tokens_remaining"]:
        raise ValueError("No model dispatch remains; caller must terminate")
    packet = copy.deepcopy(context)
    packet["remaining_resources"] = remaining
    packet["eligible_checks"] = [
        p["proposal_id"]
        for p in context["proposals"]
        if p["proposal_id"] not in rows
        and remaining["checks_remaining"]
        and remaining["total_tools_remaining"]
    ]
    packet["eligible_finish_choices"] = [
        "keep",
        *[proposal_id for proposal_id, row in rows.items() if _accepted(row)],
    ]
    fields = {
        "proposal_id",
        "candidate_sha256",
        "public_passed",
        "closed_passed",
        "useful_simd",
        "manual_review_accepted",
        "speed",
        "timings",
        "status",
        "compiled",
        "counterexample",
        "error",
        "failure_stage",
        "diagnostics",
    }
    packet["checked_results"] = [
        {k: copy.deepcopy(v) for k, v in row.items() if k in fields}
        for row in rows.values()
    ]
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": json.dumps(packet, ensure_ascii=False)},
    ]


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate JSON key")
        value[key] = item
    return value


def _invalid_constant(_):
    raise ValueError("Nonfinite JSON constants are not allowed")


def parse_action(text: str, context: dict, checked: list, budget: dict) -> dict:
    """Validate one already-paid model answer; rejection never authorizes retry."""
    try:
        proposals = _validate_context(context)
        rows = _checks(context, checked)
        remaining = _budget(budget)
        if not isinstance(text, str) or not 1 <= len(text) <= 16384:
            raise ValueError("Require one complete bounded JSON response")
        action = json.loads(
            text, object_pairs_hook=_unique_object, parse_constant=_invalid_constant
        )
        if not isinstance(action, dict):
            raise ValueError("Require one action object")
        if action.get("action") == "check_candidate":
            if set(action) != {"action", "proposal_id"}:
                raise ValueError("check_candidate requires exactly action/proposal_id")
            proposal_id = action["proposal_id"]
            if (
                not isinstance(proposal_id, str)
                or not re.fullmatch(r"[0-9a-f]{64}", proposal_id)
                or proposal_id not in proposals
            ):
                raise ValueError("Use a supplied proposal identifier")
            if proposal_id in rows:
                raise ValueError("Already checked; never silently repeat an experiment")
            if not remaining["checks_remaining"] or not remaining["total_tools_remaining"]:
                raise ValueError("No check/tool resource remains")
        elif action.get("action") == "finish":
            if set(action) != {"action", "choice", "reason"}:
                raise ValueError("finish requires exactly action/choice/reason")
            choice, reason = action["choice"], action["reason"]
            if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 800:
                raise ValueError("Finish reason must contain 1..800 characters")
            if not isinstance(choice, str) or (
                choice != "keep" and (choice not in rows or not _accepted(rows[choice]))
            ):
                raise ValueError(
                    "Finish only with keep or an exactly checked accepted candidate"
                )
        else:
            raise ValueError("Unknown action")
        return action
    except (ValueError, KeyError, TypeError) as exc:
        raise ActionRejectedError(str(exc)) from exc


def parse_response(reply: dict, context: dict, checked: list, budget: dict) -> dict:
    """Prefer this transport wrapper: even balanced JSON at a length stop is rejected."""
    try:
        choices = reply["choices"]
        if (
            not isinstance(choices, list)
            or len(choices) != 1
            or choices[0].get("finish_reason") != "stop"
        ):
            raise ValueError("Require exactly one complete, untruncated response")
        message = choices[0]["message"]
        if message.get("role") != "assistant" or message.get("refusal"):
            raise ValueError("Require an assistant action response")
        return parse_action(message["content"], context, checked, budget)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ActionRejectedError(str(exc)) from exc
