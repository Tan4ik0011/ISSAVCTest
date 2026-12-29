"""Run strict model-generated TSVC2 candidates over the entire pinned catalog."""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from copy import deepcopy
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT, catalog

from . import pilot
from .pilot import GATE_FILES, LIMIT, STUDY, Pilot, file_sha, read_json, task_note

PROTOCOL = "tsvc2-full-llm-20261105-v1"
BRANCH = "full-llm-20261105"
MODEL = "qwen2.5-coder-7b"
CPP_TRANSPORT = "json_cpp_v1"
CATALOG = ROOT / "eval/tsvc151/catalog.json"
STRATA = ("missed_both", "simd_or_mixed", "unresolved")
SPEC_FIELDS = (
    "case", "source", "source_sha256", "tier", "current_adapted_stratum", "goals",
    "budget_before", "max_attempts", "search_request_limit", "lifetime_request_limit",
    "carried_requests",
)


def json_sha(value: dict) -> str:
    return digest(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False))


def index_cases(snapshot: dict, id_field: str) -> dict:
    rows = snapshot["cases"]
    indexed = {row[id_field]: row for row in rows}
    if len(indexed) != len(rows):
        raise ValueError("Duplicate case identity")
    return indexed


def full_cohort(inventory: dict, baseline: dict, budgets: dict, hints: dict) -> list[dict]:
    canonical = index_cases(catalog(), "id")
    planned = index_cases(inventory, "case_id")
    compiled = index_cases(baseline, "case_id")
    available = index_cases(budgets, "id")
    if len(canonical) != 151 or planned.keys() != canonical.keys():
        raise ValueError("Planning inventory must cover the full pinned TSVC2 catalog")
    if compiled.keys() != canonical.keys() or hints.keys() - canonical.keys():
        raise ValueError("Compiler baseline or task hint case identity changed")
    hint_order = {name: position for position, name in enumerate(hints)}
    rows = []
    for name, original in canonical.items():
        plan = planned[name]
        fresh = compiled[name]
        budget = available.get(name, {})
        if any(plan[key] != original[key] or fresh[key] != original[key]
               for key in ("source", "source_sha256")):
            raise ValueError(f"Pinned source identity changed: {name}")
        goals = deepcopy(plan["goals"])
        if not goals or any(goal.get("arithmetic_mode") != "strict" for goal in goals):
            raise ValueError(f"Strict source goal is required: {name}")
        if name in hints:
            hint = hints[name]
            if not isinstance(hint, str) or not hint.strip():
                raise ValueError(f"Missing task hint instruction: {name}")
            goals[0]["instruction"] = hint.strip() + " " + goals[0]["instruction"]
        reason = None
        remaining = budget.get("remaining_requests")
        if fresh["status"] != "complete":
            reason = "compiler_baseline_unavailable"
        elif plan["harness_status"] != "supported":
            reason = "requires_harness"
        elif (budget.get("budget_history_status") != "available"
              or type(remaining) is not int):
            reason = "budget_history_unavailable"
        elif remaining <= 0:
            reason = "shared_request_budget_exhausted"
        row = {
            "case": name, "source": original["source"],
            "source_sha256": original["source_sha256"], "tier": plan["tier"],
            "current_adapted_stratum": fresh.get("current_adapted_stratum"),
            "goals": goals, "stages": [],
            "budget_before": {key: budget.get(key) for key in (
                "lifetime_requests", "reserved_for_controls", "remaining_requests",
            )},
            "carried_requests": 0, "max_attempts": LIMIT,
            "search_request_limit": 0 if reason else min(LIMIT, remaining),
            "lifetime_request_limit": 100,
        }
        if reason:
            row.update(finished=True, terminal_reason=reason)
        for index in range(len(goals)):
            task_note(row, {"goal": index, "repair_depth": 1})
        rows.append(row)
    priority = {name: index for index, name in enumerate(STRATA)}
    return sorted(rows, key=lambda row: (
        hint_order.get(row["case"], len(hint_order)),
        priority.get(row["current_adapted_stratum"], len(priority)),
        row["source_sha256"],
    ))


