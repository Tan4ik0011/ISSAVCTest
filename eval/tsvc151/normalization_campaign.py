"""Bounded model normalization followed by a source-only generator, always O vs N/F."""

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
from Backend.tsvc_context import ROOT
from Backend.tsvc_context import contract as source_contract
from eval.tsvc151 import matrix33_repair_campaign as base
from eval.tsvc151.candidate_novelty import CandidateRegistry
from eval.tsvc151.model_call_ledger import CallLedger
from eval.tsvc151.normalization_bridge import analyze, rebase
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.repair_patch_tools import RepairPatchTools
from eval.tsvc151.source_patch_native import materialize
from eval.tsvc151.source_patch_tools import file_sha, identity, read, validate_request

VERSION = "normalization-generator-v2-selectable"
SYSTEM = """Normalize the supplied C++17 task for the existing source-only generator.
First return a hypothesis of reads/writes, index changes and dependencies to preserve.
These are unverified assumptions. Then normalize a supplied task region, or finish.
Do not optimize using SIMD intrinsics; acceleration is the generator's job.
Only change representation while retaining the exact values, dependent FP operation
order, memory bounds, aliases, return and observations. No fast-math, FMA, reassociation,
new restrict/alignment assumptions, IO, allocation, assembly or new helper functions.
Respect the supplied replacement boundaries and already declared variables.
After failure minimally repair your previous normalization using the exact result.
The pinned original remains the numerical reference, even for synthetic task variants.
Passing a recognizer is not correctness, useful SIMD or speed. No-op padding is not
useful normalization. The generator is unchanged and may remain unsupported.
Return one complete JSON action; all responses, errors and repeats spend model calls.
"""


def hashes():
    from eval.tsvc151.flat_generator_analysis import helper_hashes

    return {
        **base.hashes(),
        **helper_hashes(),
        **{
            name: file_sha(Path(__file__).with_name(name))
            for name in ("normalization_campaign.py", "normalization_bridge.py")
        },
    }


def prepare(
    output, budget, *, cases, calls_per_case=4, task_sources=None, generator_version="v2"
):
    if generator_version not in {"v2", "v3"}:
        raise ValueError("Choose a declared generator version: v2 or v3")
    output = Path(output).resolve()
    if output.exists() or not output.is_relative_to(ROOT.resolve()):
        raise ValueError("Use a fresh workspace output; budgets are never reset")
    if type(calls_per_case) is not int or not 1 <= calls_per_case <= 100:
        raise ValueError("calls_per_case must be within 1..100")
    by_id = {case["id"]: case for case in base.cohort()}
    if not cases or len(set(cases)) != len(cases) or any(c not in by_id for c in cases):
        raise ValueError("Choose distinct catalog matrix cases")
    task_sources = task_sources or {}
    if set(task_sources) - set(cases):
        raise ValueError("Task source outside selected cases")
    frozen = hashes()
    prepared, tasks = [], []
    for case_id in cases:
        case = by_id[case_id]
        original = (ROOT / case["source"]).read_text(encoding="utf-8")
        if digest(original) != case["source_sha256"]:
            raise ValueError("Pinned original changed")
        task = task_sources.get(case_id, original)
        if not isinstance(task, str) or not task:
            raise ValueError("Task source must be complete C++ source text")
        history = budget["cases"][case_id]
        left = history.get("remaining_requests")
        if type(left) is not int or left < 0:
            raise ValueError("Invalid historical allowance")
        calls = 0 if history.get("quarantined") else min(calls_per_case, left, 100)
        protocol = {
            "version": VERSION,
            "generator_version": generator_version,
            "case": case_id,
            "source_sha256": digest(original),
            "task_sha256": digest(task),
            "synthetic_control": task != original,
            "implementation": implementation_hash(),
            "helpers": frozen,
            "numerical_contract": contract("strict"),
            "context_tokens": 24576,
            "model": base.old.MODEL,
            "model_path": base.old.MODEL_PATH,
            "calls": calls,
            "lifetime_call_ceiling": 100,
            "historical_budget": copy.deepcopy(history),
            "tokens": max(1, calls) * 12000,
            "native_operations": 4 + 7 * calls,
            "seconds": 1200,
            "generator_candidates_per_normalization": 1,
            "parameters": {
                "temperature": 0.6,
                "top_p": 0.95,
                "top_k": 20,
                "seed": 20261114,
                "max_tokens": 3072,
                "chat_template_kwargs": {"enable_thinking": False},
            },
        }
        tasks.append(
            {
                "case": case_id,
                "calls": calls,
                "synthetic_control": task != original,
                "protocol_sha256": identity(protocol),
            }
        )
        prepared.append((case_id, original, task, protocol))
    output.mkdir(parents=True)
    write_json(output / "budgets-before.json", budget)
    manifest = {
        "version": VERSION,
        "tasks": tasks,
        "helpers": frozen,
        "total_call_cap": sum(t["calls"] for t in tasks),
        "seconds": 3600,
        "budget_audit_complete": budget.get("audit", {}).get("complete") is True,
        "large_run_launched": False,
    }
    write_json(output / "campaign.json", manifest)
    for case_id, original, task, protocol in prepared:
        folder = output / case_id
        folder.mkdir()
        (folder / "source.cpp").write_bytes(original.encode())
        (folder / "task.cpp").write_bytes(task.encode())
        write_json(folder / "protocol.json", protocol)
        if protocol["calls"]:
            CallLedger(
                folder / "calls.sqlite3",
                binding=identity(protocol),
                limit=protocol["calls"],
            )
            CallLedger(
                folder / "native.sqlite3",
                binding=identity(protocol),
                limit=protocol["native_operations"],
            )
        write_json(
            folder / "state.json",
            {
                "status": "prepared"
                if protocol["calls"]
                else "historical_budget_unavailable"
            },
        )
    return manifest


