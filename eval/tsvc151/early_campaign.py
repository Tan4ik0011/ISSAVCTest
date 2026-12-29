"""Frozen 30-case comparison of organised early hypothesis checks, not free tools."""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import sqlite3
import time
from collections import Counter
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.evidence_study import implementation_hash
from Backend.numerical_contract import STRICT_FLAGS, contract
from Backend.tsvc_context import ROOT
from eval.tsvc151 import early_agent as agent
from eval.tsvc151.checked_plan import http_json, identity
from eval.tsvc151.experiment_failures import classify_failure

VERSION = "organised-early-hypothesis-30-v1"
SEEDS = (20261111, 20261112)
COHORT = tuple(agent.old.COHORT)
CONTROLS = {"s271", "s1113"}
METRICS = (
    "full_correctness",
    "useful_simd",
    "confirmed_speed",
    "accepted",
    "manual_review",
)
LIMITS = {"calls": 6, "candidates": 4, "experiments": 3, "seconds": 1800, "tokens": 60000}


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def hashes():
    return {
        **agent.hashes(),
        **{
            "eval/tsvc151/" + name: sha(ROOT / "eval/tsvc151" / name)
            for name in ("early_campaign.py", "experiment_failures.py")
        },
    }


def validate_calibration(path):
    """Require both measured interaction checks and source-bound semantic review."""
    path = Path(path).resolve()
    assessment = read(path / "assessment.json")
    review = read(path / "semantic-review.json")
    if assessment.get("passed") is not True or review.get("passed") is not True:
        raise ValueError("Calibration and semantic review must both pass before freeze")
    if assessment.get("protocol_sha256") != identity(read(path / "protocol.json")):
        raise ValueError("Calibration protocol binding differs")
    if (
        assessment.get("helpers") != agent.hashes()
        or assessment.get("implementation") != implementation_hash()
    ):
        raise ValueError("Calibration helper or implementation revision changed")
    artifacts = assessment.get("artifacts")
    if not isinstance(artifacts, dict) or not artifacts:
        raise ValueError("Calibration artifact inventory missing")
    required = {"protocol.json", "results.json", "calls.sqlite3", "state.json"}
    if not required <= artifacts.keys():
        raise ValueError("Calibration inventory omits required interaction evidence")
    for name, expected in artifacts.items():
        item = (path / name).resolve()
        if not item.is_relative_to(path) or not item.is_file() or sha(item) != expected:
            raise ValueError("Calibration artifact missing or changed: " + name)
    if (
        review.get("assessment_sha256") != sha(path / "assessment.json")
        or review.get("artifacts_sha256") != identity(artifacts)
        or review.get("reviewer") != "root"
        or not review.get("notes")
    ):
        raise ValueError("Semantic review is missing or not bound to calibration evidence")
    return {
        "path": str(path),
        "assessment_sha256": sha(path / "assessment.json"),
        "semantic_review_sha256": sha(path / "semantic-review.json"),
        "protocol_sha256": assessment["protocol_sha256"],
        "artifact_inventory_sha256": identity(artifacts),
    }


def _ledger(path):
    if not path.is_file():
        raise ValueError("Required historical dispatch ledger missing: " + str(path))
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute("SELECT * FROM calls ORDER BY stage")]


