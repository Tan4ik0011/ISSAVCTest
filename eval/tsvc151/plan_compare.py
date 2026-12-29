"""Compare charged LLM planning and direct generation on a matched TSVC2 cohort."""

from __future__ import annotations

import argparse
import json
import re
import time
from collections import Counter
from importlib import import_module
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.benchmark_stats import strict_benchmark_decision
from Backend.candidate_patch import (
    apply_response,
    digest,
    function_digest,
)
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT, catalog

from . import full_run, pilot
from .full_run import (
    CATALOG,
    CPP_TRANSPORT,
    MODEL,
    SPEC_FIELDS,
    FullRun,
    index_cases,
    json_sha,
)
from .pilot import GATE_FILES, LIMIT, STUDY, choose_stage, file_sha, read_json, task_note

PROTOCOL = "tsvc2-plan-compare-20261105-v1"
BRANCH = "plan-compare-20261105"
ARMS = ("direct", "planned")
CASES = 24
FIELDS = (*SPEC_FIELDS, "archive_note", "archive_function_sha256")
PLAN_COMMENT = "// ISAC_PLAN "
PLAN_LIMITS = {"family": 40, "route": 16, "change": 160, "proof": 160}
ROUTES = {"source_refactor", "direct_simd"}
PLANNER_TRANSPORT = "plan_json_v1"


def parse_plans(source: str, attempt: dict) -> list[dict]:
    """Require metadata on an unchanged function, bound to the actual revision."""
    normalized = attempt.get("normalized_response") or {}
    function = normalized.get("replacement_function")
    revisions = attempt.get("revisions") or []
    if (
        not isinstance(function, str)
        or normalized.get("required_headers") != []
        or len(revisions) != 1
    ):
        raise ValueError("Planning response lacks the original function or adds headers")
    revision = revisions[0]
    code = apply_response(source, function, [], validate=False)
    if code != revision["code"] or digest(code) != revision["sha256"]:
        raise ValueError("Planning metadata and candidate revision differ")
    if function_digest(code) != function_digest(source):
        raise ValueError("Planning response changed executable tokens")
    lines = function.splitlines()
    first, last = function.find("{"), function.rfind("}")
    plans = []
    offset = 0
    for line in lines:
        if line.lstrip().startswith(PLAN_COMMENT):
            if not first < offset < last:
                raise ValueError("Planning comment lies outside function body")
            value = json.loads(line.lstrip().removeprefix(PLAN_COMMENT))
            if not isinstance(value, dict) or set(value) != set(PLAN_LIMITS):
                raise ValueError("Planning comment does not match the schema")
            for key, bound in PLAN_LIMITS.items():
                field = value[key]
                if (
                    not isinstance(field, str)
                    or not field.strip()
                    or len(field) > bound
                    or any(not 32 <= ord(ch) <= 126 for ch in field)
                ):
                    raise ValueError(f"Invalid planning field: {key}")
            if value["route"] not in ROUTES:
                raise ValueError("Planning route is unsupported")
            plans.append(value)
        offset += len(line) + 1
    if len(plans) != 2:
        raise ValueError("Planning response must contain two plans")
    for key in ("family", "change"):
        if len({tuple(re.findall(r"[a-z0-9]+", plan[key].lower())) for plan in plans}) != 2:
            raise ValueError(f"Planning alternatives repeat {key}")
    return plans


def archive_note(row):
    return (
        f" Public archive observation: {row['archive_note']}" if row["archive_note"] else ""
    )


def check_note(note):
    if len(note) > 2000:
        raise ValueError("Model note exceeds API limit")
    return note


def planning_note_v1(row):
    return check_note(
        "This first request records two alternatives only. Copy the exact SOURCE function, "
        "including all original operations. Insert exactly two separate // ISAC_PLAN "
        "comments just inside its body, each followed by one JSON object on the same line: "
        '{"family":"short distinct family","route":"source_refactor or direct_simd",'
        '"change":"specific change at most 160 chars",'
        '"proof":"exact proof at most 160 chars"}. '
        "Use a single exact route value per plan. Describe two different transformations. "
        "The comments are metadata. Preserve all executable tokens and add no headers. "
        "Keep the outer JSON C++ contract and empty explanation. Aim for exact FP SIMD "
        "speedup in both GCC and Clang. No FMA, reassociation or stronger restrict."
        + archive_note(row)
    )