def freeze(
    output: Path, inventory: dict, baseline: dict, budgets: dict, hints: dict | None = None,
) -> None:
    path = output / "protocol.json"
    if path.exists():
        raise ValueError("Full TSVC2 protocol already exists; resume it instead")
    if baseline.get("identity_sha256") != json_sha(baseline["identity"]):
        raise ValueError("Compiler baseline identity changed")
    rows = full_cohort(inventory, baseline, budgets, hints or {})
    protocol = {
        "protocol": PROTOCOL, "revision": 1, "branch": BRANCH,
        "api_root": "http://127.0.0.1:8002", "model_api_root": "http://127.0.0.1:8081",
        "model_alias": MODEL, "context_tokens": 16384, "total_slots": 1,
        "cpp_transport": CPP_TRANSPORT, "numerical_mode": "strict",
        "evidence_profile": "standard", "seed": None,
        "sampling_scope": "Record actual generation_parameters on every attempt",
        "scope": "Full TSVC2 catalog; LLM-generated replacements and repairs only",
        "implementation_sha256": implementation_hash(),
        "controller_sha256": file_sha(Path(__file__)),
        "pilot_sha256": file_sha(Path(pilot.__file__)),
        "catalog_sha256": file_sha(CATALOG),
        "gate_sha256": {name: file_sha(ROOT / name) for name in GATE_FILES},
        "baseline_identity_sha256": baseline["identity_sha256"],
        "baseline_report_sha256": json_sha(baseline),
        "maximum_requests": sum(row["search_request_limit"] for row in rows),
        "per_function_limit": LIMIT,
        "cases": [{key: row[key] for key in SPEC_FIELDS} for row in rows],
    }
    protocol["sha256"] = json_sha(protocol)
    write_json(output / "baseline/report.json", baseline)
    write_json(output / "state.json", {
        "protocol": PROTOCOL, "status": "prepared", "protocol_sha256": protocol["sha256"],
        "model_request_ledger": [], "runs": rows,
    })
    write_json(path, protocol)