def historical_counts():
    """Count direct calls absent from UI history, using actual immutable sources."""
    counts = dict.fromkeys(COHORT, 0)
    receipts, seen, ledgers = [], {}, set()

    def add(case, key, path):
        if key in seen:
            if seen[key] != case:
                raise ValueError("A historical call ID is attributed to different cases")
            return
        seen[key] = case
        counts[case] += 1
        receipts.append({"case": case, "key": key, "artifact": str(path.resolve())})

    for model in ("30b", "35b", "9b"):
        for stage in ("plan", "code"):
            path = (
                ROOT / "work/proof-before-code-20261110" / model / (stage + "-request.json")
            )
            payload = read(path)
            if not isinstance(payload, dict) or not payload.get("messages"):
                raise ValueError("Required historical request is not valid: " + str(path))
            add("s271", "request:" + str(path.resolve()).casefold(), path)

    def collect(case, folder):
        path = folder / "calls.sqlite3"
        ledgers.add(str(path.resolve()).casefold())
        for row in _ledger(path):
            if not row.get("call_id"):
                raise ValueError("Historical call ID missing in " + str(folder))
            add(case, "call:" + row["call_id"], folder / "calls.sqlite3")

    checked = ("s271-final", "s271-typed-json", "s2711", "s2711-json", "s2711-typed-json")
    for name in checked:
        folder = ROOT / "work/checked-plan-20261110" / name
        case = read(folder / "protocol.json")["case"]
        if case not in {"s271", "s2711"}:
            raise ValueError("Unexpected case in historical checked-plan source")
        collect(case, folder)
    pilot = ROOT / "work/experiment-agent-pilot-20261111"
    if read(pilot / "protocol.json")["case"] != "s271":
        raise ValueError("Unexpected historical pilot case")
    collect("s271", pilot)
    old = ROOT / "work/experiment-abc30-20261111-v2"
    for task in read(old / "campaign.json")["tasks"]:
        collect(task["case"], old / task["case"] / task["mode"])
    manifests = set((ROOT / "work").rglob("campaign.json"))
    registry = ROOT / "work/early-study-history.json"
    if registry.exists():
        for folder in read(registry)["campaigns"]:
            manifest = Path(folder) / "campaign.json"
            if not manifest.is_file():
                raise ValueError(
                    "Registered historical campaign is missing: " + str(manifest)
                )
            manifests.add(manifest)
    for manifest in manifests:
        text = manifest.read_text(encoding="utf-8-sig")
        if VERSION not in text:
            continue
        previous = json.loads(text)
        if previous.get("version") != VERSION:
            continue
        for task in previous["tasks"]:
            folder = (manifest.parent / task["directory"]).resolve()
            if not folder.is_relative_to(manifest.parent.resolve()):
                raise ValueError("Historical campaign arm path outside its experiment")
            if not (folder / "protocol.json").is_file():
                raise ValueError("Required historical arm protocol missing: " + str(folder))
            stored = read(folder / "protocol.json")
            if (
                stored.get("version") != agent.VERSION
                or stored.get("case") != task["case"]
                or stored.get("calibration")
            ):
                raise ValueError("Historical campaign arm identity differs")
            collect(task["case"], folder)
    # Discover every new-version standalone/campaign ledger, regardless of folder name.
    # Unrelated historical protocols are ignored before JSON decoding.
    for path in (ROOT / "work").rglob("protocol.json"):
        text = path.read_text(encoding="utf-8-sig")
        if agent.VERSION not in text:
            continue
        protocol = json.loads(text)
        if protocol.get("version") != agent.VERSION or protocol.get("calibration"):
            continue
        case = protocol.get("case")
        if case in counts:
            collect(case, path.parent)
    for path in (ROOT / "work").rglob("calls.sqlite3"):
        if (
            str(path.resolve()).casefold() not in ledgers
            and not (path.parent / "protocol.json").is_file()
            and path.relative_to(ROOT / "work").parts[0].startswith("early")
        ):
            raise ValueError(
                "Unattributed early-study ledger missing protocol: " + str(path)
            )
    return {
        "counts": counts,
        "calls": receipts,
        "total_direct_calls": sum(counts.values()),
        "policy": "Deduplicate SQLite call_id and resolved JSON request paths; "
        "all dispatch reservations count, including uncertain calls.",
    }


def _task_order(seeds):
    tasks = []
    for si, seed in enumerate(seeds):
        for ci, case in enumerate(COHORT):
            rotate = (si + ci) % 3
            for mode in "ABC"[rotate:] + "ABC"[:rotate]:
                tasks.append(
                    {
                        "seed": seed,
                        "case": case,
                        "mode": mode,
                        "known_control": case in CONTROLS,
                        "directory": f"seed-{seed}/{case}/{mode}",
                    }
                )
    return tasks