def planning_note(row):
    evidence = archive_note(row).replace(
        " Seek a different useful schedule with exact results and gain on both compilers.",
        "",
    )
    return check_note(
        "Archive evidence for choosing plans:"
        + evidence
        + "\n\nThe requested transformation on this call is to ANNOTATE THE SOURCE. "
        "Insert exactly two consecutive // ISAC_PLAN lines just after the opening brace. "
        "Each line carries a JSON object with family, route, change and proof "
        "string fields. "
        "The two family and change values must differ. The route is source_refactor or "
        "direct_simd. Describe a concrete change and one exact FP or memory obligation in "
        "at most 160 characters each. Use distinct schedules aiming at GCC and Clang. "
        "For example, the syntax is:\n"
        '// ISAC_PLAN {"family":"peel","route":"source_refactor",'
        '"change":"Isolate a boundary","proof":"Preserve the crossing value"}\n'
        "Replace the example with two plans for this source. Include both comments in "
        "replacement_function, then keep the original function statements and signature. "
        "The generated function is an annotation only. Implementation is a later call. "
        "Use required_headers [] and empty explanation."
    )


def code_note(row, stage, cost=""):
    note = task_note(row, stage) + archive_note(row)
    if "plan_index" in stage:
        plan = row["planner_result"]["plans"][stage["plan_index"]]
        note += (
            f" Implement the selected LLM plan [{plan['family']}]: "
            f"{plan['change']} Proof: {plan['proof']}"
        )
    return check_note(note + cost)


def freeze(output: Path, arm: str, cohort: dict, baseline: dict) -> None:
    if (output / "protocol.json").exists():
        raise ValueError("Frozen plan comparison already exists; resume it instead")
    if arm not in ARMS or len(cohort["cases"]) != CASES:
        raise ValueError("Comparison requires two arms with the same 24 cases")
    canonical = index_cases(catalog(), "id")
    compiled = index_cases(baseline, "case_id")
    index_cases(cohort, "case")
    if baseline.get("identity_sha256") != json_sha(baseline["identity"]):
        raise ValueError("Fresh baseline identity changed")
    rows = []
    for case in cohort["cases"]:
        name = case["case"]
        spec = canonical[name]
        current = compiled[name]
        if (
            any(
                case[key] != spec[key] or current[key] != spec[key]
                for key in ("source", "source_sha256")
            )
            or current["status"] != "complete"
            or current["current_adapted_stratum"] != case["current_adapted_stratum"]
            or case["budget_before"]["remaining_requests"] < 2 * LIMIT
        ):
            raise ValueError(f"Source, baseline or matched allocation changed: {name}")
        if not case["goals"] or any(
            g["arithmetic_mode"] != "strict" for g in case["goals"]
        ):
            raise ValueError(f"Only strict source goals are allowed: {name}")
        row = {
            **case,
            "stages": [],
            "max_attempts": LIMIT,
            "search_request_limit": LIMIT,
            "carried_requests": 0,
            "lifetime_request_limit": 100,
            "archive_function_sha256": case.get("archive_function_sha256"),
        }
        archive_sha = row["archive_function_sha256"]
        if (
            not isinstance(row["archive_note"], str)
            or len(row["archive_note"]) > 750
            or archive_sha is not None
            and not re.fullmatch(r"[0-9a-f]{64}", archive_sha)
        ):
            raise ValueError(f"Public archive observation is invalid: {name}")
        for index in range(len(row["goals"])):
            code_note(row, {"goal": index, "repair_depth": 1})
        planning_note(row)
        rows.append(row)
    protocol = {
        "protocol": PROTOCOL,
        "revision": 1,
        "arm": arm,
        "branch": f"{BRANCH}-{arm}",
        "api_root": "http://127.0.0.1:8002",
        "model_api_root": "http://127.0.0.1:8081",
        "model_alias": MODEL,
        "context_tokens": 16384,
        "total_slots": 1,
        "cpp_transport": CPP_TRANSPORT,
        "numerical_mode": "strict",
        "evidence_profile": "standard",
        "seed": None,
        "sampling_scope": "Record actual generation_parameters; planning counts toward cap",
        "scope": "Matched TSVC2 speed-first model pilot",
        "implementation_sha256": implementation_hash(),
        "controller_sha256": file_sha(Path(__file__)),
        "pilot_sha256": file_sha(Path(pilot.__file__)),
        "full_run_sha256": file_sha(Path(full_run.__file__)),
        "catalog_sha256": file_sha(CATALOG),
        "gate_sha256": {name: file_sha(ROOT / name) for name in GATE_FILES},
        "baseline_identity_sha256": baseline["identity_sha256"],
        "baseline_report_sha256": json_sha(baseline),
        "cohort_sha256": json_sha(cohort),
        "maximum_requests": CASES * LIMIT,
        "per_function_limit": LIMIT,
        "cases": [{key: row[key] for key in FIELDS} for row in rows],
    }
    protocol["sha256"] = json_sha(protocol)
    write_json(output / "baseline/report.json", baseline)
    write_json(
        output / "state.json",
        {
            "protocol": PROTOCOL,
            "status": "prepared",
            "protocol_sha256": protocol["sha256"],
            "model_request_ledger": [],
            "runs": rows,
        },
    )
    write_json(output / "protocol.json", protocol)


