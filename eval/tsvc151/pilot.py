"""A bounded, registered TSVC2 pilot over the existing durable session API."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import time
import urllib.error
import urllib.request
from importlib import import_module
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT

PROTOCOL = "tsvc2-staged-goals-20261104-v1"
QUOTAS = {"direct": 4, "boundary": 2, "ordered": 2,
          "control": 2, "indexed": 1, "layout": 1}
BRANCH = "staged-20261104"
STUDY = ROOT / "work/tsvc151-20261011"
LIMIT = 3
GATE_FILES = (
    "work/tsvc151-20261011/public_special_gate.py",
    "work/tsvc151-20261011/qualify.py",
    "eval/tsvc151/audit.py",
)


def file_sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def select_cohort(inventory: dict, baseline: dict, budgets: dict) -> list[dict]:
    """Fixed quotas, fresh compiler strata and hash ties; no candidate outcomes."""
    current = {row["case_id"]: row for row in baseline["cases"]}
    available = {row["id"]: row for row in budgets["cases"]}
    result = []
    for tier, quota in QUOTAS.items():
        eligible = []
        for row in inventory["cases"]:
            case = row["case_id"]
            compiled = current.get(case, {})
            budget = available.get(case, {})
            if (row["tier"] != tier or compiled.get("status") != "complete"
                    or compiled.get("source_sha256") != row["source_sha256"]
                    or budget.get("budget_history_status") != "available"
                    or budget.get("remaining_requests", 0) < LIMIT):
                continue
            eligible.append(row)
        if len(eligible) < quota:
            raise ValueError(f"Insufficient fresh baseline/budget for tier quota: {tier}")

        def key(row):
            stratum = current[row["case_id"]]["current_adapted_stratum"]
            priority = {"missed_both": 0, "simd_or_mixed": 1, "unresolved": 2}
            tie = digest(PROTOCOL + row["source_sha256"])
            return priority.get(stratum, 3), tie

        for row in sorted(eligible, key=key)[:quota]:
            result.append({
                "case": row["case_id"], "source": row["source"],
                "source_sha256": row["source_sha256"], "tier": tier,
                "current_adapted_stratum": current[row["case_id"]][
                    "current_adapted_stratum"],
                "goals": row["goals"], "stages": [],
                "budget_before": {key: available[row["case_id"]].get(key) for key in (
                    "lifetime_requests", "reserved_for_controls", "remaining_requests")},
                "carried_requests": 0, "max_attempts": LIMIT,
                "search_request_limit": LIMIT, "lifetime_request_limit": 100,
            })
    return result


def choose_stage(row: dict, attempts: list[dict]) -> dict:
    """One bounded public repair; duplicates move route/goal within three calls."""
    previous = (row.get("stages") or [None])[-1]
    latest = (attempts or [{}])[-1]
    feedback = latest.get("confirmation") or latest.get("feedback") or {}
    if not previous:
        return {"goal": 0, "route": "source_refactor", "repair_depth": 0,
                "reason": "source_first"}
    repairable = (
        previous["repair_depth"] == 0 and latest.get("revisions")
        and latest.get("status") not in {"duplicate", "invalid_response", "rejected"}
        and feedback.get("validation_passed") is False
        and feedback.get("failure_stage") in {
            "compile", "correctness", "sanitizer", "sanitizer_correctness",
        }
    )
    if repairable:
        return {**previous, "repair_depth": 1, "reason": "one_public_native_repair"}
    goal = previous["goal"]
    if previous["route"] == "direct_simd":
        goal = (goal + 1) % len(row["goals"])
    return {"goal": goal, "route": "direct_simd", "repair_depth": 0,
            "reason": "change_route_or_goal"}


def task_note(row: dict, stage: dict) -> str:
    goal = row["goals"][stage["goal"]]
    proofs = list(dict.fromkeys(
        proof for item in row["goals"] for proof in item["requires_proof"]
    ))
    note = (
        "Use one exploration task; interpret generic exploration focus within it. "
        f"TASK {goal['id']}: {goal['instruction']} "
        "All required obligations: " + "; ".join(proofs) + ". "
        "Preserve exact FP, signed zero, NaN/Inf, all memory dependencies, "
        "pointer state and bounds. No FMA, fast-math or stronger restrict."
    )
    if stage["repair_depth"]:
        note += " Repair the recorded public failure once within this task."
    if len(note) > 2000:
        raise ValueError("Single-goal note exceeds API limit; proof rules cannot truncate")
    return note


class API:
    def __init__(self, base: str):
        if not base.startswith("http://127.0.0.1:"):
            raise ValueError("This pilot uses local endpoints only")
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, route: str, payload: dict | None = None) -> dict:
        request = urllib.request.Request(
            self.base + route,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={"Content-Type": "application/json"},
        )
        with self.opener.open(request, timeout=30) as response:
            return json.load(response)


class Pilot:
    def __init__(self, output: Path, *, api=None, model=None):
        self.output = output.resolve()
        self.protocol = read_json(self.output / "protocol.json")
        self.state = read_json(self.output / "state.json")
        self.api = api or API(self.protocol["api_root"])
        self.model = model or API(self.protocol["model_api_root"])

    def save(self):
        self.state["updated_at"] = time.time()
        write_json(self.output / "state.json", self.state)
        branch = {"protocol": PROTOCOL, "runs": self.state["runs"],
                  "protocol_sha256": self.protocol["sha256"],
                  "lifetime_request_limit": 100,
                  "max_model_requests": LIMIT * len(self.state["runs"])}
        path = STUDY / BRANCH / "run-state.json"
        if path.exists():
            old = read_json(path)
            if old.get("protocol_sha256") != branch["protocol_sha256"]:
                raise ValueError("Registered branch belongs to another protocol")
            for previous, current in zip(old["runs"], branch["runs"], strict=True):
                allowed_ids = {None, current.get("session_id")}
                if (previous["case"] != current["case"]
                        or previous.get("session_id") not in allowed_ids):
                    raise ValueError("Registered branch/session identity changed")
        write_json(path, branch)

    def halt_check(self):
        if any((self.output / name).exists() for name in ("PAUSE", "STOP")):
            raise RuntimeError("Pilot PAUSE/STOP requested")

    def guard(self):
        self.halt_check()
        if self.protocol["protocol"] != PROTOCOL:
            raise ValueError("Unknown frozen pilot protocol")
        frozen = {key: value for key, value in self.protocol.items() if key != "sha256"}
        protocol_sha = digest(json.dumps(frozen, sort_keys=True, separators=(",", ":")))
        if (self.protocol.get("sha256") != protocol_sha
                or self.state.get("protocol_sha256") != protocol_sha):
            raise ValueError("Frozen protocol/state identity changed")
        saved = self.protocol["cases"]
        if len(saved) != 12 or len(self.state["runs"]) != 12:
            raise ValueError("Frozen twelve-function allocation changed")
        for expected, actual in zip(saved, self.state["runs"], strict=True):
            if any(expected[key] != actual.get(key) for key in expected):
                raise ValueError("Pilot case or source goal changed")
        ledger = self.state["model_request_ledger"]
        selected_ids = {row["case"] for row in saved}
        if (len({entry["key"] for entry in ledger}) != len(ledger)
                or len(ledger) > LIMIT * len(saved)
                or any(sum(item["case"] == row["case"] for item in ledger) > LIMIT
                       for row in self.state["runs"])
                or any(item["case"] not in selected_ids for item in ledger)):
            raise ValueError("Frozen model allocation changed")
        if file_sha(Path(__file__)) != self.protocol["controller_sha256"]:
            raise ValueError("Pilot controller changed after protocol freeze")
        if any(file_sha(ROOT / name) != expected
               for name, expected in self.protocol["gate_sha256"].items()):
            raise ValueError("Frozen qualification implementation changed")
        if implementation_hash() != self.protocol["implementation_sha256"]:
            raise ValueError("Native/prompt implementation changed after protocol freeze")
        if self.api.request("/api/health").get("llm_available") is not True:
            raise RuntimeError("Local model unavailable")
        props = self.model.request("/props")
        if (props.get("model_alias") != self.protocol["model_alias"]
                or props.get("default_generation_settings", {}).get("n_ctx") != 16384
                or props.get("total_slots") != 1):
            raise ValueError("Model alias/context/parallelism changed")

    def doc(self, row):
        doc = self.api.request("/api/sessions/" + row["session_id"])
        if (doc["source_sha256"] != row["source_sha256"]
                or doc.get("verification_profile") != "tsvc151_v1"
                or doc.get("evidence_profile") != "standard"
                or doc.get("max_attempts") != LIMIT or doc.get("mode") != "step"
                or doc.get("success_objective") != "simd_transformation"
                or doc.get("study_seed") is not None or doc.get("search_policy") is not None
                or doc.get("floating_point_policy") not in {"exact", "strict"}
                or doc.get("numerical_contract") is not None):
            raise ValueError("Session source or strict pilot settings changed")
        write_json(self.output / "sessions" / f"{row['case']}.json", doc)
        return doc

    def wait_idle(self, row):
        deadline = time.monotonic() + 1800
        while time.monotonic() < deadline:
            self.halt_check()
            doc = self.doc(row)
            if doc.get("pause_requested") or doc.get("stop_requested"):
                raise RuntimeError("Pilot session paused/stopped by user")
            if not doc.get("active_job"):
                return doc
            row["phase"] = doc.get("stage")
            self.save()
            time.sleep(2)
        raise TimeoutError("Job still active; pending identity retained")

    def post(self, row, endpoint, payload):
        """Persist the whole operation before POST; uncertain retries keep its key."""
        pending = row.get("pending_action")
        operation = {"endpoint": endpoint, "payload": payload}
        if pending and pending != operation:
            raise RuntimeError("Resolve the existing uncertain action before another POST")
        doc = self.doc(row) if row.get("session_id") else None
        if doc and (doc.get("pause_requested") or doc.get("stop_requested")):
            raise RuntimeError("Pilot session paused/stopped by user")
        if endpoint.endswith("/attempts"):
            key = payload["request_key"]
            ledger = self.state["model_request_ledger"]
            if not any(item["key"] == key for item in ledger):
                if doc["query_budget"]["remaining"] <= 0:
                    raise RuntimeError("Shared lifetime/control budget unavailable")
                if (sum(item["case"] == row["case"] for item in ledger) >= LIMIT
                        or len(ledger) >= LIMIT * len(self.state["runs"])):
                    raise RuntimeError("Frozen model allocation exhausted")
                ledger.append({"case": row["case"], "key": key,
                               "target_attempt": len(doc["attempts"]) + 1})
        row["pending_action"] = operation
        self.save()
        answer = self.api.request(endpoint, payload)
        row.pop("pending_action")
        self.save()
        return answer

    def key(self, row, action):
        return "staged-" + digest(PROTOCOL + row["case"] + action)[:48]

    def prepare(self):
        registry_path = STUDY / "experiment-registry.json"
        registry = read_json(registry_path)
        if not (self.output / "registry-before.json").exists():
            write_json(self.output / "registry-before.json", registry)
        self.save()  # The registered branch must exist before sessions spend requests.
        if BRANCH not in registry["directories"]:
            registry["directories"].append(BRANCH)
            write_json(registry_path, registry)
        for row in self.state["runs"]:
            if row.get("session_id"):
                continue
            source = (ROOT / row["source"]).read_text(encoding="utf-8")
            if digest(source) != row["source_sha256"]:
                raise ValueError("Pinned pilot source changed")
            doc = self.post(row, "/api/sessions", {
                "code": source, "max_attempts": LIMIT,
                "request_key": self.key(row, "create"),
                "verification_profile": "tsvc151_v1", "numerical_mode": "strict",
                "generation_strategy": "source_refactor",
                "success_objective": "simd_transformation", "evidence_profile": "standard",
            })
            if doc["attempts"]:
                raise ValueError("Creation must return a fresh pilot session")
            row["session_id"] = doc["id"]
            self.save()

    def gate(self, row, revision, kind):
        """Use the existing isolated public/closed gates; closed data stays local."""
        directory = self.output / "gates" / row["case"]
        directory.mkdir(parents=True, exist_ok=True)
        candidate = directory / (revision["sha256"] + ".cpp")
        if candidate.exists() and file_sha(candidate) != revision["sha256"]:
            raise ValueError("Saved candidate changed")
        candidate.write_bytes(revision["code"].encode())
        output = directory / f"{kind}-{revision['sha256']}.json"
        receipt = output.with_suffix(".receipt.json")
        identity = {
            "source_sha256": row["source_sha256"],
            "candidate_sha256": revision["sha256"],
            "implementation_sha256": self.protocol["implementation_sha256"],
            "gate_sha256": self.protocol["gate_sha256"], "numerical_mode": "strict",
        }
        self.guard()
        if not output.exists() or not receipt.exists():
            module = "public_special_gate" if kind == "public" else "qualify"
            command = ["docker", "compose", "run", "--rm", "--no-deps",
                       "--pull", "never", "-T"]
            for name in ("Backend", "eval", "work"):
                command += ["-v", f"{ROOT / name}:/app/{name}:ro"]
            command += ["-v", f"{self.output}:/app/"
                        + self.output.relative_to(ROOT).as_posix() + ":rw"]
            command += ["--entrypoint", "python", "benchmark-runner", "-B", "-m",
                        "work.tsvc151-20261011." + module, row["source"],
                        candidate.relative_to(ROOT).as_posix(),
                        output.relative_to(ROOT).as_posix()]
            with output.with_suffix(".log").open("wb") as stream:
                subprocess.run(command, cwd=ROOT, stdout=stream, stderr=stream,
                               check=True, timeout=1800)
            write_json(receipt, {**identity, "result_sha256": file_sha(output)})
        elif read_json(receipt) != {**identity, "result_sha256": file_sha(output)}:
            raise ValueError("Cached qualification implementation/contract changed")
        report = read_json(output)
        if (report.get("source_sha256") != row["source_sha256"]
                or report.get("candidate_sha256") != revision["sha256"]
                or type(report.get("passed")) is not bool):
            raise ValueError("Qualification identity/decision mismatch")
        if report.get("numerical_contract") is not None:
            raise ValueError("Relaxed report cannot qualify a strict pilot")
        if kind == "public":
            if report.get("scenarios") != 44 or report.get("configurations") != 4:
                raise ValueError("Public gate layout changed")
        elif report.get("unique_scenarios") != 256:
            raise ValueError("Closed qualification layout changed")
        elif report["passed"] and report.get("cases_per_configuration") != [256] * 4:
            raise ValueError("Closed qualification is incomplete")
        return report, output

    def qualify(self, row, _doc, attempt, revision):
        public, public_path = self.gate(row, revision, "public")
        row["public_check"] = {"passed": public["passed"], "path": str(public_path)}
        if not public["passed"]:
            self.post(row, f"/api/sessions/{row['session_id']}/review", {
                "action": "reject_transformation", "attempt": attempt["number"],
                "revision": revision["number"],
                "note": "Additional PUBLIC independent NaN/Inf/signed-zero checks "
                        "failed. Preserve exact SOURCE operations and memory effects.",
                "request_key": self.key(row, "public-reject-" + revision["sha256"]),
            })
            return False
        closed, closed_path = self.gate(row, revision, "closed")
        row["qualification"] = {"passed": closed["passed"], "path": str(closed_path)}
        # Nothing from the closed report is sent to API/model, even as a retry hint.
        if not closed["passed"]:
            row.update(finished=True, terminal_reason="heldout_qualification_failed")
            return True
        directory = self.output / "gates" / row["case"]
        candidate = directory / (revision["sha256"] + ".cpp")
        proof_path = directory / ("audit-" + revision["sha256"] + ".json")
        command = ["docker", "compose", "run", "--rm", "--no-deps",
                   "--pull", "never", "-T"]
        for name in ("Backend", "eval", "work"):
            command += ["-v", f"{ROOT / name}:/app/{name}:ro"]
        command += ["-v", f"{self.output}:/app/"
                    + self.output.relative_to(ROOT).as_posix() + ":rw",
                    "--entrypoint", "python", "benchmark-runner", "-B", "-m",
                    "eval.tsvc151.audit", row["source"],
                    candidate.relative_to(ROOT).as_posix(),
                    proof_path.relative_to(ROOT).as_posix()]
        with proof_path.with_suffix(".log").open("wb") as stream:
            subprocess.run(command, cwd=ROOT, stdout=stream, stderr=stream,
                           check=True, timeout=300)
        proof = read_json(proof_path)
        if (proof.get("source_sha256") != row["source_sha256"]
                or proof.get("candidate_sha256") != revision["sha256"]):
            raise ValueError("Structural proof identity mismatch")
        row["structural_audit"] = proof
        from Backend.numerical_contract import contract as numerical_contract
        strict_sha = numerical_contract("strict")["sha256"]
        row["terminal_reason"] = (
            "accepted_correctness_and_simd" if (
                proof.get("decision") == "accepted"
                and proof.get("numerical_contract_sha256") == strict_sha)
            else "pending_structural_review"
        )
        row["finished"] = True
        return True

    @staticmethod
    def _finish_on_session_failure(row, doc):
        reason = doc["status"]
        if reason not in {
            "infrastructure_error", "preflight_failed", "error", "interrupted",
            "requires_harness", "baseline_failed",
        }:
            if (doc.get("baseline") or {}).get("validation_passed"):
                return False
            reason = "baseline_failed"
        row.update(finished=True, terminal_reason=reason, error=doc.get("error"))
        return True

    def visit(self, row):
        doc = self.wait_idle(row)
        if self._finish_on_session_failure(row, doc):
            return
        latest = (doc["attempts"] or [None])[-1]
        if latest and latest.get("revisions"):
            revision = latest["revisions"][-1]
            identity = revision["sha256"]
            if latest.get("status") in {"duplicate", "policy_rejected", "rejected"}:
                row["handled_revision"] = identity
            awaiting_review = latest.get("status") == "awaiting_review"
            if identity != row.get("handled_revision") or awaiting_review:
                if digest(revision["code"]) != identity:
                    raise ValueError("Candidate SHA changed")
                if awaiting_review or latest.get("checked_revision") != revision["number"]:
                    self.post(row, f"/api/sessions/{row['session_id']}/review", {
                        "action": "verify", "attempt": latest["number"],
                        "revision": revision["number"],
                        "request_key": self.key(row, "verify-" + identity),
                    })
                    doc = self.wait_idle(row)
                    if self._finish_on_session_failure(row, doc):
                        return
                    latest = doc["attempts"][-1]
                feedback = latest.get("confirmation") or latest.get("feedback") or {}
                simd = feedback.get("simd_transformation_decision") or {}
                row["latest_outcome"] = {
                    "attempt": latest["number"], "status": latest["status"],
                    "validation_passed": feedback.get("validation_passed"),
                    "failure_stage": feedback.get("failure_stage"),
                    "simd_eligible": simd.get("eligible"), "candidate_sha256": identity,
                }
                if (feedback.get("validation_passed") is True
                        and simd.get("eligible") is True):
                    receipt = feedback.get("execution_receipt") or {}
                    if (receipt.get("implementation_sha256") !=
                            self.protocol["implementation_sha256"]
                            or receipt.get("source_sha256") != row["source_sha256"]
                            or receipt.get("candidate_sha256") != identity):
                        raise ValueError("Native receipt does not match this pilot")
                    if self.qualify(row, doc, latest, revision):
                        row["handled_revision"] = identity
                        return
                row["handled_revision"] = identity
                doc = self.doc(row)
        if len(doc["attempts"]) >= LIMIT or doc["query_budget"]["remaining"] <= 0:
            row.update(finished=True, terminal_reason="request_budget_exhausted")
            return
        latest = (doc["attempts"] or [None])[-1]
        if latest and latest.get("status") == "needs_confirmation":
            revision = (latest.get("revisions") or [None])[-1]
            feedback = latest.get("confirmation") or latest.get("feedback") or {}
            simd = feedback.get("simd_transformation_decision") or {}
            if (revision and latest.get("checked_revision") == revision["number"]
                    and feedback.get("validation_passed") is True
                    and simd.get("eligible") is False):
                identity = revision["sha256"]
                if digest(revision["code"]) != identity:
                    raise ValueError("Candidate SHA changed")
                attempt_number, revision_number = latest["number"], revision["number"]
                action = (
                    f"decline-confirmation-{attempt_number}:{revision_number}:{identity}"
                )
                self.post(row, f"/api/sessions/{row['session_id']}/review", {
                    "action": "reject_transformation", "attempt": attempt_number,
                    "revision": revision_number,
                    "note": "Recorded native checks passed, but this candidate does not "
                            "meet the substantive SIMD goal. Retain the preliminary timing "
                            "as evidence without a confirming measurement.",
                    "request_key": self.key(row, action),
                })
                doc = self.wait_idle(row)
                if self._finish_on_session_failure(row, doc):
                    return
                latest = (doc["attempts"] or [None])[-1]
        if latest and latest.get("status") in {"awaiting_review", "needs_confirmation"}:
            raise RuntimeError("Current pilot candidate still awaits review")
        stage = choose_stage(row, doc["attempts"])
        target = len(doc["attempts"]) + 1
        if len(row["stages"]) < target:
            row["stages"].append(stage)
        else:
            stage = row["stages"][target - 1]
        route = stage["route"]
        if doc["generation_strategy"] != route:
            self.post(row, f"/api/sessions/{row['session_id']}/strategy", {
                "generation_strategy": route,
                "request_key": self.key(row, f"route-{target}-{route}"),
            })
        self.guard()
        self.post(row, f"/api/sessions/{row['session_id']}/attempts", {
            "request_key": self.key(row, f"generate-{target}"),
            "note": task_note(row, stage),
        })
        self.wait_idle(row)

    def report(self):
        rows = self.state["runs"]
        result = {
            "protocol": PROTOCOL, "status": self.state.get("status"),
            "functions": len(rows), "maximum_requests": LIMIT * len(rows),
            "reserved_requests": len(self.state["model_request_ledger"]),
            "finished": sum(bool(row.get("finished")) for row in rows),
            "accepted_correctness_and_simd": sum(
                row.get("terminal_reason") == "accepted_correctness_and_simd"
                for row in rows),
            "pending_review": [
                row["case"] for row in rows
                if row.get("terminal_reason") == "pending_structural_review"],
            "confirmed_accelerations": 0,
            "timing_scope": "Public native timings are exploratory, not confirmed speedups",
            "runs": rows,
        }
        write_json(self.output / "report.json", result)
        return result

    def run_locked(self):
        self.guard()
        self.prepare()
        self.state["status"] = "running"
        self.save()
        try:
            while not all(row.get("finished") for row in self.state["runs"]):
                for row in self.state["runs"]:
                    if row.get("finished"):
                        continue
                    self.halt_check()
                    self.state["phase"] = row["case"]
                    self.save()
                    pending = row.get("pending_action")
                    if pending:
                        answer = self.post(row, pending["endpoint"], pending["payload"])
                        if pending["endpoint"] == "/api/sessions":
                            row["session_id"] = answer["id"]
                            self.save()
                    self.visit(row)
                    self.save()
                    print(json.dumps({"case": row["case"],
                                      "stages": len(row["stages"]),
                                      "terminal": row.get("terminal_reason"),
                                      "outcome": row.get("latest_outcome")}), flush=True)
                    self.report()
            self.state["status"] = "finished"
        except Exception as error:
            self.state["status"] = "error"
            self.state["error"] = {"type": type(error).__name__, "message": str(error)}
            raise
        finally:
            self.save()
            self.report()
        return self.report()

    def run(self):
        # Reuse the existing cross-platform single-writer lock, in this pilot only.
        lock = import_module("work.autoveccoder-tsvc2-20261016.controller").writer_lock
        with lock(self.output):
            self.protocol = read_json(self.output / "protocol.json")
            self.state = read_json(self.output / "state.json")
            return self.run_locked()


def freeze(output: Path, inventory: dict, baseline: dict, budgets: dict):
    if (output / "protocol.json").exists():
        raise ValueError("Pilot protocol already exists; resume it instead")
    rows = select_cohort(inventory, baseline, budgets)
    for row in rows:
        for index in range(len(row["goals"])):
            task_note(row, {"goal": index, "repair_depth": 1})
    protocol = {
        "protocol": PROTOCOL, "api_root": "http://127.0.0.1:8002",
        "model_api_root": "http://127.0.0.1:8081", "model_alias": "autoveccoder-8b-q4",
        "implementation_sha256": implementation_hash(),
        "controller_sha256": file_sha(Path(__file__)),
        "gate_sha256": {name: file_sha(ROOT / name) for name in GATE_FILES},
        "baseline_identity_sha256": baseline["identity_sha256"],
        "maximum_requests": LIMIT * len(rows), "per_function_limit": LIMIT,
        "quotas": QUOTAS, "branch": BRANCH, "numerical_mode": "strict",
        "evidence_profile": "standard", "seed": None,
        "sampling_scope": "Record actual generation_parameters on every attempt",
        "scope": "Source-derived development pilot; not an independent test cohort",
        "cases": [{key: row[key] for key in (
            "case", "source", "source_sha256", "tier", "current_adapted_stratum", "goals")}
            for row in rows],
    }
    protocol["sha256"] = digest(json.dumps(protocol, sort_keys=True, separators=(",", ":")))
    write_json(output / "protocol.json", protocol)
    write_json(output / "state.json", {"protocol": PROTOCOL, "status": "prepared",
                                       "protocol_sha256": protocol["sha256"],
                                       "model_request_ledger": [], "runs": rows})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--inventory", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--budgets", type=Path)
    args = parser.parse_args(argv)
    if args.freeze:
        freeze(args.output, read_json(args.inventory), read_json(args.baseline),
               read_json(args.budgets))
    if args.run:
        Pilot(args.output).run()
    elif args.prepare:
        pilot = Pilot(args.output)
        lock = import_module("work.autoveccoder-tsvc2-20261016.controller").writer_lock
        with lock(pilot.output):
            pilot.guard()
            pilot.prepare()
    if not args.freeze and not args.run and not args.prepare:
        parser.error("Select --freeze, --prepare or --run")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
