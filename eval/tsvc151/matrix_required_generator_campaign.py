"""Explicitly prepared, bounded TSVC matrix tool campaign; preparation never dispatches."""

from __future__ import annotations

import argparse
import copy
import json
import time
from functools import partial
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.candidate_patch import HEADERS, digest
from Backend.evidence_study import implementation_hash
from Backend.numerical_contract import contract
from Backend.tsvc_context import ROOT, catalog
from eval.tsvc151 import experiment_agent as old
from eval.tsvc151.model_call_ledger import CallLedger
from eval.tsvc151.repair_patch_tools import RepairPatchTools, helper_hashes
from eval.tsvc151.source_patch_native import materialize
from eval.tsvc151.source_patch_tools import file_sha, identity, read, validate_request
from eval.tsvc151.trace_reference_repair import request

VERSION = "matrix-required-generator-v1"
SYSTEM = """Optimize the pinned C++17 source under the supplied strict numerical contract.
Your FIRST response must be hypothesis: state reads/writes, index changes and
dependencies that must be retained. These are your assumptions, not established facts.
Then choose list_transformations, check_generated with an exact supplied proposal_id,
generate with source-bound region_id/replacement/claim/headers, or finish with
category no_next_action or exhausted plus a reason. The available generator
proposals are listed automatically; select a supplied proposal_id to test one.
SIMD intrinsics are allowed when supported by the supplied compiler flags.
Request approved headers explicitly in headers (e.g. immintrin.h), never in code.
No assembly does NOT forbid C++ SIMD intrinsics. Independent iterations may be
rescheduled only if exact FP results, dependencies, bounds and observations remain
preserved. Strict mode does not forbid every loop change, but does forbid changing
FP expression association or assuming mathematical associativity. Verification is
required; source analysis or your belief alone does not establish correctness.
When blocked, distinguish lack of your next idea from proof of impossibility.
A premature finish receives one charged reconsideration opportunity, not endless retries.
After your initial hypothesis, you MUST choose one supplied generator proposal_id
and request check_generated before your own generation or finish. You choose the
proposal; the controller does not choose a transformation for you. This protocol
tests organized required tool use, not free choice whether to use the generator.
The source is always the reference. Generator proposals are unverified until checked.
Preserve all memory, observations, aliasing and dependent FP-operation order.
No fast-math, FMA, new restrict/alignment, IO, allocation, threads or assembly.
After an error minimally repair the previous replacement using the concrete feedback.
Do not repeat the source, a checked candidate, or a previously rejected candidate.
Changing whitespace/comments does not create a new candidate. Duplicate answers
still spend model calls but never silently repeat native checking. Five consecutive
duplicate/unchanged candidates stop this search. An explanation is not verification.
Return one complete JSON action only; never invent tool outputs or proposal IDs.
"""
CODE = (
    "matrix_required_generator_campaign.py",
    "candidate_novelty.py",
    "source_compiler_diagnostics.py",
    "matrix_schedule_search_v2.py",
    "matrix_schedule_search.py",
    "matrix_schedule_control.py",
    "matrix_schedule_expanded.py",
    "matrix_schedule_domains.py",
    "matrix_schedule_repeated.py",
    "matrix_schedule_induction.py",
    "matrix_schedule_fill.py",
    "model_call_ledger.py",
    "trace_reference_repair.py",
    "catalog_history.py",
)


def cohort():
    selected = [case for case in catalog()["cases"] if "matrix_or_flat2d" in case["groups"]]
    if len(selected) != 33 or len({case["id"] for case in selected}) != 33:
        raise ValueError("Pinned matrix cohort must contain exactly 33 unique cases")
    return selected


def hashes():
    return {**helper_hashes(), **{n: file_sha(Path(__file__).with_name(n)) for n in CODE}}


