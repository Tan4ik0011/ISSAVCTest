"""Predeclared 30-case A/B/C comparison, with equal resource ceilings."""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from pathlib import Path

from Backend.atomic_json import write_json
from eval.tsvc151 import experiment_agent as agent
from eval.tsvc151.checked_plan import http_json, identity


def prepare(output, budgets=None, *, calls=6, seconds=1800):
    output = Path(output).resolve()
    if not output.is_relative_to(agent.ROOT) or (output / "campaign.json").exists():
        raise ValueError("Use a new workspace output")
    if budgets is None:
        budgets = http_json("http://127.0.0.1:8002/api/tsvc151")
    rows = {r["id"]: r for r in budgets["cases"]}
    carried = {"s271": 10, "s2711": 3}
    for dbpath in (agent.ROOT / "work").glob("experiment*/**/calls.sqlite3"):
        previous = agent.read(dbpath.parent / "protocol.json")
        with sqlite3.connect(dbpath.resolve().as_uri() + "?mode=ro", uri=True) as db:
            count = db.execute("SELECT COUNT(*) FROM calls").fetchone()[0]
        case = previous["case"]
        carried[case] = carried.get(case, 0) + count
    for case in agent.COHORT:
        carry = carried.get(case, 0)
        row = rows[case]
        if (
            row.get("budget_history_status") != "available"
            or row["remaining_requests"] - carry < calls * 3
        ):
            raise ValueError("Insufficient known request budget: " + case)
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "budgets-before.json", budgets)
    tasks = []
    for i, case in enumerate(agent.COHORT):
        order = "ABC"[i % 3 :] + "ABC"[: i % 3]
        for mode in order:
            folder = output / case / mode
            protocol = agent.prepare(folder, case, mode, calls=calls, seconds=seconds)
            tasks.append(
                {"case": case, "mode": mode, "protocol_sha256": identity(protocol)}
            )
    protocol = {
        "version": 1,
        "cohort": agent.COHORT,
        "tasks": tasks,
        "script_sha256": agent.digest(Path(__file__).read_text()),
        "ceilings": {
            "calls": calls,
            "experiments": 3,
            "candidates": 2,
            "seconds": seconds,
            "tokens": 60000,
        },
        "prior_manual_calls": carried,
    }
    protocol["sha256"] = identity(protocol)
    write_json(output / "campaign.json", protocol)
    return protocol


def aggregate(output):
    output = Path(output).resolve()
    protocol = agent.read(output / "campaign.json")
    if identity({k: v for k, v in protocol.items() if k != "sha256"}) != protocol["sha256"]:
        raise ValueError("Campaign identity changed")
    totals = {
        m: {
            "finished": 0,
            "numerically_passed": 0,
            "simd": 0,
            "confirmed_speed": 0,
            "accepted_accelerations": 0,
            "model_calls": 0,
            "tokens": 0,
            "seconds": 0.0,
            "instruction_errors": 0,
            "lookup_requests": 0,
            "hypothesis_requests": 0,
            "candidate_requests": 0,
            "numerical_errors": 0,
            "invalid_actions": 0,
            "unproductive_candidates": 0,
        }
        for m in "ABC"
    }
    for task in protocol["tasks"]:
        folder = output / task["case"] / task["mode"]
        state = agent.read(folder / "state.json")
        result_path = folder / "results.json"
        results = agent.read(result_path) if result_path.exists() else []
        total = totals[task["mode"]]
        total["finished"] += state["status"] == "finished"
        total["seconds"] += state.get("seconds", 0)
        dbpath = folder / "calls.sqlite3"
        with sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True) as db:
            calls = db.execute("SELECT response FROM calls").fetchall()
        total["model_calls"] += len(calls)
        total["tokens"] += sum(
            json.loads(r[0]).get("usage", {}).get("total_tokens", 0) for r in calls if r[0]
        )
        candidates = [r["result"] for r in results if r["action"] == "candidate"]
        total["numerically_passed"] += any(
            r.get("public_passed") and r.get("closed_passed") for r in candidates
        )
        total["simd"] += any(r.get("substantive_simd") for r in candidates)
        total["confirmed_speed"] += any(
            r.get("speed", {}).get("status") == "confirmed" for r in candidates
        )
        total["accepted_accelerations"] += any(r.get("accepted") for r in candidates)
        for r in results:
            value = r["result"]
            field = {
                "lookup": "lookup_requests",
                "hypothesis": "hypothesis_requests",
                "candidate": "candidate_requests",
            }.get(r["action"])
            if field:
                total[field] += 1
            total["invalid_actions"] += value.get("status") in {
                "invalid_action",
                "invalid_tool_request",
            }
            total["numerical_errors"] += value.get("status") in {
                "public_correctness_failed",
                "closed_correctness_failed",
            }
            total["unproductive_candidates"] += r[
                "action"
            ] == "candidate" and not value.get("accepted", False)
            # Compile failures also include errors unrelated to intrinsics.
            total["instruction_errors"] += value.get("status") == "not_found"
        total["compile_failures"] = total.get("compile_failures", 0) + sum(
            r.get("status") == "generated_compile_failure" for r in candidates
        )
    for total in totals.values():
        total["accepted_per_hour"] = (
            3600 * total["accepted_accelerations"] / total["seconds"]
            if total["seconds"]
            else None
        )
    return {
        "modes": totals,
        "cohort_size": 30,
        "note": "Finite correctness, SIMD, speed and final acceptance counted separately.",
    }


def run(output):
    output = Path(output).resolve()
    if not output.is_relative_to(agent.ROOT):
        raise ValueError("Campaign output outside workspace")
    protocol = agent.read(output / "campaign.json")
    if identity({k: v for k, v in protocol.items() if k != "sha256"}) != protocol["sha256"]:
        raise ValueError("Campaign identity changed")
    if protocol["cohort"] != agent.COHORT or protocol["script_sha256"] != agent.digest(
        Path(__file__).read_text()
    ):
        raise ValueError("Frozen campaign changed")
    with agent.lock(output):
        for task in protocol["tasks"]:
            if (output / "STOP").exists():
                break
            folder = output / task["case"] / task["mode"]
            if identity(agent.read(folder / "protocol.json")) != task["protocol_sha256"]:
                raise ValueError("Frozen arm changed")
            write_json(
                output / "state.json",
                {"status": "running", **task, "updated_at": time.time()},
            )
            try:
                agent.run(folder)
            except Exception as error:
                write_json(
                    output / "state.json",
                    {"status": "needs_attention", **task, "error": str(error)},
                )
                raise
            write_json(output / "report.json", aggregate(output))
        write_json(
            output / "state.json",
            {
                "status": "stopped" if (output / "STOP").exists() else "finished",
                "updated_at": time.time(),
            },
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        prepare(args.output)
    if args.run:
        run(args.output)
    if args.report:
        print(json.dumps(aggregate(args.output)), flush=True)