class PlanCompare(FullRun):
    """Use the existing session API, registered request accounting and strict gates."""

    @property
    def external_planner(self):
        return (
            self.protocol["arm"] == "planned"
            and self.protocol.get("planner_transport") == PLANNER_TRANSPORT
        )

    def comment_plan_count(self, row):
        if self.external_planner:
            return row.get("comment_plan_attempts", 0)
        return int(self.protocol["arm"] == "planned")

    def key(self, row, action):
        return (
            "plan-compare-" + digest(f"{self.protocol['arm']}:{row['case']}:{action}")[:48]
        )

    def guard(self):
        self.halt_check()
        protocol = self.protocol
        arm = protocol["arm"]
        frozen = {key: value for key, value in protocol.items() if key != "sha256"}
        if (
            arm not in ARMS
            or protocol["protocol"] != PROTOCOL
            or protocol["branch"] != f"{BRANCH}-{arm}"
            or protocol["numerical_mode"] != "strict"
            or protocol["sha256"] != json_sha(frozen)
            or self.state["protocol_sha256"] != protocol["sha256"]
            or protocol["maximum_requests"] != CASES * LIMIT
            or protocol.get("planner_transport") is not None
            and not self.external_planner
        ):
            raise ValueError("Frozen comparison protocol changed")
        specs = protocol["cases"]
        index = index_cases(protocol, "case")
        if len(index) != CASES:
            raise ValueError("Matched allocation changed")
        carried = {}
        for spec, row in zip(specs, self.state["runs"], strict=True):
            if any(
                row.get(key) != spec[key]
                for key in FIELDS
                if not (self.external_planner and key == "carried_requests")
            ):
                raise ValueError("Frozen comparison case or archive observation changed")
            charged = row["carried_requests"]
            if self.external_planner:
                legacy = self.comment_plan_count(row)
                first_stage = (row["stages"] or [{}])[0]
                if (
                    type(charged) is not int
                    or charged not in {0, 1}
                    or type(legacy) is not int
                    or legacy not in {0, 1}
                    or legacy != int(first_stage.get("reason") == "planning_only")
                ):
                    raise ValueError(
                        "External planner or legacy attempt allocation changed"
                    )
            carried[row["case"]] = charged
        ledger = self.state["model_request_ledger"]
        if len({item["key"] for item in ledger}) != len(ledger):
            raise ValueError("Duplicate model request identity")
        session_requests = Counter(item["case"] for item in ledger)
        if any(
            session_requests[case] + charged > LIMIT for case, charged in carried.items()
        ):
            raise ValueError("Planner and code requests exceed the matched allocation")
        for item in ledger:
            target = item["target_attempt"]
            if (
                item["case"] not in index
                or not 1 <= target <= LIMIT
                or item["key"] != self.key(item, f"generate-{target}")
            ):
                raise ValueError("Frozen comparison request allocation changed")
        if (
            file_sha(Path(__file__)) != protocol["controller_sha256"]
            or self.external_planner
            and file_sha(Path(import_module("eval.tsvc151.plan_only").__file__))
            != protocol["planner_module_sha256"]
            or file_sha(Path(pilot.__file__)) != protocol["pilot_sha256"]
            or file_sha(Path(full_run.__file__)) != protocol["full_run_sha256"]
            or file_sha(CATALOG) != protocol["catalog_sha256"]
            or implementation_hash() != protocol["implementation_sha256"]
            or any(
                file_sha(ROOT / name) != protocol["gate_sha256"][name]
                for name in GATE_FILES
            )
            or json_sha(read_json(self.output / "baseline/report.json"))
            != protocol["baseline_report_sha256"]
        ):
            raise ValueError("Verifier, controller, catalog or baseline changed")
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

    def save(self):
        self.state["updated_at"] = time.time()
        path = STUDY / self.protocol["branch"] / "run-state.json"
        branch = {
            "protocol": PROTOCOL,
            "protocol_sha256": self.protocol["sha256"],
            "runs": [
                {
                    key: row.get(key)
                    for key in (
                        "case",
                        "session_id",
                        "max_attempts",
                        "search_request_limit",
                        "lifetime_request_limit",
                        "carried_requests",
                    )
                }
                for row in self.state["runs"]
            ],
            "max_model_requests": self.protocol["maximum_requests"],
            "lifetime_request_limit": 100,
        }
        previous = read_json(path) if path.exists() else None
        if previous:
            if previous["protocol_sha256"] != branch["protocol_sha256"]:
                raise ValueError("Registered comparison branch belongs to another protocol")
            for old, current in zip(previous["runs"], branch["runs"], strict=True):
                if old["case"] != current["case"] or old["session_id"] not in {
                    None,
                    current["session_id"],
                }:
                    raise ValueError("Registered comparison session changed")
        write_json(self.output / "state.json", self.state)
        if previous != branch:
            write_json(path, branch)

    def prepare(self):
        path = STUDY / "experiment-registry.json"
        registry = read_json(path)
        archive = self.output / "registry-before.json"
        if not archive.exists():
            write_json(archive, registry)
        self.save()
        branch = self.protocol["branch"]
        if branch not in registry["directories"]:
            registry["directories"].append(branch)
            write_json(path, registry)

    def post(self, row, endpoint, payload):
        if (
            self.comment_plan_count(row)
            and endpoint.endswith("/review")
            and payload.get("attempt") == 1
            and payload.get("action") == "verify"
        ):
            raise ValueError("A planning response cannot be verified or executed")
        if endpoint.endswith("/attempts") and row.get("carried_requests"):
            ledger = self.state["model_request_ledger"]
            if not any(item["key"] == payload["request_key"] for item in ledger):
                code_requests = sum(item["case"] == row["case"] for item in ledger)
                if code_requests + row["carried_requests"] >= LIMIT:
                    raise ValueError("Planner and code requests exhausted the matched cap")
        return super().post(row, endpoint, payload)

    def record_external_plan(self, row, doc):
        path = self.output / "plans-json" / f"{row['case']}.json"
        if row["carried_requests"]:
            if not path.exists():
                row.update(
                    planner_result={
                        "status": "interrupted",
                        "reason": "Reservation retained",
                    },
                    finished=True,
                    terminal_reason="planner_interrupted",
                )
                self.save()
                return
            artifact = read_json(path)
            if (
                artifact["transport"] != PLANNER_TRANSPORT
                or artifact["protocol_sha256"] != self.protocol["sha256"]
                or artifact["source_sha256"] != row["source_sha256"]
                or artifact["session_id"] != doc["id"]
                or artifact["attempts_before_dispatch"] != len(doc["attempts"])
            ):
                raise ValueError("Saved external planner result belongs to another request")
            result = artifact["result"]
        else:
            if path.exists():
                raise ValueError("External planner artifact lacks its reservation")
            spent = len(doc["attempts"])
            if spent >= LIMIT or doc["query_budget"]["remaining"] <= 0:
                row.update(finished=True, terminal_reason="request_budget_exhausted")
                return
            self.guard()
            row["carried_requests"] = 1
            self.save()
            charged = self.doc(row)
            budget = charged["query_budget"]
            if (
                len(charged["attempts"]) != spent
                or budget["role"] != "primary"
                or budget["role_limit"] != LIMIT
                or budget["role_spent"] != spent + 1
                or budget["lifetime_spent"] + budget["reserved_for_controls"]
                > budget["lifetime_limit"]
                or charged.get("active_job")
                or charged.get("pause_requested")
                or charged.get("stop_requested")
            ):
                raise ValueError("API did not acknowledge the external planner reservation")
            planner = import_module("eval.tsvc151.plan_only")
            result = planner.run_plan(self, row)
        row["planner_result"] = result
        if result["status"] != "valid":
            row.update(finished=True, terminal_reason="planner_invalid")
        self.save()

    def record_plan(self, row, doc):
        attempt = doc["attempts"][0]
        if attempt.get("checked_revision") or attempt.get("feedback"):
            raise ValueError("Planning response unexpectedly entered native verification")
        try:
            plans = parse_plans(doc["source"], attempt)
        except (ValueError, TypeError, KeyError) as error:
            outcome = {"status": "invalid", "reason": str(error)}
        else:
            outcome = {"status": "valid", "plans": plans, "selected_index": 0}
        raw = attempt.get("raw_response")
        artifact = self.output / "plans" / f"{row['case']}.json"
        write_json(artifact, {**outcome, "raw_response": raw, "attempt": 1})
        if attempt["status"] == "awaiting_review":
            revision = attempt["revisions"][-1]
            self.reject(row, attempt, revision, "Planning-only response. Never execute it.")
        row["planner_result"] = outcome
        if outcome["status"] == "invalid":
            row.update(finished=True, terminal_reason="planner_invalid")

    def reject(self, row, attempt, revision, reason):
        self.post(
            row,
            f"/api/sessions/{row['session_id']}/review",
            {
                "action": "reject_transformation",
                "attempt": attempt["number"],
                "revision": revision["number"],
                "note": reason,
                "request_key": self.key(row, "reject-" + revision["sha256"]),
            },
        )

    def generate(self, row, doc):
        attempts = doc["attempts"]
        target = len(attempts) + 1
        planned = self.protocol["arm"] == "planned"
        if planned and not self.external_planner and target == 1:
            stage = {
                "goal": 0,
                "route": "source_refactor",
                "repair_depth": 0,
                "reason": "planning_only",
            }
            note = planning_note(row)
        else:
            stage = choose_stage(row, attempts)
            if planned:
                first_code = len(attempts) == self.comment_plan_count(row)
                repair = not first_code and stage["repair_depth"] == 1
                index = 0 if first_code or repair else 1
                selected = row["planner_result"]["plans"][index]
                stage.update(plan_index=index, route=selected["route"])
                if not repair:
                    stage.update(repair_depth=0, reason="implement_model_plan")
            note = code_note(row, stage)
        if len(row["stages"]) < target:
            row["stages"].append(stage)
        elif row["stages"][target - 1] != stage:
            raise ValueError("Saved model stage changed during resume")
        route = stage["route"]
        if doc["generation_strategy"] != route:
            self.post(
                row,
                f"/api/sessions/{row['session_id']}/strategy",
                {
                    "generation_strategy": route,
                    "request_key": self.key(row, f"route-{target}-{route}"),
                },
            )
        self.guard()
        self.post(
            row,
            f"/api/sessions/{row['session_id']}/attempts",
            {
                "request_key": self.key(row, f"generate-{target}"),
                "note": note,
            },
        )

    def evaluate_latest(self, row, doc):
        attempt = doc["attempts"][-1]
        revisions = attempt.get("revisions") or []
        if not revisions or attempt["status"] in {
            "duplicate",
            "policy_rejected",
            "rejected",
        }:
            return
        revision = revisions[-1]
        identity = revision["sha256"]
        if identity == row.get("handled_revision"):
            return
        if digest(revision["code"]) != identity:
            raise ValueError("Candidate SHA changed")
        if (
            row["archive_function_sha256"] is not None
            and function_digest(revision["code"]) == row["archive_function_sha256"]
        ):
            self.reject(
                row, attempt, revision, "Repeats the archived candidate token body."
            )
            row["handled_revision"] = identity
            row.setdefault("archive_duplicates", []).append(attempt["number"])
            return
        if attempt.get("checked_revision") != revision["number"]:
            self.post(
                row,
                f"/api/sessions/{row['session_id']}/review",
                {
                    "action": "verify",
                    "attempt": attempt["number"],
                    "revision": revision["number"],
                    "request_key": self.key(row, "verify-" + identity),
                },
            )
            doc = self.wait_idle(row)
            if self._finish_on_session_failure(row, doc):
                return
            attempt = doc["attempts"][-1]
        feedback = attempt.get("feedback") or {}
        receipt = feedback.get("execution_receipt") or {}
        if (
            receipt.get("implementation_sha256") != self.protocol["implementation_sha256"]
            or receipt.get("source_sha256") != row["source_sha256"]
            or receipt.get("candidate_sha256") != identity
        ):
            raise ValueError("Native receipt does not match this comparison")
        simd = (feedback.get("simd_transformation_decision") or {}).get("eligible")
        speed, reason = strict_benchmark_decision(
            feedback,
            min_speedup=1.0,
            max_cv=0.10,
            min_samples=15,
        )
        row["latest_outcome"] = {
            "attempt": attempt["number"],
            "candidate_sha256": identity,
            "validation_passed": feedback.get("validation_passed"),
            "failure_stage": feedback.get("failure_stage"),
            "simd_eligible": simd,
            "strict_timing_passed": speed,
            "strict_timing_reason": reason,
        }
        if speed and simd is True:
            self.qualify(row, doc, attempt, revision)
        elif attempt["status"] == "needs_confirmation":
            self.reject(
                row, attempt, revision, "Initial portable speed or SIMD screen failed."
            )
        row["handled_revision"] = identity

    def visit(self, row):
        if not row.get("session_id"):
            source = (ROOT / row["source"]).read_text(encoding="utf-8")
            if digest(source) != row["source_sha256"]:
                raise ValueError("Pinned comparison source changed")
            doc = self.post(
                row,
                "/api/sessions",
                {
                    "code": source,
                    "max_attempts": LIMIT,
                    "request_key": self.key(row, "create"),
                    "verification_profile": "tsvc151_v1",
                    "numerical_mode": "strict",
                    "generation_strategy": "source_refactor",
                    "success_objective": "simd_transformation",
                    "evidence_profile": "standard",
                },
            )
            if doc["attempts"]:
                raise ValueError("Creation must return a fresh comparison session")
            row["session_id"] = doc["id"]
            self.save()
        doc = self.wait_idle(row)
        if self._finish_on_session_failure(row, doc):
            return
        attempts = doc["attempts"]
        if self.external_planner and "planner_result" not in row:
            self.record_external_plan(row, doc)
        elif (
            not self.external_planner
            and self.comment_plan_count(row)
            and len(attempts) == 1
        ):
            if "planner_result" not in row:
                self.record_plan(row, doc)
        elif len(attempts) > self.comment_plan_count(row):
            self.evaluate_latest(row, doc)
        if row.get("finished"):
            return
        doc = self.doc(row)
        if (
            len(attempts) + row["carried_requests"] >= LIMIT
            or doc["query_budget"]["remaining"] <= 0
        ):
            row.update(finished=True, terminal_reason="request_budget_exhausted")
        else:
            self.generate(row, doc)
        self.save()

    def report(self):
        rows = self.state["runs"]
        reasons = Counter(row["terminal_reason"] for row in rows if row.get("finished"))
        result = {
            "protocol": PROTOCOL,
            "arm": self.protocol["arm"],
            "status": self.state["status"],
            "functions": len(rows),
            "maximum_requests": self.protocol["maximum_requests"],
            "reserved_requests": len(self.state["model_request_ledger"])
            + sum(row["carried_requests"] for row in rows),
            "finished": sum(reasons.values()),
            "terminal_reasons": dict(reasons),
            "accepted_correctness_and_simd": reasons["accepted_correctness_and_simd"],
            "pending_review": [
                row["case"]
                for row in rows
                if row.get("terminal_reason") == "pending_structural_review"
            ],
            "confirmed_accelerations": 0,
            "runs": rows,
        }
        write_json(self.output / "report.json", result)
        return result

    def run_case(self, case):
        lock = import_module("work.autoveccoder-tsvc2-20261016.controller").writer_lock
        with lock(self.output.parent), lock(self.output):
            self.protocol = read_json(self.output / "protocol.json")
            self.state = read_json(self.output / "state.json")
            self.guard()
            self.prepare()
            row = next(row for row in self.state["runs"] if row["case"] == case)
            self.state.update(status="running", phase=case)
            self.save()
            try:
                if pending := row.get("pending_action"):
                    answer = self.post(row, pending["endpoint"], pending["payload"])
                    if pending["endpoint"] == "/api/sessions":
                        row["session_id"] = answer["id"]
                        self.save()
                while not row.get("finished"):
                    self.visit(row)
                    self.save()
                if all(item.get("finished") for item in self.state["runs"]):
                    self.state["status"] = "finished"
            except Exception as error:
                self.state.update(status="error", error=str(error))
                raise
            finally:
                self.save()
                self.report()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--arm", choices=ARMS)
    parser.add_argument("--cohort", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--case")
    args = parser.parse_args(argv)
    if args.freeze:
        if not all((args.arm, args.cohort, args.baseline)):
            parser.error("--freeze requires --arm, --cohort and --baseline")
        freeze(args.output, args.arm, read_json(args.cohort), read_json(args.baseline))
    if args.run:
        run = PlanCompare(args.output)
        if args.case:
            run.run_case(args.case)
        else:
            lock = import_module("work.autoveccoder-tsvc2-20261016.controller").writer_lock
            with lock(run.output.parent):
                run.run()
    if not args.freeze and not args.run:
        parser.error("Select --freeze or --run")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