def prepare(output, calibration, *, budgets=None, seeds=SEEDS):
    output = Path(output).resolve()
    if not output.is_relative_to(ROOT) or output.exists():
        raise ValueError("Use a new output directory within the workspace")
    seeds = tuple(seeds)
    if (
        not 1 <= len(seeds) <= 2
        or len(set(seeds)) != len(seeds)
        or any(type(seed) is not int or seed < 0 for seed in seeds)
    ):
        raise ValueError("Provide one or two distinct nonnegative seeds")
    calibration_binding = validate_calibration(calibration)
    history = historical_counts()
    budgets = (
        budgets if budgets is not None else http_json("http://127.0.0.1:8002/api/tsvc151")
    )
    rows = {r["id"]: r for r in budgets["cases"]}
    required = LIMITS["calls"] * 3 * len(seeds)
    budget_plan = []
    for case in COHORT:
        row = rows.get(case)
        if (
            row is None
            or row.get("budget_history_status") != "available"
            or type(row.get("remaining_requests")) is not int
        ):
            raise ValueError("Historical request budget unavailable: " + case)
        direct = history["counts"][case]
        remaining = row["remaining_requests"] - direct
        if remaining < required:
            raise ValueError(
                f"Insufficient historical budget for {case}: "
                f"{remaining} remain, {required} planned"
            )
        budget_plan.append(
            {
                "case": case,
                "ui_remaining": row["remaining_requests"],
                "direct_calls_carried": direct,
                "effective_remaining": remaining,
                "reserved_for_study": required,
                "remaining_after_maximum": remaining - required,
            }
        )
    output.mkdir(parents=True)
    write_json(output / "historical-calls.json", history)
    write_json(output / "budgets-before.json", budgets)
    tasks = _task_order(seeds)
    for task in tasks:
        protocol = agent.prepare(
            output / task["directory"],
            task["case"],
            task["mode"],
            seed=task["seed"],
            **LIMITS,
        )
        task["protocol_sha256"] = identity(protocol)
        task["source_sha256"] = protocol["source_sha256"]
    protocol = {
        "version": VERSION,
        "cohort": list(COHORT),
        "controls": sorted(CONTROLS),
        "seeds": list(seeds),
        "single_seed_preliminary": len(seeds) == 1,
        "limits": LIMITS,
        "model": agent.old.MODEL,
        "model_path": agent.old.MODEL_PATH,
        "flags": list(STRICT_FLAGS),
        "numerical_contract": contract("strict"),
        "helpers": hashes(),
        "implementation": implementation_hash(),
        "calibration": calibration_binding,
        "budget_plan": budget_plan,
        "historical_calls_sha256": sha(output / "historical-calls.json"),
        "budget_snapshot_sha256": sha(output / "budgets-before.json"),
        "tasks": tasks,
        "method": "C requires a model-selected early experiment, not free tool choice.",
        "primary_comparison": "C versus B",
        "secondary_comparison": "B versus A",
        "no_cross_arm_answers": True,
        "scope": "Predeclared 30 cases, two seeds by default; limited local study, "
        "not a general model-capability estimate.",
    }
    protocol["sha256"] = identity(protocol)
    write_json(output / "campaign.json", protocol)
    registry = ROOT / "work/early-study-history.json"
    registered = read(registry) if registry.exists() else {"version": 1, "campaigns": []}
    registered["campaigns"] = sorted(set(registered["campaigns"]) | {str(output)})
    write_json(registry, registered)
    write_json(output / "state.json", {"status": "prepared", "tasks": len(tasks)})
    return protocol


def load_protocol(output, *, runtime=False):
    output = Path(output).resolve()
    if not output.is_relative_to(ROOT):
        raise ValueError("Campaign output outside workspace")
    protocol = read(output / "campaign.json")
    if (
        protocol.get("version") != VERSION
        or protocol.get("cohort") != list(COHORT)
        or identity({k: v for k, v in protocol.items() if k != "sha256"})
        != protocol.get("sha256")
    ):
        raise ValueError("Frozen campaign identity/cohort changed")
    expected = _task_order(protocol["seeds"])
    actual = [{k: task[k] for k in expected[0]} for task in protocol["tasks"]]
    if actual != expected:
        raise ValueError("Frozen seed/mode task order changed")
    for name, key in (
        ("historical-calls.json", "historical_calls_sha256"),
        ("budgets-before.json", "budget_snapshot_sha256"),
    ):
        if sha(output / name) != protocol[key]:
            raise ValueError("Frozen historical budget evidence changed")
    if runtime and (
        protocol["helpers"] != hashes()
        or protocol["implementation"] != implementation_hash()
        or validate_calibration(protocol["calibration"]["path"]) != protocol["calibration"]
    ):
        raise ValueError("Frozen implementation or calibration evidence changed")
    return protocol