def prepare(
    output, budget_snapshot, runtime_snapshot=None, *, cases=None, calls_per_case=4
):
    output = Path(output).resolve()
    if output.exists() or not output.is_relative_to(ROOT.resolve()):
        raise ValueError("Use a fresh workspace output; never reset an existing budget")
    if type(calls_per_case) is not int or not 1 <= calls_per_case <= 100:
        raise ValueError("calls_per_case must be within 1..100")
    selected = cohort()
    if cases is not None:
        if not cases or len(set(cases)) != len(cases):
            raise ValueError("Require distinct selected cases")
        by_id = {c["id"]: c for c in selected}
        if any(c not in by_id for c in cases):
            raise ValueError("Selected case outside matrix cohort")
        selected = [by_id[c] for c in cases]
    helpers = hashes()
    tasks = []
    prepared = []
    for case in selected:
        budget = budget_snapshot["cases"][case["id"]]
        available = budget.get("remaining_requests")
        if type(available) is not int or available < 0:
            raise ValueError("Reconciled remaining request count must be nonnegative")
        quarantined = bool(budget.get("quarantined"))
        calls = 0 if quarantined else min(calls_per_case, 100, available)
        source = (ROOT / case["source"]).read_text(encoding="utf-8")
        if digest(source) != case["source_sha256"]:
            raise ValueError("Pinned source changed: " + case["id"])
        protocol = {
            "version": VERSION,
            "case": case["id"],
            "source_sha256": digest(source),
            "implementation": implementation_hash(),
            "helpers": helpers,
            "numerical_contract": contract("strict"),
            "model": old.MODEL,
            "model_path": old.MODEL_PATH,
            "context_tokens": 24576,
            "calls": calls,
            "lifetime_call_ceiling": 100,
            "historical_budget": copy.deepcopy(budget),
            "tokens": max(1, calls) * 12000,
            "full_checks": calls,
            "early_checks": calls,
            "tool_actions": calls,
            "native_operations": 3 + 2 * calls,
            "automatic_generator_listing": True,
            "mandatory_generator_check": True,
            "finish_reconsideration_limit": 1,
            "allowed_headers": sorted(HEADERS),
            "seconds": 7200,
            "duplicate_streak_limit": 5,
            "parameters": {
                "temperature": 0.6,
                "top_p": 0.95,
                "top_k": 20,
                "seed": 20261114,
                "max_tokens": 3072,
                "chat_template_kwargs": {"enable_thinking": False},
            },
            "runtime_snapshot": runtime_snapshot,
        }
        prepared.append((case["id"], source, protocol))
        tasks.append(
            {
                "case": case["id"],
                "calls": calls,
                "quarantined": quarantined,
                "protocol_sha256": identity(protocol),
            }
        )
    output.mkdir(parents=True)
    write_json(output / "budgets-before.json", budget_snapshot)
    manifest = {
        "version": VERSION,
        "tasks": tasks,
        "helpers": helpers,
        "total_call_cap": sum(t["calls"] for t in tasks),
        "seconds": 86400,
        "budget_audit_complete": budget_snapshot.get("audit", {}).get("complete") is True,
        "large_run_launched": False,
    }
    write_json(output / "campaign.json", manifest)
    for case_id, source, protocol in prepared:
        folder = output / case_id
        folder.mkdir()
        (folder / "source.cpp").write_bytes(source.encode())
        write_json(folder / "protocol.json", protocol)
        if protocol["calls"]:
            for name, limit in (
                ("calls", protocol["calls"]),
                ("native", protocol["native_operations"]),
            ):
                CallLedger(
                    folder / (name + ".sqlite3"), binding=identity(protocol), limit=limit
                )
        write_json(
            folder / "state.json",
            {
                "status": "prepared"
                if protocol["calls"]
                else "historical_budget_unavailable",
                "next_turn": 0,
            },
        )
    return manifest


