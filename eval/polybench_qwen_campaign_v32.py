"""Separate compiler-informed, explicit-generator-tool calibration (three cases)."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import time
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.tsvc_context import ROOT
from eval import polybench_qwen_campaign_v2 as previous
from eval import polybench_repair_context as context
from eval import polybench_tools_v3 as tools
from eval.polybench_action_schema import response_format
from eval.tsvc151.model_call_ledger import CallLedger
from eval.tsvc151.source_patch_tools import file_sha, identity, read
from eval.tsvc151.trace_reference_repair import request

CASES = ("2mm", "3mm", "gemm")
SYSTEM = (
    previous.SYSTEM.replace(
        'Return exactly JSON {"replacement":"complete replacement region", '
        '"reason":"brief"}.\n',
        "",
    )
    + """
This protocol uses actions. Return one JSON object with exactly one schema:
{"action":"hypothesis","hypothesis":"specific compiler blocker and proposed idea"}
{"action":"list_transformations"}
{"action":"check_generated","proposal_id":"exact supplied ID"}
{"action":"generate","replacement":"entire marked region","reason":"brief"}
{"action":"finish","reason":"brief"}
Your FIRST action must be hypothesis. It is an unverified assumption, not proof.
Then choose your own code or request the mechanical generator. Its proposals are
unverified and require check_generated. You may finish if no useful action remains.
list_transformations is a REQUEST for the program to compute applicable plans.
Do not invent its results yourself. If unsure which rewrite is applicable, query it.
No previous successful solution or measurement is supplied. Compiler reports may
be conservative; do not assert independent iterations without justification.
Every action consumes a model call; every list/check/generate consumes a tool slot.
"""
)


def diagnostics(case, folder):
    relative = folder.resolve().relative_to(ROOT).as_posix()
    parent = folder.parent.resolve()
    container = "isac-polybench-diag-" + identity(str(folder))[:16]
    args = [
        "docker",
        "compose",
        "run",
        "--rm",
        "--no-deps",
        "--pull",
        "never",
        "-T",
        "--name",
        container,
    ]
    for name in ("Backend", "eval", "examples"):
        args += ["-v", f"{ROOT.as_posix()}/{name}:/app/{name}:ro"]
    args += [
        "-v",
        f"{parent.as_posix()}:/app/{parent.relative_to(ROOT).as_posix()}:rw",
        "-e",
        "PYTHONPATH=/app",
        "-e",
        "LLM_ENABLED=0",
        "--entrypoint",
        "python",
        "benchmark-runner",
        "-B",
        "-m",
        "eval.polybench_tools_v3",
        "--root",
        "/app/examples/polybench",
        "--case",
        case,
        "--output",
        "/app/" + relative,
    ]
    try:
        with (parent / "diagnostics-dispatch.log").open("w") as log:
            subprocess.run(
                args,
                cwd=ROOT,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=120,
                check=True,
            )
    except subprocess.TimeoutExpired:
        subprocess.run(
            ["docker", "rm", "-f", container], capture_output=True, timeout=15, check=False
        )
        raise
    return read(folder / "result.json")


def run_case(case, folder):
    if folder.exists():
        raise ValueError("Fresh case directory required; no silent restart")
    folder.mkdir(parents=True)
    started = time.monotonic()
    source_path = previous.discover(ROOT / "examples/polybench", case)
    source, header = source_path.read_text(), source_path.with_suffix(".h").read_text()
    model = read(ROOT / "work/matrix-continuation-20261113/model/s256/protocol.json")
    files = [
        Path(__file__),
        Path(__file__).with_name("polybench_action_schema.py"),
        Path(tools.__file__),
        Path(previous.__file__),
        Path(context.__file__),
        Path(previous.__file__).with_name("polybench_qwen_campaign.py"),
        Path(previous.__file__).with_name("polybench_matrix_candidates.py"),
        Path(previous.__file__).with_name("polybench_qwen_native.py"),
        Path(previous.__file__).with_name("polybench_matrix_trial.py"),
    ]
    history = {}
    for name in (
        "polybench-qwen-20261113",
        "polybench-qwen-compact-20261113",
        "polybench-qwen-tools-20261113",
        "polybench-qwen-tools-v31-20261113",
    ):
        path = ROOT / "work" / name / case / "result.json"
        if path.exists():
            value = read(path)
            history[name] = {
                k: value.get(k) for k in ("model_calls", "tokens_known", "full_checks")
            }
    protocol = {
        "case": "polybench:" + case,
        "variant": "compiler-generator-actions-v3.2-schema",
        "model": model["model"],
        "model_path": model["model_path"],
        "context_tokens": 24576,
        "calls": 6,
        "tokens": 48000,
        "full_checks": 2,
        "tool_calls": 3,
        "seconds": 900,
        "parameters": {**model["parameters"], "max_tokens": 2048},
        "source_sha256": file_sha(source_path),
        "header_sha256": file_sha(source_path.with_suffix(".h")),
        "code_hashes": {p.name: file_sha(p) for p in files},
        "previous_costs": history,
        "old_solutions_supplied": False,
        "generator_costs_included": True,
        "hypothesis_required": True,
    }
    write_json(folder / "protocol.json", protocol)
    snapshot = folder / "implementation"
    snapshot.mkdir()
    for path in files:
        shutil.copyfile(path, snapshot / path.name)
    ledger = CallLedger(
        folder / "polybench-calls.sqlite3", binding=identity(protocol), limit=6
    )
    row = {"case": case, "status": "budget_exhausted", "events": []}
    hypothesis = None
    available, checked, seen = (
        {},
        {},
        {context.fingerprint(source[slice(*previous.boundaries(source))])},
    )
    last, feedback, best = None, None, None
    calls_tools = checks = used = 0
    deadline = time.time() + 900
    try:
        diag_started = time.monotonic()
        facts = diagnostics(case, folder / "diagnostics")
        row["diagnostic_seconds"] = time.monotonic() - diag_started
        if facts["source_id"] != identity({"source": source}):
            raise ValueError("Compiler facts belong to another source")
        for turn in range(6):
            if time.time() >= deadline:
                break
            if {p.name: file_sha(p) for p in files} != protocol["code_hashes"]:
                raise ValueError("Frozen implementation changed")
            messages = context.messages(
                source,
                header,
                last,
                feedback,
                {
                    "model_calls": 6 - len(ledger.rows()),
                    "tools": 3 - calls_tools,
                    "checks": 2 - checks,
                    "tokens": 48000 - used,
                },
                system=SYSTEM,
                best_correct=best,
            )
            packet = json.loads(messages[1]["content"])
            phase = "initial_hypothesis" if hypothesis is None else "choose_next_action"
            eligible = (
                ["hypothesis"]
                if hypothesis is None
                else ["list_transformations", "check_generated", "generate", "finish"]
            )
            packet.update(phase=phase, eligible_actions=eligible, turn=turn)
            messages[0]["content"] += (
                f"\nCURRENT PHASE={phase}, turn={turn}. Allowed actions now: {eligible}. "
                + (
                    "No hypothesis has been recorded yet."
                    if hypothesis is None
                    else "Your initial hypothesis IS ALREADY RECORDED. "
                    "Do NOT emit hypothesis again. "
                    "Choose exactly one next action: list_transformations, generate, "
                    "check_generated (only after listing), or finish."
                )
            )
            packet.update(
                compiler_facts=facts,
                model_hypothesis_unverified=hypothesis,
                generator_results=list(available.values()),
                checked_candidates=checked,
            )
            messages[1]["content"] = json.dumps(packet, ensure_ascii=False)
            attempt = folder / f"action-{turn}"
            attempt.mkdir()
            write_json(attempt / "messages.json", {"messages": messages})
            dispatch_protocol = {
                **protocol,
                "parameters": {
                    **protocol["parameters"],
                    "response_format": response_format(
                        hypothesis_done=hypothesis is not None,
                        available=available,
                        tools_left=3 - calls_tools,
                        checks_left=2 - checks,
                        listed=any(
                            e.get("action") == "list_transformations" for e in row["events"]
                        ),
                    ),
                },
            }
            reply = request(
                messages, dispatch_protocol, ledger, f"action-{turn}", used, deadline
            )
            write_json(attempt / "reply.json", reply)
            cost = reply.get("usage", {}).get("total_tokens")
            if type(cost) is not int:
                raise ValueError("Unknown token usage; no retry")
            used += cost
            try:
                if (
                    len(reply.get("choices", [])) != 1
                    or reply["choices"][0].get("finish_reason") != "stop"
                ):
                    raise ValueError("Incomplete response, call spent")
                action = tools.parse_action(
                    reply["choices"][0]["message"]["content"],
                    hypothesis_done=hypothesis is not None,
                    available=available,
                )
                kind = action["action"]
                if kind == "hypothesis":
                    hypothesis = action["hypothesis"]
                    feedback = {
                        "stage": "hypothesis_recorded",
                        "error": "Unverified; choose next action",
                    }
                elif kind == "finish":
                    row.update(status="finished", reason=action["reason"])
                    row["events"].append({"turn": turn, **action})
                    break
                else:
                    if calls_tools >= 3:
                        raise ValueError("Tool budget exhausted; finish or stop")
                    calls_tools += 1
                    write_json(attempt / "tool-reserved.json", action)
                    if kind == "list_transformations":
                        result = tools.proposals(source)
                        available = {p["proposal_id"]: p for p in result["proposals"]}
                        write_json(attempt / "tool-result.json", result)
                        feedback = {
                            "stage": "generator_listed",
                            "error": result.get("unsupported_reason"),
                        }
                    else:
                        if checks >= 2:
                            raise ValueError("Full check budget exhausted")
                        replacement = (
                            available[action["proposal_id"]]["replacement"]
                            if kind == "check_generated"
                            else action["replacement"]
                        )
                        synthetic = {
                            "choices": [
                                {
                                    "finish_reason": "stop",
                                    "message": {
                                        "content": json.dumps(
                                            {
                                                "replacement": replacement,
                                                "reason": action.get(
                                                    "reason",
                                                    "requested generated candidate",
                                                ),
                                            }
                                        )
                                    },
                                }
                            ]
                        }
                        candidate, _ = previous.materialize(source, synthetic)
                        last = replacement
                        key = context.fingerprint(replacement)
                        if key in seen:
                            raise ValueError(
                                "Repeated token-equivalent code; no native dispatch"
                            )
                        seen.add(key)
                        candidate_path = attempt / "candidate.c"
                        candidate_path.write_text(candidate)
                        checks += 1
                        native = previous.native_check(
                            case, candidate_path, attempt / "native", deadline
                        )
                        feedback = native["feedback"]
                        cid = context.candidate_id(source, replacement)
                        checked[cid] = {
                            "correctness_passed": native["correctness_passed"],
                            "speed_confirmed": native["speed_confirmed"],
                            "origin": kind,
                            "proposal_id": action.get("proposal_id"),
                        }
                        if native["correctness_passed"]:
                            tested = {
                                "candidate_id": cid,
                                "turn": turn,
                                "selection_rank": previous.correct_rank(native),
                                "native_result_reference": str(
                                    attempt / "native/result.json"
                                ),
                                "origin": kind,
                            }
                            if best is None or previous.correct_rank(native) > tuple(
                                best["selection_rank"]
                            ):
                                best = tested
                        write_json(attempt / "tool-result.json", native)
                row["events"].append({"turn": turn, **action})
            except (ValueError, TypeError, KeyError) as exc:
                feedback = {
                    "stage": "action_rejected",
                    "error": str(exc),
                    "call_already_spent": True,
                }
                row["events"].append({"turn": turn, "rejected": str(exc)})
                write_json(attempt / "rejection.json", feedback)
            write_json(folder / "progress.json", row)
    except Exception as exc:
        row.update(
            status="stand_error_or_uncertain_dispatch", error=f"{type(exc).__name__}: {exc}"
        )
    finally:
        rows = ledger.rows()
        row.update(
            model_calls=len(rows),
            tokens_known=used,
            tool_calls=calls_tools,
            full_checks=checks,
            best_correct_candidate=best,
            model_hypothesis_unverified=hypothesis,
            model_seconds=sum(r.get("seconds") or 0 for r in rows),
            wall_seconds=time.monotonic() - started,
            manual_review="pending",
        )
        write_json(folder / "result.json", row)
    return row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case", choices=CASES, action="append")
    args = parser.parse_args()
    output = args.output.resolve()
    output.relative_to(ROOT)
    if output.exists():
        raise ValueError("Fresh study directory required")
    output.mkdir(parents=True)
    cases = tuple(args.case) if args.case else CASES
    write_json(
        output / "protocol.json",
        {
            "cases": list(cases),
            "variant": "v3.2-schema-constrained-actions",
            "model_calls_per_case": 6,
            "tool_calls_per_case": 3,
            "checks_per_case": 2,
            "context_tokens": 24576,
        },
    )
    rows = []
    for case in cases:
        print(case, "started", flush=True)
        rows.append(run_case(case, output / case))
        write_json(output / "summary.json", {"cases": rows})
        print(case, rows[-1]["status"], flush=True)