def _outcome(results):
    candidates = [row["result"] for row in results if row["action"] == "candidate"]
    full = [r for r in candidates if r.get("public_passed") and r.get("closed_passed")]
    accepted = any(r.get("accepted") for r in full)
    return {
        "full_correctness": bool(full),
        "useful_simd": any(r.get("substantive_simd") for r in full),
        "confirmed_speed": any(
            r.get("speed", {}).get("status") == "confirmed" for r in full
        ),
        "accepted": accepted,
        "manual_review": not accepted
        and any(
            r.get("speed", {}).get("status") == "confirmed"
            and not r.get("accepted")
            and r.get("structural_review") == "pending_manual_review"
            for r in full
        ),
    }


def _experiment_audit(folder, rows):
    entries = []
    for row in rows:
        if row["action"] != "hypothesis":
            continue
        request, result = row.get("request") or {}, row["result"]
        counterexamples = [
            r.get("counterexample") or r.get("counterexample_bits")
            for r in result.get("reports", [])
        ]
        subsequent = []
        for candidate in rows:
            if candidate["action"] != "candidate" or candidate["turn"] <= row["turn"]:
                continue
            action = candidate.get("request") or {}
            if row["turn"] not in action.get("evidence", []):
                continue
            prior = next(
                (
                    item
                    for item in reversed(rows)
                    if item["action"] == "candidate" and item["turn"] < row["turn"]
                ),
                None,
            )
            before = (prior.get("request") or {}).get("code", "") if prior else ""
            after = action.get("code", "")
            subsequent.append(
                {
                    "turn": candidate["turn"],
                    "revision": action.get("revision"),
                    "code_sha256": agent.old.digest(after),
                    "code_artifact": str(
                        folder / f"turn-{candidate['turn']:03d}" / "candidate.cpp"
                    ),
                    "status": candidate["result"].get("status"),
                    "first_full_candidate_after_experiment": prior is None,
                    "diff_from_prior_candidate": "\n".join(
                        difflib.unified_diff(
                            before.splitlines(),
                            after.splitlines(),
                            fromfile="prior_candidate",
                            tofile="next_candidate",
                        )
                    ),
                }
            )
        entries.append(
            {
                "turn": row["turn"],
                "claim": request.get("claim"),
                "target_excerpt": request.get("target_excerpt"),
                "kind": request.get("kind"),
                "status": result.get("status"),
                "found_error": result.get("status") == "counterexample",
                "counterexamples": [x for x in counterexamples if x],
                "subsequent_linked_candidates": subsequent,
                "semantic_link_status": "Model-provided links require semantic review; "
                "the text/diff is not proof of correction.",
            }
        )
    return entries


def _dispatch_counts(folder, results):
    """Separate model proposals, actual reservations and completed tool executions."""
    tools = _ledger(folder / "tools.sqlite3")
    counts = {}
    for kind, noun in (
        ("candidate", "candidate"),
        ("lookup", "reference"),
        ("hypothesis", "experiment"),
    ):
        selected = []
        for row in tools:
            request = json.loads(row["request"])
            if request.get("action", {}).get("action") == kind:
                selected.append(row)
        counts[noun + "_attempts"] = sum(r["action"] == kind for r in results)
        counts[noun + "_dispatches"] = len(selected)
        counts[noun + "_pending"] = sum(
            r["status"] in {"reserved", "uncertain"} for r in selected
        )
        completed = [r for r in selected if r["status"] == "success" and r.get("response")]
        counts[noun + "_completed_responses"] = len(completed)
        responses = [json.loads(r["response"]) for r in completed]
        # Compilation and runtime are different stages. A rejected DSL never ran C++.
        if kind == "hypothesis":
            executed = [
                r
                for r in responses
                if r.get("executed") is True
                or (
                    r.get("executed") is not False
                    and r.get("status") in {"counterexample", "no_counterexample"}
                )
            ]
            counts["experiment_compile_attempts"] = sum(
                r.get("status")
                in {
                    "compile_failed",
                    "experiment_failed",
                    "counterexample",
                    "no_counterexample",
                }
                for r in responses
            )
            counts["experiment_compile_failures"] = sum(
                r.get("status") == "compile_failed" for r in responses
            )
            counts["experiment_scope_rejections"] = sum(
                r.get("status") in {"invalid_tool_request", "unsupported_hypothesis"}
                for r in responses
            )
        else:
            executed = [
                r
                for r in responses
                if r.get("executed") is not False
                and r.get("status")
                not in {"invalid_tool_request", "unsupported_hypothesis"}
            ]
        counts[noun + "_executions"] = len(executed)
    counts["candidate_checks"] = counts["candidate_executions"]
    counts["reference_requests"] = counts["reference_dispatches"]
    counts["experiment_requests"] = counts["experiment_dispatches"]
    return counts