def _operation(ledger, stage, payload, invoke):
    saved = ledger.success(stage, payload)
    if saved is not None:
        return saved
    ticket = ledger.reserve(stage, payload)
    started = time.monotonic()
    try:
        value = invoke()
    except Exception as exc:
        ledger.finish(
            ticket, status="uncertain", error=str(exc), seconds=time.monotonic() - started
        )
        raise
    ledger.finish(
        ticket, status="success", response=value, seconds=time.monotonic() - started
    )
    return value


def action_schema(state, description, proposals, left):
    def obj(action, fields=None):
        props = {"action": {"const": action}, **(fields or {})}
        return {
            "type": "object",
            "properties": props,
            "required": list(props),
            "additionalProperties": False,
        }

    short = {"type": "string", "minLength": 1, "maxLength": 1600}
    if not state["hypothesis"]:
        options = [obj("hypothesis", {"hypothesis": short})]
    elif not state["required_generator_check_performed"]:
        if not proposals:
            raise ValueError("No proposals for required generator selection")
        options = [obj("check_generated", {"proposal_id": {"enum": list(proposals)}})]
    else:
        options = [
            obj(
                "finish",
                {"reason": short, "category": {"enum": ["no_next_action", "exhausted"]}},
            )
        ]
        if left["tools"]:
            if not state["listed"]:
                options.append(obj("list_transformations"))
            if left["checks"]:
                options.append(
                    obj(
                        "generate",
                        {
                            "region_id": {
                                "enum": [r["region_id"] for r in description["regions"]]
                            },
                            "replacement": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 16000,
                            },
                            "claim": short,
                            "headers": {
                                "type": "array",
                                "items": {"enum": sorted(HEADERS)},
                                "uniqueItems": True,
                                "maxItems": len(HEADERS),
                            },
                        },
                    )
                )
                if proposals:
                    options.append(
                        obj("check_generated", {"proposal_id": {"enum": list(proposals)}})
                    )
    return {
        "type": "json_object",
        "schema": options[0] if len(options) == 1 else {"anyOf": options},
    }


def compact_proposals(result):
    """Present IDs and bounded descriptions, never hidden accepted answers."""
    return {
        "supported": result.get("supported", bool(result["proposals"])),
        "verification_required": True,
        "unsupported_reason": result.get("unsupported_reason"),
        "proposals": [
            {
                "proposal_id": p["proposal_id"],
                "claim_unverified": p["request"].get("claim", "")[:600],
                "region_id": p["request"]["region_id"],
                "family": p.get("metadata", {}).get("family"),
                "headers": p["request"].get("headers", []),
            }
            for p in result["proposals"]
        ],
    }


def repair_feedback(result, patch):
    feedback = copy.deepcopy(result)
    if (
        result.get("status") in {"policy_rejected", "compile_error", "compilation_error"}
        or result.get("compiled") is False
    ):
        feedback["repair_guidance"] = {
            "allowed_headers": sorted(HEADERS),
            "current_headers": patch.get("headers", []),
            "task": (
                "Read the exact diagnostic. For an unresolved intrinsic, check its "
                "declaration and approved header, signature and target flags. "
                "An unknown call can have other causes; missing headers are not "
                "established. Change only necessary parts of current_request, "
                "including headers when needed. SIMD intrinsics are allowed but "
                "must compile and pass checks."
            ),
        }
    return feedback