def schema(state, description):
    def obj(action, fields):
        props = {"action": {"const": action}, **fields}
        return {
            "type": "object",
            "properties": props,
            "required": list(props),
            "additionalProperties": False,
        }

    short = {"type": "string", "minLength": 1, "maxLength": 1600}
    options = (
        [obj("hypothesis", {"hypothesis": short})]
        if not state["hypothesis"]
        else [
            obj(
                "normalize",
                {
                    "region_id": {"enum": [r["region_id"] for r in description["regions"]]},
                    "replacement": {"type": "string", "minLength": 1, "maxLength": 16000},
                    "headers": {
                        "type": "array",
                        "items": {"enum": sorted(HEADERS)},
                        "maxItems": len(HEADERS),
                    },
                    "claim": short,
                },
            ),
            obj("finish", {"reason": short}),
        ]
    )
    return {
        "type": "json_object",
        "schema": options[0] if len(options) == 1 else {"anyOf": options},
    }


def run_case(
    folder,
    *,
    tools_factory=RepairPatchTools,
    model_request=base.request,
    bridge_analyze=None,
    rebase_candidate=rebase,
    describe=describe_source,
    registry_factory=CandidateRegistry,
    budget_provider=None,
    campaign_deadline=None,
):
    folder = Path(folder).resolve()
    protocol, state = read(folder / "protocol.json"), read(folder / "state.json")
    isolated_flat_analysis = (
        bridge_analyze is None and protocol.get("generator_version") == "v3"
    )
    if bridge_analyze is None:
        version = protocol.get("generator_version", "v2")
        if version == "v3":
            from eval.tsvc151.flat_generator_analysis import collect

            bridge_analyze = collect
        elif version == "v2":
            bridge_analyze = analyze
        else:
            raise ValueError("Unknown frozen generator version")
    if state["status"] == "running":
        state.update(
            status="audit_required", error="Interrupted task; reconcile before restart"
        )
        write_json(folder / "state.json", state)
    if state["status"] != "prepared" or not protocol["calls"]:
        return state
    if (
        protocol["helpers"] != hashes()
        or protocol["implementation"] != implementation_hash()
    ):
        raise ValueError("Frozen implementation changed")
    original = (folder / "source.cpp").read_text(encoding="utf-8")
    task = (folder / "task.cpp").read_text(encoding="utf-8")
    if (
        digest(original) != protocol["source_sha256"]
        or digest(task) != protocol["task_sha256"]
    ):
        raise ValueError("Frozen source bytes changed")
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
    if calls.rows() or native.rows():
        raise RuntimeError("Prepared state already spent resources; audit before restart")
    state = {
        "status": "running",
        "hypothesis": None,
        "events": [],
        "stages": [],
        "current_request": None,
        "feedback": None,
        "last_checked_feedback": None,
        "normalization_early_checks": 0,
        "normalization_full_checks": 0,
        "final_early_checks": 0,
        "final_full_checks": 0,
        "seed_early_checks": 0,
        "seed_full_checks": 0,
        "recognized_normalizations": 0,
        "reference_identity_normalizations": 0,
    }
    write_json(folder / "state.json", state)
    start = time.monotonic()
    deadline = min(time.time() + protocol["seconds"], campaign_deadline or float("inf"))

    def generator_analysis(candidate):
        if not isolated_flat_analysis:
            return bridge_analyze(original, candidate)
        candidate_sha = digest(candidate)
        return base._operation(
            native,
            "flat-analysis-" + candidate_sha,
            {"source_sha256": digest(original), "normalized_sha256": candidate_sha},
            partial(
                bridge_analyze,
                folder / "flat-analysis" / candidate_sha,
                original,
                candidate,
                timeout=min(180, deadline - time.time()),
            ),
        )

    def check(candidate, patch, label, stage):
        if materialize(original, original_description, patch) != candidate:
            raise RuntimeError("Original-bound reconstruction differs")
        remaining = deadline - time.time()
        if remaining <= 0:
            state["status"] = "time_budget_exhausted"
            return {"passed": False, "not_executed": "deadline"}
        if hasattr(tools, "timeout"):
            tools.timeout = min(tools.timeout, remaining)
        state[stage + "_early_checks"] += 1
        early = base._operation(
            native, label + ":early", patch, partial(tools.hypothesis, patch)
        )
        state["last_checked_feedback"] = early
        if early.get("candidate_sha256") != digest(candidate):
            raise RuntimeError("Early result candidate binding differs")
        outcome = {"passed": False, "early": early, "full": None}
        if early.get("status") != "no_counterexample" or early.get("executed") is not True:
            return outcome
        remaining = deadline - time.time()
        if remaining <= 0:
            state["status"] = "time_budget_exhausted"
            return outcome
        state[stage + "_full_checks"] += 1
        full = base._operation(
            native,
            label + ":full",
            {"patch_id": early["patch_id"]},
            partial(
                tools.promote,
                early["patch_id"],
                folder / label / "full",
                protocol,
                timeout=min(1200, remaining),
            ),
        )
        state["last_checked_feedback"] = full
        if full.get("binding", {}).get("candidate_sha256") != digest(candidate):
            raise RuntimeError("Full result candidate binding differs")
        outcome.update(
            passed=bool(full.get("public_passed") and full.get("closed_passed")), full=full
        )
        return outcome

    try:
        tools = tools_factory(folder / "repair-tools", original, protocol["case"])
        original_description = base._operation(
            native, "original-description", {}, tools.describe
        )
        task_description = describe(task)
        if task_description["source_sha256"] != digest(task):
            raise RuntimeError("Task description source binding differs")
        if task != original:
            seed_request = rebase_candidate(original, task)
            seed = check(task, seed_request, "seed", "seed")
            write_json(folder / "seed-result.json", seed)
            if not seed["passed"]:
                state.update(status="seed_failed_validation", feedback=seed)
                return state
        if time.time() >= deadline:
            state["status"] = "time_budget_exhausted"
            return state
        initial = generator_analysis(task)
        if initial["source_sha256"] != digest(original) or initial[
            "normalized_sha256"
        ] != digest(task):
            raise RuntimeError("Initial generator analysis binding differs")
        write_json(folder / "initial-analysis.json", initial)
        norms = registry_factory(
            folder / "normalizations.sqlite3",
            case_id=protocol["case"],
            source=original,
            numerical_contract=protocol["numerical_contract"],
        )
        finals = registry_factory(
            folder / "finals.sqlite3",
            case_id=protocol["case"],
            source=original,
            numerical_contract=protocol["numerical_contract"],
        )
        for turn in range(protocol["calls"]):
            fresh = budget_provider()
            history = fresh["cases"][protocol["case"]]
            expected = protocol["historical_budget"]["remaining_requests"] - len(
                calls.rows()
            )
            if (
                fresh.get("audit", {}).get("complete") is not True
                or history.get("quarantined")
                or history["remaining_requests"] != expected
            ):
                raise RuntimeError("Historical budget changed outside exclusive campaign")
            if (
                protocol["helpers"] != hashes()
                or protocol["implementation"] != implementation_hash()
            ):
                raise RuntimeError("Frozen implementation changed during campaign")
            if time.time() >= deadline:
                state["status"] = "time_budget_exhausted"
                break
            packet = {
                "task": task_description,
                "reference_source_sha256": digest(original),
                "contract": source_contract(original),
                "synthetic_control": protocol["synthetic_control"],
                "generator_initially_supported": initial["supported"],
                "generator_version": protocol.get("generator_version", "v2"),
                "generator_rejection": initial.get("unsupported_reason"),
                "model_hypothesis_unverified": state["hypothesis"],
                "current_request": state["current_request"],
                "feedback": state["feedback"],
                "last_checked_feedback": state["last_checked_feedback"],
                "remaining": {
                    "model_calls": protocol["calls"] - len(calls.rows()),
                    "tokens": protocol["tokens"] - base._token_usage(calls),
                },
            }
            messages = [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": json.dumps(packet, ensure_ascii=False)},
            ]
            dispatch = copy.deepcopy(protocol)
            dispatch["parameters"]["response_format"] = schema(state, task_description)
            attempt = folder / f"turn-{turn:03d}"
            attempt.mkdir()
            write_json(attempt / "messages.json", {"messages": messages})
            reply = model_request(
                messages,
                dispatch,
                calls,
                f"turn-{turn}",
                base._token_usage(calls),
                deadline,
            )
            write_json(attempt / "reply.json", reply)
            if time.time() >= deadline:
                state["status"] = "time_budget_exhausted"
                break
            try:
                action = base._parse(reply)
                kind = action.get("action")
                if not state["hypothesis"]:
                    if (
                        set(action) != {"action", "hypothesis"}
                        or kind != "hypothesis"
                        or not isinstance(action["hypothesis"], str)
                        or not 1 <= len(action["hypothesis"]) <= 1600
                    ):
                        raise ValueError("First action requires a bounded hypothesis")
                    state["hypothesis"] = action["hypothesis"]
                    continue
                if kind == "finish":
                    if (
                        set(action) != {"action", "reason"}
                        or not isinstance(action["reason"], str)
                        or not 1 <= len(action["reason"]) <= 1600
                    ):
                        raise ValueError("Finish requires bounded reason")
                    state.update(
                        status="model_finished",
                        reason=action["reason"],
                        impossibility_proven=False,
                    )
                    break
                if kind != "normalize" or set(action) != {
                    "action",
                    "region_id",
                    "replacement",
                    "headers",
                    "claim",
                }:
                    raise ValueError(
                        "Use normalize with task region, replacement, headers and claim"
                    )
                patch = validate_request(
                    {k: v for k, v in action.items() if k != "action"},
                    tools.case["minimum_n"],
                )
                normalized = materialize(task, task_description, patch)
                original_request = rebase_candidate(original, normalized)
                state["current_request"] = patch
                ticket = norms.reserve(
                    normalized, attempt_id=f"turn-{turn}", origin="normalization"
                )
                if ticket["status"] == "indeterminate":
                    raise RuntimeError("Normalization fingerprint indeterminate")
                if (
                    ticket["status"] == "duplicate"
                    or ticket.get("previous_outcome") is not None
                ):
                    state["feedback"] = {"stage": "duplicate_normalization", **ticket}
                    continue
                if time.time() >= deadline:
                    state["status"] = "time_budget_exhausted"
                    break
                analysis = generator_analysis(normalized)
                if analysis["source_sha256"] != digest(original) or analysis[
                    "normalized_sha256"
                ] != digest(normalized):
                    raise RuntimeError("Normalization analysis binding differs")
                write_json(attempt / "analysis.json", analysis)
                if not analysis["supported"]:
                    outcome = {
                        "stage": "generator_unsupported",
                        "correctness_checked": False,
                        "unsupported_reason": analysis.get("unsupported_reason"),
                    }
                    norms.record_outcome(ticket["record_id"], outcome)
                    state["feedback"] = outcome
                    continue
                state["recognized_normalizations"] += 1
                if normalized == original:
                    state["reference_identity_normalizations"] += 1
                    norm_result = {"passed": True, "reference_identity": True}
                else:
                    norm_result = check(
                        normalized, original_request, f"norm-{turn}", "normalization"
                    )
                norms.record_outcome(ticket["record_id"], norm_result)
                if not norm_result["passed"]:
                    state["feedback"] = {
                        "stage": "normalization_failed",
                        "result": norm_result,
                    }
                    if state["status"] == "time_budget_exhausted":
                        break
                    continue
                selected = analysis["proposals"][
                    0
                ]  # Fixed, declared cap: one deterministic generator proposal.
                final = selected["final_source"]
                if digest(final) != selected["final_sha256"]:
                    raise RuntimeError("Generator final bytes differ")
                if final == normalized:
                    state["feedback"] = {"stage": "generator_made_no_change"}
                    continue
                final_ticket = finals.reserve(
                    final, attempt_id=f"turn-{turn}", origin="generated_final"
                )
                if final_ticket["status"] == "indeterminate":
                    raise RuntimeError("Final fingerprint indeterminate")
                if final_ticket["status"] != "new":
                    state["feedback"] = {"stage": "duplicate_final", **final_ticket}
                    continue
                final_result = check(
                    final, selected["original_request"], f"final-{turn}", "final"
                )
                finals.record_outcome(final_ticket["record_id"], final_result)
                stage = {
                    "turn": turn,
                    "normalization_sha256": digest(normalized),
                    "generator_proposal_id": selected["proposal_id"],
                    "final_sha256": digest(final),
                    "normalization": norm_result,
                    "final": final_result,
                }
                state["stages"].append(stage)
                state["feedback"] = {"stage": "final_checked_against_original", **stage}
                full = final_result.get("full") or {}
                if (
                    final_result["passed"]
                    and full.get("speed", {}).get("status") == "confirmed"
                ):
                    state.update(status="gain_pending_manual_review", full=full)
                    break
                if state["status"] == "time_budget_exhausted":
                    break
            except (ValueError, TypeError, KeyError) as exc:
                if any(row["status"] != "success" for row in native.rows()):
                    raise RuntimeError(
                        "Uncertain native operation; no automatic retry"
                    ) from exc
                state["feedback"] = {
                    "stage": "request_rejected",
                    "error": str(exc),
                    "model_call_spent": True,
                }
            finally:
                state["model_calls"] = len(calls.rows())
                write_json(folder / "state.json", state)
        else:
            state["status"] = "model_budget_exhausted"
    except Exception as exc:
        state.update(status="audit_required", error=f"{type(exc).__name__}: {exc}")
    finally:
        usage = [
            (r.get("response") or {}).get("usage", {}).get("total_tokens")
            for r in calls.rows()
        ]
        state.update(
            model_calls=len(calls.rows()),
            native_operations=len(native.rows()),
            known_tokens=sum(u for u in usage if type(u) is int),
            unknown_token_cost_calls=sum(type(u) is not int for u in usage),
            elapsed_seconds=time.monotonic() - start,
        )
        write_json(folder / "state.json", state)
    return state


def run(output):
    output = Path(output).resolve()
    manifest = read(output / "campaign.json")
    if not manifest["budget_audit_complete"]:
        raise ValueError("Historical audit incomplete")
    deadline, results = time.time() + manifest["seconds"], []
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
    parser.add_argument("--cases", nargs="+")
    parser.add_argument("--calls", type=int, default=4)
    parser.add_argument("--generator-version", choices=("v2", "v3"), default="v2")
    parser.add_argument(
        "--task-sources", type=Path, help="JSON mapping case to synthetic source text"
    )
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        if args.budget_snapshot is None or not args.cases:
            parser.error("--prepare requires --budget-snapshot and --cases")
        prepare(
            args.output,
            read(args.budget_snapshot),
            cases=args.cases,
            calls_per_case=args.calls,
            generator_version=args.generator_version,
            task_sources=read(args.task_sources) if args.task_sources else None,
        )
    if args.run:
        run(args.output)