class FullRun(Pilot):
    """Reuse the pilot's jobs and gates with the full TSVC2 request allocation."""

    def guard(self):
        self.halt_check()
        protocol = self.protocol
        frozen = {key: value for key, value in protocol.items() if key != "sha256"}
        if (
            protocol["protocol"] != PROTOCOL or protocol["branch"] != BRANCH
            or protocol["numerical_mode"] != "strict"
            or protocol["sha256"] != json_sha(frozen)
            or self.state["protocol_sha256"] != protocol["sha256"]
        ):
            raise ValueError("Full TSVC2 protocol/state identity changed")
        specs = protocol["cases"]
        runs = self.state["runs"]
        canonical = index_cases(catalog(), "id")
        if len(specs) != 151 or {row["case"] for row in specs} != canonical.keys():
            raise ValueError("Full TSVC2 catalog allocation changed")
        for expected, actual in zip(specs, runs, strict=True):
            original = canonical[expected["case"]]
            if (any(actual.get(key) != expected[key] for key in SPEC_FIELDS)
                    or expected["source"] != original["source"]
                    or expected["source_sha256"] != original["source_sha256"]):
                raise ValueError("Full TSVC2 case identity or source goal changed")
        caps = {row["case"]: row["search_request_limit"] for row in specs}
        ledger = self.state["model_request_ledger"]
        keys = {entry["key"] for entry in ledger}
        if len(keys) != len(ledger) or len(ledger) > protocol["maximum_requests"]:
            raise ValueError("Full TSVC2 request allocation changed")
        for entry in ledger:
            target = entry["target_attempt"]
            case = entry["case"]
            if (
                not 1 <= target <= caps.get(case, 0)
                or entry["key"] != self.key(entry, f"generate-{target}")
            ):
                raise ValueError("Full TSVC2 request allocation changed")
        if (
            file_sha(Path(__file__)) != protocol["controller_sha256"]
            or file_sha(Path(pilot.__file__)) != protocol["pilot_sha256"]
            or file_sha(CATALOG) != protocol["catalog_sha256"]
            or implementation_hash() != protocol["implementation_sha256"]
            or any(file_sha(ROOT / name) != protocol["gate_sha256"][name]
                   for name in GATE_FILES)
            or json_sha(read_json(self.output / "baseline/report.json"))
               != protocol["baseline_report_sha256"]
        ):
            raise ValueError("Full TSVC2 verifier, controller or baseline identity changed")
        if self.api.request("/api/health").get("llm_available") is not True:
            raise RuntimeError("Local model unavailable")
        props = self.model.request("/props")
        if (
            props.get("model_alias") != protocol["model_alias"]
            or props.get("default_generation_settings", {}).get("n_ctx")
               != protocol["context_tokens"]
            or props.get("total_slots") != protocol["total_slots"]
        ):
            raise ValueError("Model alias/context/parallelism changed")

    def key(self, row, action):
        identity = f"{PROTOCOL}:{BRANCH}:{row['case']}:{action}"
        return "full-tsvc2-" + digest(identity)[:48]

    def save(self):
        self.state["updated_at"] = time.time()
        registered = [{
            "case": row["case"], "session_id": row.get("session_id"),
            "carried_requests": row["carried_requests"],
            "max_attempts": row["max_attempts"],
            "search_request_limit": row["search_request_limit"],
            "lifetime_request_limit": row["lifetime_request_limit"],
        } for row in self.state["runs"]]
        branch = {
            "protocol": PROTOCOL, "protocol_sha256": self.protocol["sha256"],
            "runs": registered, "lifetime_request_limit": 100,
            "max_model_requests": self.protocol["maximum_requests"],
        }
        path = STUDY / BRANCH / "run-state.json"
        previous = read_json(path) if path.exists() else None
        if previous:
            if previous["protocol_sha256"] != branch["protocol_sha256"]:
                raise ValueError("Registered full branch belongs to another protocol")
            for old, current in zip(previous["runs"], registered, strict=True):
                if (old["case"] != current["case"]
                        or old["session_id"] not in {None, current["session_id"]}):
                    raise ValueError("Registered full branch/session identity changed")
        write_json(self.output / "state.json", self.state)
        if previous != branch:
            write_json(path, branch)

    def prepare(self):
        registry_path = STUDY / "experiment-registry.json"
        registry = read_json(registry_path)
        before = self.output / "registry-before.json"
        if not before.exists():
            write_json(before, registry)
        self.save()
        if BRANCH not in registry["directories"]:
            registry["directories"].append(BRANCH)
            write_json(registry_path, registry)

    def doc(self, row):
        document = super().doc(row)
        for attempt in document["attempts"]:
            revisions = attempt["revisions"]
            if (
                attempt.get("model") != self.protocol["model_alias"]
                or attempt.get("output_format") != self.protocol["cpp_transport"]
                or len(revisions) > 1
                or any(rev["origin"] != "qwen" or rev["number"] != 1 for rev in revisions)
                or revisions and not attempt.get("raw_response")
            ):
                raise ValueError("Attempt or candidate lacks the frozen LLM provenance")
        return document

    def post(self, row, endpoint, payload):
        if endpoint != "/api/sessions":
            scope = f"/api/sessions/{row['session_id']}/"
            action = endpoint.removeprefix(scope)
            if action not in {"attempts", "strategy", "review"} or (
                action == "review"
                and (payload.get("action") not in {"verify", "reject_transformation"}
                     or "code" in payload)
            ):
                raise ValueError("Only LLM-generated candidates and verification allowed")
        if endpoint.endswith("/attempts"):
            ledger = self.state["model_request_ledger"]
            request_key = payload["request_key"]
            if not any(entry["key"] == request_key for entry in ledger):
                used = sum(entry["case"] == row["case"] for entry in ledger)
                if used >= row["search_request_limit"]:
                    raise RuntimeError("Frozen per-case request allocation exhausted")
        return super().post(row, endpoint, payload)

    def visit(self, row):
        if not row.get("session_id"):
            source = (ROOT / row["source"]).read_text(encoding="utf-8")
            if digest(source) != row["source_sha256"]:
                raise ValueError("Pinned full TSVC2 source changed")
            document = self.post(row, "/api/sessions", {
                "code": source, "max_attempts": LIMIT,
                "request_key": self.key(row, "create"),
                "verification_profile": "tsvc151_v1", "numerical_mode": "strict",
                "generation_strategy": "source_refactor",
                "success_objective": "simd_transformation", "evidence_profile": "standard",
            })
            if document["attempts"]:
                raise ValueError("Creation must return a fresh full TSVC2 session")
            row["session_id"] = document["id"]
            self.save()
        # Finish this case before beginning the next baseline. On resume the
        # inherited controller replays any pending POST before entering visit.
        while not row.get("finished"):
            super().visit(row)
            self.save()

    def report(self):
        rows = self.state["runs"]
        reasons = Counter(row.get("terminal_reason") for row in rows if row.get("finished"))
        result = {
            "protocol": PROTOCOL, "status": self.state["status"],
            "functions": len(rows), "maximum_requests": self.protocol["maximum_requests"],
            "reserved_requests": len(self.state["model_request_ledger"]),
            "finished": sum(reasons.values()), "terminal_reasons": dict(reasons),
            "accepted_correctness_and_simd": reasons["accepted_correctness_and_simd"],
            "pending_review": [
                row["case"] for row in rows
                if row.get("terminal_reason") == "pending_structural_review"
            ],
            "confirmed_accelerations": 0,
            "timing_scope": "Initial native measurements; confirmation is a separate pass",
            "runs": rows,
        }
        write_json(self.output / "report.json", result)
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--inventory", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--budgets", type=Path)
    parser.add_argument("--hints", type=Path)
    args = parser.parse_args(argv)
    if args.freeze:
        if not all((args.inventory, args.baseline, args.budgets)):
            parser.error("--freeze requires --inventory, --baseline and --budgets")
        freeze(args.output, read_json(args.inventory), read_json(args.baseline),
               read_json(args.budgets), read_json(args.hints) if args.hints else None)
    if args.run:
        FullRun(args.output).run()
    if not args.freeze and not args.run:
        parser.error("Select --freeze or --run")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