def aggregate(output):
    output = Path(output).resolve()
    protocol = load_protocol(output)
    arms, experiments = [], []
    for task in protocol["tasks"]:
        folder = output / task["directory"]
        if identity(read(folder / "protocol.json")) != task["protocol_sha256"]:
            raise ValueError("Frozen arm protocol changed")
        state = read(folder / "state.json")
        finished = state["status"] == "finished"
        if finished:
            agent.old.terminal_receipt(folder, verify=True)
        results = (
            read(folder / "results.json") if (folder / "results.json").exists() else []
        )
        calls = _ledger(folder / "calls.sqlite3")
        dispatch_counts = _dispatch_counts(folder, results)
        tokens, unknown = 0, 0
        for call in calls:
            response = json.loads(call["response"]) if call.get("response") else {}
            usage = response.get("usage", {}).get("total_tokens")
            if type(usage) is int and usage >= 0:
                tokens += usage
            else:
                unknown += 1
        reasons = Counter()
        for row in results:
            action = row.get("request") or {}
            classification = classify_failure(
                row["action"],
                row["result"],
                code=action.get("code", ""),
                model_action=action,
            )
            if classification["category"] not in {"successful_action", "accepted"}:
                reasons[classification["category"] + ":" + classification["detail"]] += 1
        outcome = _outcome(results) if finished else dict.fromkeys(METRICS, False)
        arms.append(
            {
                **task,
                "state": state["status"],
                "finished": finished,
                **outcome,
                "model_calls": len(calls),
                "tokens": tokens,
                "unknown_usage_calls": unknown,
                "model_seconds": sum(call.get("seconds") or 0.0 for call in calls),
                "wall_seconds": state.get(
                    "seconds",
                    max(0.0, time.time() - state["started_at"])
                    if state.get("started_at")
                    else 0.0,
                ),
                **dispatch_counts,
                "reasons": dict(reasons),
            }
        )
        if task["mode"] == "C":
            experiments.extend({**task, **e} for e in _experiment_audit(folder, results))

    def summarize(rows):
        completed = [r for r in rows if r["finished"]]
        failure = Counter()
        for row in rows:
            failure.update(row["reasons"])
        result = {name: sum(r[name] for r in completed) for name in METRICS}
        resource_keys = (
            "model_calls",
            "tokens",
            "unknown_usage_calls",
            "model_seconds",
            "wall_seconds",
            "candidate_checks",
            "reference_requests",
            "experiment_requests",
            "experiment_compile_attempts",
            "experiment_compile_failures",
            "experiment_scope_rejections",
        )
        resource_keys += tuple(
            noun + suffix
            for noun in ("candidate", "reference", "experiment")
            for suffix in (
                "_attempts",
                "_dispatches",
                "_pending",
                "_completed_responses",
                "_executions",
            )
        )
        result.update({key: sum(r[key] for r in rows) for key in resource_keys})
        result.update(finished=len(completed), planned=len(rows), reasons=dict(failure))
        result["accepted_per_hour"] = (
            3600 * result["accepted"] / result["wall_seconds"]
            if result["wall_seconds"]
            else None
        )
        return result

    groups = {"all": set(COHORT), "controls": CONTROLS, "other_28": set(COHORT) - CONTROLS}
    by_seed, unique, replicated = {}, {}, {}
    for seed in protocol["seeds"]:
        by_seed[str(seed)] = {
            group: {
                mode: summarize(
                    [
                        r
                        for r in arms
                        if r["seed"] == seed and r["mode"] == mode and r["case"] in cases
                    ]
                )
                for mode in "ABC"
            }
            for group, cases in groups.items()
        }
    for group, cases in groups.items():
        unique[group], replicated[group] = {}, {}
        for mode in "ABC":
            selected = [r for r in arms if r["case"] in cases and r["mode"] == mode]
            unique[group][mode] = {
                metric: len({r["case"] for r in selected if r["finished"] and r[metric]})
                for metric in METRICS
            }
            replicated[group][mode] = {
                metric: sum(
                    all(
                        any(
                            r["case"] == case
                            and r["seed"] == seed
                            and r["finished"]
                            and r[metric]
                            for r in selected
                        )
                        for seed in protocol["seeds"]
                    )
                    for case in cases
                )
                for metric in METRICS
            }
    comparisons = {}
    for title, left, right in (("C_vs_B", "C", "B"), ("B_vs_A", "B", "A")):
        comparisons[title] = {}
        for seed in protocol["seeds"]:
            comparisons[title][str(seed)] = {}
            for group, cases in groups.items():
                a = {
                    r["case"]: r
                    for r in arms
                    if r["mode"] == left
                    and r["seed"] == seed
                    and r["finished"]
                    and r["case"] in cases
                }
                b = {
                    r["case"]: r
                    for r in arms
                    if r["mode"] == right
                    and r["seed"] == seed
                    and r["finished"]
                    and r["case"] in cases
                }
                paired = set(a) & set(b)
                comparisons[title][str(seed)][group] = {
                    "paired_complete_cases": len(paired),
                    "metrics": {
                        metric: {
                            "left_count": sum(a[c][metric] for c in paired),
                            "right_count": sum(b[c][metric] for c in paired),
                            "left_only": sorted(
                                c for c in paired if a[c][metric] and not b[c][metric]
                            ),
                            "right_only": sorted(
                                c for c in paired if b[c][metric] and not a[c][metric]
                            ),
                        }
                        for metric in METRICS
                    },
                }
    resources = {}
    for mode in "ABC":
        summary = summarize([r for r in arms if r["mode"] == mode])
        resources[mode] = {
            k: v for k, v in summary.items() if k not in {*METRICS, "accepted_per_hour"}
        }
        resources[mode]["accepted_replicate_runs"] = summary["accepted"]
        distinct = unique["all"][mode]["accepted"]
        resources[mode]["unique_accepted_functions"] = distinct
        resources[mode]["unique_accepted_per_hour"] = (
            3600 * distinct / summary["wall_seconds"] if summary["wall_seconds"] else None
        )
    return {
        "version": VERSION,
        "campaign_sha256": protocol["sha256"],
        "single_seed_preliminary": protocol["single_seed_preliminary"],
        "cohort_size": 30,
        "seed_count": len(protocol["seeds"]),
        "by_seed": by_seed,
        "unique_functions_across_seeds": unique,
        "replicated_in_all_seeds": replicated,
        "mode_resource_totals": resources,
        "comparisons": comparisons,
        "arms": arms,
        "C_experiment_followup": experiments,
        "interpretation": "Primary C versus B tests organised early checking. B versus A "
        "tests compact facts. Repeated seeds are not distinct functions; "
        "model-provided revision links do not prove semantic correction.",
    }


def run(output):
    output = Path(output).resolve()
    protocol = load_protocol(output, runtime=True)
    with agent.old.lock(output):
        for task in protocol["tasks"]:
            if (output / "STOP").exists():
                break
            folder = output / task["directory"]
            write_json(
                output / "state.json",
                {"status": "running", **task, "updated_at": time.time()},
            )
            if identity(read(folder / "protocol.json")) != task["protocol_sha256"]:
                raise ValueError("Frozen arm protocol changed")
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
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--calibration", type=Path)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--seeds", type=int, nargs="+", default=list(SEEDS))
    args = parser.parse_args()
    if args.prepare:
        if args.calibration is None:
            parser.error("--calibration is required for preparation")
        prepare(args.output, args.calibration, seeds=args.seeds)
    if args.run:
        run(args.output)
    if args.report:
        print(json.dumps(aggregate(args.output)), flush=True)