def _parse(reply):
    def unique(pairs):
        result = {}
        for k, v in pairs:
            if k in result:
                raise ValueError("Duplicate JSON key")
            result[k] = v
        return result

    choices = reply.get("choices")
    if not isinstance(choices, list) or len(choices) != 1:
        raise ValueError("Require one response")
    choice = choices[0]
    if choice.get("finish_reason") != "stop" or choice.get("message", {}).get("refusal"):
        raise ValueError("Incomplete response; model call remains spent")
    value = json.loads(choice["message"]["content"], object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError("Require JSON action object")
    return value


def _token_usage(ledger):
    total = 0
    for row in ledger.rows():
        usage = (row.get("response") or {}).get("usage", {}).get("total_tokens")
        if row["status"] != "success" or type(usage) is not int or usage < 0:
            raise RuntimeError("Uncertain request or token cost; audit before resuming")
        total += usage
    return total


def run_case(
    folder,
    *,
    diagnostic_provider=None,
    tools_factory=RepairPatchTools,
    model_request=request,
    proposal_provider=None,
    registry_factory=None,
    campaign_deadline=None,
    budget_provider=None,
):
    folder = Path(folder).resolve()
    protocol = read(folder / "protocol.json")
    state_file = folder / "state.json"
    previous_state = read(state_file)
    if previous_state["status"] == "running":
        previous_state.update(
            status="audit_required",
            error="Interrupted case: reconcile reserved calls before any restart",
        )
        write_json(state_file, previous_state)
    if previous_state["status"] != "prepared":
        return previous_state  # No implicit restart of interrupted or terminal work.
    if not protocol["calls"]:
        return previous_state
    if (
        protocol["helpers"] != hashes()
        or protocol["implementation"] != implementation_hash()
    ):
        raise ValueError("Frozen implementation changed")
    source = (folder / "source.cpp").read_text(encoding="utf-8")
    if digest(source) != protocol["source_sha256"]:
        raise ValueError("Pinned source changed")
    if diagnostic_provider is None:
        from eval.tsvc151.source_compiler_diagnostics import collect

        diagnostic_provider = collect
    if proposal_provider is None:
        from eval.tsvc151.matrix_schedule_search_v2 import propose

        proposal_provider = propose
    if registry_factory is None:
        from eval.tsvc151.candidate_novelty import CandidateRegistry

        registry_factory = CandidateRegistry
    if budget_provider is None:
        from eval.tsvc151.catalog_history import snapshot

        budget_provider = snapshot
    calls = CallLedger(
        folder / "calls.sqlite3", binding=identity(protocol), limit=protocol["calls"]
    )
    native = CallLedger(
        folder / "native.sqlite3",
        binding=identity(protocol),
        limit=protocol["native_operations"],
    )
    _token_usage(calls)
    if native.rows():
        raise RuntimeError(
            "Prepared case already has external work; audit state before restart"
        )
    state = {
        "status": "running",
        "hypothesis": None,
        "listed": False,
        "tools": 0,
        "checks": 0,
        "early_checks": 0,
        "duplicate_streak": 0,
        "executed_probes": 0,
        "unresolved_failure": False,
        "finish_reconsiderations": 0,
        "events": [],
        "current_request": None,
        "current_feedback": None,
        "last_checked_feedback": None,
        "required_generator_check_performed": False,
        "required_generator_proposal_id": None,
    }
    write_json(state_file, state)
    deadline = min(time.time() + protocol["seconds"], campaign_deadline or float("inf"))
    proposals = {}
    started = time.monotonic()
    try:
        tools = tools_factory(folder / "repair-tools", source, protocol["case"])
        registry = registry_factory(
            folder / "novelty.sqlite3",
            case_id=protocol["case"],
            source=source,
            numerical_contract=protocol["numerical_contract"],
        )
        description = _operation(native, "description", {}, tools.describe)
        diagnostics = _operation(
            native,
            "compiler-diagnostics",
            {},
            lambda: diagnostic_provider(
                folder / "compiler-diagnostics", source, protocol["case"]
            ),
        )
        if diagnostics.get("source_sha256") != digest(source):
            raise ValueError("Compiler diagnostics source binding differs")
        result = _operation(
            native, "generator-list", {}, lambda: proposal_provider(source, description)
        )
        proposals = {p["proposal_id"]: p for p in result["proposals"]}
        state["listed"] = True
        compact = compact_proposals(result)
        write_json(folder / "generated-proposals.json", result)
        write_json(
            folder / "context.json",
            {
                "description": description,
                "diagnostics": diagnostics,
                "numerical_contract": protocol["numerical_contract"],
                "generator_summary": compact,
            },
        )
        if not proposals:
            state.update(
                status="unsupported_no_generator_proposals",
                reason="Required generator experiment unsupported; no fallback/model call",
            )
            return state
        for turn in range(protocol["calls"]):
            fresh = budget_provider()
            current_budget = fresh["cases"][protocol["case"]]
            expected = protocol["historical_budget"]["remaining_requests"] - len(
                calls.rows()
            )
            if (
                fresh.get("audit", {}).get("complete") is not True
                or current_budget.get("quarantined")
                or current_budget["remaining_requests"] != expected
            ):
                raise RuntimeError(
                    "Historical spending changed outside this exclusive campaign"
                )
            if (
                protocol["helpers"] != hashes()
                or protocol["implementation"] != implementation_hash()
            ):
                raise RuntimeError("Frozen implementation changed during campaign")
            if time.time() >= deadline:
                state["status"] = "time_budget_exhausted"
                break
            left = {
                "model_calls": protocol["calls"] - len(calls.rows()),
                "tools": protocol["tool_actions"] - state["tools"],
                "checks": protocol["full_checks"] - state["checks"],
                "tokens": protocol["tokens"] - _token_usage(calls),
            }
            packet = {
                "description": description,
                "compiler_diagnostics": diagnostics,
                "numerical_contract": protocol["numerical_contract"],
                "model_hypothesis_unverified": state["hypothesis"],
                "generated_proposals": compact["proposals"],
                "generator_status": {k: v for k, v in compact.items() if k != "proposals"},
                "allowed_headers": protocol["allowed_headers"],
                "repair_task": (
                    "Minimally edit current_request; preserve the reference and fix "
                    "the observed failure. Do not infer impossibility from one rejection."
                )
                if state["unresolved_failure"]
                else None,
                "current_request": state["current_request"],
                "feedback": state["current_feedback"],
                "last_checked_feedback": state["last_checked_feedback"],
                "required_generator_check_performed": state[
                    "required_generator_check_performed"
                ],
                "remaining": left,
                "recent_events": state["events"][-6:],
            }
            messages = [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": json.dumps(packet, ensure_ascii=False)},
            ]
            dispatch = copy.deepcopy(protocol)
            dispatch["parameters"]["response_format"] = action_schema(
                state, description, proposals, left
            )
            attempt = folder / f"turn-{turn:03d}"
            attempt.mkdir()
            write_json(attempt / "messages.json", {"messages": messages})
            reply = model_request(
                messages, dispatch, calls, f"turn-{turn}", _token_usage(calls), deadline
            )
            write_json(attempt / "reply.json", reply)
            if time.time() >= deadline:
                state["status"] = "time_budget_exhausted"
                state["events"].append({"turn": turn, "action": "response_after_deadline"})
                break
            try:
                action = _parse(reply)
                kind = action.get("action")
                if not state["hypothesis"]:
                    if set(action) != {"action", "hypothesis"} or kind != "hypothesis":
                        raise ValueError("First action must be hypothesis")
                    if (
                        not isinstance(action["hypothesis"], str)
                        or not 1 <= len(action["hypothesis"]) <= 1600
                    ):
                        raise ValueError("State a bounded concrete hypothesis")
                    state["hypothesis"] = action["hypothesis"]
                    state["events"].append({"turn": turn, "action": kind})
                    continue
                if (
                    not state["required_generator_check_performed"]
                    and kind != "check_generated"
                ):
                    raise ValueError(
                        "Before generate or finish, choose and check "
                        "one supplied proposal_id"
                    )
                if kind == "finish":
                    if (
                        set(action) != {"action", "reason", "category"}
                        or not isinstance(action["reason"], str)
                        or not 1 <= len(action["reason"].strip()) <= 1600
                        or action["category"] not in {"no_next_action", "exhausted"}
                    ):
                        raise ValueError("Finish requires category and bounded reason")
                    premature = not state["executed_probes"] or state["unresolved_failure"]
                    if (
                        premature
                        and state["finish_reconsiderations"]
                        < protocol["finish_reconsideration_limit"]
                    ):
                        prior = state["current_feedback"]
                        state["finish_reconsiderations"] += 1
                        state["current_feedback"] = {
                            "stage": "finish_reconsideration",
                            "requested_finish": action,
                            "observed_result": prior,
                            "task": (
                                "No executed experiment or latest failure unresolved. "
                                "Choose a supplied unverified proposal to check or "
                                "minimally repair current_request. Approved headers "
                                "and supported SIMD intrinsics are allowed. If you "
                                "still have no next action, say so; this is not proof "
                                "that optimization is impossible."
                            ),
                            "additional_model_call_is_charged": True,
                        }
                        state["events"].append(
                            {"turn": turn, "action": "finish_reconsideration"}
                        )
                        continue
                    state.update(
                        status="model_no_next_action"
                        if premature or action["category"] == "no_next_action"
                        else "model_exhausted",
                        reason=action["reason"],
                        finish_category=action["category"],
                        impossibility_proven=False,
                    )
                    break
                if state["tools"] >= protocol["tool_actions"]:
                    raise ValueError("Tool action budget exhausted")
                state["tools"] += 1
                if kind == "list_transformations":
                    if set(action) != {"action"}:
                        raise ValueError("Transformation list requires no arguments")
                    state["current_feedback"] = compact
                    continue
                if state["checks"] >= protocol["full_checks"]:
                    raise ValueError("Full-check budget exhausted")
                if kind == "check_generated":
                    if (
                        set(action) != {"action", "proposal_id"}
                        or action["proposal_id"] not in proposals
                    ):
                        raise ValueError("Use an explicitly returned proposal_id")
                    patch = proposals[action["proposal_id"]]["request"]
                elif kind == "generate":
                    if set(action) != {
                        "action",
                        "region_id",
                        "replacement",
                        "claim",
                        "headers",
                    }:
                        raise ValueError(
                            "Generate requires region_id/replacement/claim/headers"
                        )
                    patch = {k: v for k, v in action.items() if k != "action"}
                else:
                    raise ValueError("Unknown action")
                patch = validate_request(patch, tools.case["minimum_n"])
                candidate = materialize(source, description, patch)
                novelty = registry.reserve(
                    candidate, attempt_id=f"turn-{turn}", origin=kind
                )
                write_json(attempt / "novelty.json", novelty)
                if novelty["status"] != "new":
                    if novelty["status"] == "indeterminate":
                        raise RuntimeError(
                            "Candidate fingerprint indeterminate; "
                            "no native check dispatched"
                        )
                    state["duplicate_streak"] += 1
                    state["current_feedback"] = {
                        "stage": "novelty",
                        **novelty,
                        "native_check_performed": False,
                    }
                    state["events"].append(
                        {"turn": turn, "action": kind, "novelty": novelty}
                    )
                    if state["duplicate_streak"] >= protocol["duplicate_streak_limit"]:
                        state["status"] = "stalled_repeated_candidates"
                        break
                    continue
                state["duplicate_streak"] = 0
                state["current_request"] = patch
                early_seconds = deadline - time.time()
                if early_seconds <= 0:
                    registry.record_outcome(
                        novelty["record_id"],
                        {"executed": False, "reason": "deadline_before_early_check"},
                    )
                    state["status"] = "time_budget_exhausted"
                    break
                if hasattr(tools, "timeout"):
                    tools.timeout = min(tools.timeout, early_seconds)
                state["early_checks"] += 1
                early = _operation(
                    native,
                    f"early-{turn}",
                    patch,
                    lambda patch=patch: tools.hypothesis(patch),
                )
                if kind == "check_generated":
                    state["required_generator_check_performed"] = True
                    state["required_generator_proposal_id"] = action["proposal_id"]
                state["executed_probes"] += int(early.get("executed") is True)
                state["unresolved_failure"] = early.get("status") != "no_counterexample"
                state["current_feedback"] = repair_feedback(early, patch)
                state["last_checked_feedback"] = copy.deepcopy(early)
                full = None
                full_seconds = deadline - time.time()
                if full_seconds <= 0:
                    registry.record_outcome(
                        novelty["record_id"], {"early": early, "full": None}
                    )
                    state["status"] = "time_budget_exhausted"
                    break
                if (
                    early.get("status") == "no_counterexample"
                    and early.get("executed") is True
                ):
                    state["checks"] += 1
                    full = _operation(
                        native,
                        f"full-{turn}",
                        {"patch_id": early["patch_id"]},
                        partial(
                            tools.promote,
                            early["patch_id"],
                            attempt / "full",
                            protocol,
                            timeout=min(1200, full_seconds),
                        ),
                    )
                    state["unresolved_failure"] = not (
                        full.get("public_passed") and full.get("closed_passed")
                    )
                    state["current_feedback"] = full
                    state["last_checked_feedback"] = copy.deepcopy(full)
                registry.record_outcome(
                    novelty["record_id"], {"early": early, "full": full}
                )
                state["events"].append(
                    {
                        "turn": turn,
                        "action": kind,
                        "record_id": novelty["record_id"],
                        "patch_id": early.get("patch_id"),
                    }
                )
                if (
                    full
                    and full.get("public_passed")
                    and full.get("closed_passed")
                    and full.get("speed", {}).get("status") == "confirmed"
                ):
                    state.update(status="gain_pending_manual_review", full=full)
                    break
            except (ValueError, KeyError, TypeError) as exc:
                if any(row["status"] != "success" for row in native.rows()):
                    raise RuntimeError(
                        "Uncertain native operation; reconcile before restart"
                    ) from exc
                state["unresolved_failure"] = True
                state["current_feedback"] = {
                    "stage": "request_rejected",
                    "error": str(exc),
                    "model_call_spent": True,
                }
                state["events"].append({"turn": turn, "error": str(exc)})
            finally:
                state["model_calls"] = len(calls.rows())
                state["next_turn"] = turn + 1
                write_json(state_file, state)
        else:
            state["status"] = "model_budget_exhausted"
    except Exception as exc:
        state.update(status="audit_required", error=f"{type(exc).__name__}: {exc}")
    finally:
        state["model_calls"] = len(calls.rows())
        state["native_operations"] = len(native.rows())
        usage = [
            (row.get("response") or {}).get("usage", {}).get("total_tokens")
            for row in calls.rows()
        ]
        state["known_tokens"] = sum(value for value in usage if type(value) is int)
        state["unknown_token_cost_calls"] = sum(type(value) is not int for value in usage)
        state["elapsed_seconds"] = time.monotonic() - started
        write_json(state_file, state)
    return state


def run(output):
    output = Path(output).resolve()
    manifest = read(output / "campaign.json")
    if not manifest["budget_audit_complete"]:
        raise ValueError("Historical accounting audit incomplete; launch forbidden")
    deadline = time.time() + manifest["seconds"]
    results = []
    for task in manifest["tasks"]:
        if time.time() >= deadline:
            break
        result = run_case(output / task["case"], campaign_deadline=deadline)
        results.append({"case": task["case"], **result})
        write_json(output / "summary.json", {"cases": results})
        if result["status"] == "audit_required":
            break
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--budget-snapshot", type=Path)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--cases", nargs="+")
    parser.add_argument("--calls", type=int, default=4)
    args = parser.parse_args()
    if args.prepare:
        if args.budget_snapshot is None:
            parser.error("--prepare requires --budget-snapshot")
        prepare(
            args.output,
            read(args.budget_snapshot),
            cases=args.cases,
            calls_per_case=args.calls,
        )
    if args.run:
        run(args.output)
