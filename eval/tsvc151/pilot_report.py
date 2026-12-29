"""Read-only TSVC2 pilot snapshots with separate numerical, SIMD and proof results.

Closed qualification data is reduced to bound decisions and hashes. This reporter
does not access the model/API, resume a controller, or confirm timing observations.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from Backend.atomic_json import write_json
from Backend.numerical_contract import contract
from Backend.tsvc_context import ROOT, catalog

VERSION = "tsvc2_pilot_report_v1"


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _digest(value: Any) -> str:
    return _sha(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def _usage(raw: Any) -> dict:
    """Copy recorded token counters, never arbitrary provider response data."""
    if not isinstance(raw, dict):
        return {}
    result = {
        key: raw[key]
        for key in ("prompt_tokens", "completion_tokens", "total_tokens")
        if type(raw.get(key)) is int and raw[key] >= 0
    }
    for name, fields in (
        ("prompt_tokens_details", ("cached_tokens",)),
        ("completion_tokens_details", ("reasoning_tokens",)),
    ):
        detail = raw.get(name)
        if isinstance(detail, dict):
            counters = {
                key: detail[key]
                for key in fields
                if type(detail.get(key)) is int and detail[key] >= 0
            }
            if counters:
                result[name] = counters
    return result


class _Snapshot:
    def __init__(self, directory: Path):
        self.directory = directory
        self.hashes: dict[str, str] = {}

    def read(self, path: Path) -> dict:
        raw = path.read_bytes()
        self.hashes[path.relative_to(self.directory).as_posix()] = _sha(raw)
        return json.loads(raw)


def _protocol_chain(snapshot: _Snapshot, protocol: dict) -> list[dict]:
    """Expose validated amendment references without copying runtime/private data."""
    result = []
    path = "protocol.json"
    current = protocol
    while True:
        revision = current.get("revision", 1)
        if type(revision) is not int or revision < 1:
            raise ValueError("Invalid protocol revision")
        result.append(
            {
                "revision": revision,
                "protocol_sha256": current["sha256"],
                "parent_protocol_sha256": current.get("parent_protocol_sha256"),
                "implementation_sha256": current.get("implementation_sha256"),
                "model_alias": current.get("model_alias", "unknown"),
                "path": path,
                "amendments": sorted(key for key in current if key.endswith("_amendment")),
            }
        )
        parent = current.get("parent_protocol_sha256")
        if not parent:
            return result
        if revision <= 1:
            raise ValueError("Invalid protocol parent revision")
        path = f"revision{revision - 1}/protocol.json"
        archive = snapshot.directory / path
        if not archive.exists():
            result.append(
                {
                    "revision": revision - 1,
                    "protocol_sha256": parent,
                    "path": path,
                    "status": "missing_archive",
                }
            )
            return result
        previous = snapshot.read(archive)
        digest = _digest({key: value for key, value in previous.items() if key != "sha256"})
        if (
            previous.get("sha256") != parent
            or digest != parent
            or previous.get("revision", 1) != revision - 1
        ):
            raise ValueError("Protocol amendment parent hash changed")
        current = previous


def _binding(document: dict, source_sha: str, candidate_sha: str) -> None:
    if (
        document.get("source_sha256") != source_sha
        or document.get("candidate_sha256") != candidate_sha
    ):
        raise ValueError("Source/candidate identity mismatch in saved evidence")


def _gate(
    snapshot: _Snapshot, case: dict, candidate: str, kind: str, protocol: dict
) -> dict:
    path = snapshot.directory / "gates" / case["case"] / f"{kind}-{candidate}.json"
    if not path.exists():
        return {"status": "not_run", "passed": None}
    report = snapshot.read(path)
    _binding(report, case["source_sha256"], candidate)
    if (
        type(report.get("passed")) is not bool
        or report.get("numerical_contract") is not None
    ):
        raise ValueError("Gate decision/strict contract changed")
    if kind == "public":
        if report.get("scenarios") != 44 or report.get("configurations") != 4:
            raise ValueError("Public gate layout changed")
    elif (
        report.get("unique_scenarios") != 256
        or report["passed"]
        and report.get("cases_per_configuration") != [256] * 4
    ):
        raise ValueError("Closed gate layout changed")
    result = {
        "status": "pending_receipt",
        "passed": None,
        "report_sha256": snapshot.hashes[path.relative_to(snapshot.directory).as_posix()],
    }
    receipt_path = path.with_suffix(".receipt.json")
    if not receipt_path.exists():
        return result
    receipt = snapshot.read(receipt_path)
    expected = {
        "source_sha256": case["source_sha256"],
        "candidate_sha256": candidate,
        "implementation_sha256": protocol["implementation_sha256"],
        "gate_sha256": protocol["gate_sha256"],
        "numerical_mode": "strict",
        "result_sha256": result["report_sha256"],
    }
    if receipt != expected:
        raise ValueError("Gate receipt hash/implementation identity changed")
    return {
        **result,
        "status": "passed" if report["passed"] else "failed",
        "passed": report["passed"],
    }


def _automatic_proof(snapshot: _Snapshot, case: dict, candidate: str) -> dict:
    path = snapshot.directory / "gates" / case["case"] / f"audit-{candidate}.json"
    if not path.exists():
        return {"status": "not_run", "decision": None}
    report = snapshot.read(path)
    _binding(report, case["source_sha256"], candidate)
    strict = report.get("numerical_contract_sha256") == contract("strict")["sha256"]
    decision = report.get("decision")
    status = (
        "accepted"
        if decision == "accepted" and strict
        else "rejected"
        if decision == "rejected"
        else "pending_review"
    )
    return {
        "decision": decision,
        "strict_contract_bound": strict,
        "status": status,
        "report_sha256": snapshot.hashes[path.relative_to(snapshot.directory).as_posix()],
    }


def _proof(snapshot: _Snapshot, case: dict, candidate: str, protocol: dict) -> dict:
    automatic = _automatic_proof(snapshot, case, candidate)
    path = (
        snapshot.directory / "gates" / case["case"] / f"independent-review-{candidate}.json"
    )
    if not path.exists():
        return automatic
    report = snapshot.read(path)
    _binding(report, case["source_sha256"], candidate)
    strict_sha = contract("strict")["sha256"]
    if (
        report.get("implementation_sha256") != protocol["implementation_sha256"]
        or report.get("numerical_contract_sha256") != strict_sha
    ):
        raise ValueError(
            "Independent review implementation/strict contract identity changed"
        )
    if (
        report.get("policy") != "independent_tsvc_review_v1"
        or report.get("uses_private_inputs") is not False
    ):
        raise ValueError("Independent review requires the public-source review contract")
    decisions = [
        report.get(name)
        for name in (
            "decision",
            "semantic_correctness",
            "substantive_transformation",
        )
    ]
    status = (
        "accepted"
        if all(value == "accepted" for value in decisions)
        else "rejected"
        if "rejected" in decisions
        else "pending_review"
    )
    return {
        "review_source": "independent",
        "decision": report.get("decision"),
        "semantic_correctness": report.get("semantic_correctness"),
        "substantive_transformation": report.get("substantive_transformation"),
        "strict_contract_bound": True,
        "status": status,
        "report_sha256": snapshot.hashes[path.relative_to(snapshot.directory).as_posix()],
        "automatic_audit": automatic,
    }


def _timings(feedback: dict) -> list[dict]:
    result = []
    fields = (
        "speedup",
        "speedup_ci_low",
        "speedup_ci_high",
        "sample_count",
        "original",
        "optimized",
    )
    for row in feedback.get("results", []):
        if (
            row.get("valid") is not True
            or row.get("timing_protocol") == "not_measured"
            or not isinstance(row.get("sample_count"), int)
            or row["sample_count"] <= 0
        ):
            continue
        values = {
            key: row[key]
            for key in fields
            if isinstance(row.get(key), (int, float))
            and not isinstance(row[key], bool)
            and math.isfinite(row[key])
        }
        if "speedup" in values:
            result.append(
                {
                    "config": row.get("config"),
                    "qualification": "preliminary",
                    "timing_protocol": row.get("timing_protocol"),
                    **values,
                }
            )
    return result


def _attempt(
    snapshot: _Snapshot, case: dict, attempt: dict, protocol: dict, stage: dict
) -> dict:
    revisions = attempt.get("revisions") or []
    for revision in revisions:
        if _sha(revision["code"].encode()) != revision["sha256"]:
            raise ValueError("Saved candidate source hash changed")
    revision = revisions[-1] if revisions else None
    candidate = revision["sha256"] if revision else None
    checked = bool(revision and attempt.get("checked_revision") == revision["number"])
    feedback = (
        (attempt.get("confirmation") or attempt.get("feedback") or {}) if checked else {}
    )
    receipt = feedback.get("execution_receipt") or {}
    if receipt:
        _binding(receipt, case["source_sha256"], candidate)
        if receipt.get("implementation_sha256") != protocol["implementation_sha256"]:
            raise ValueError("Native receipt implementation identity changed")
    native_failure = feedback.get("execution_failure") or {}
    failure_kind = native_failure.get("kind")
    memory_failure = failure_kind == "out_of_bounds" or native_failure.get(
        "memory_action"
    ) in {
        "read",
        "write",
    }
    public = {"status": "not_run", "passed": None}
    closed = {"status": "not_run", "passed": None}
    proof = {"status": "not_run", "decision": None}
    if candidate:
        candidate_path = snapshot.directory / "gates" / case["case"] / (candidate + ".cpp")
        if candidate_path.exists() and _sha(candidate_path.read_bytes()) != candidate:
            raise ValueError("Saved gate candidate hash changed")
        public = _gate(snapshot, case, candidate, "public", protocol)
        closed = _gate(snapshot, case, candidate, "closed", protocol)
        proof = _proof(snapshot, case, candidate, protocol)
    simd = (feedback.get("simd_transformation_decision") or {}).get("eligible")
    accepted = bool(
        feedback.get("validation_passed") is True
        and simd is True
        and receipt
        and public["status"] == closed["status"] == "passed"
        and proof["status"] == "accepted"
    )
    number = attempt["number"]
    goal_index = stage.get("goal")
    goals = case.get("goals") or []
    goal = (
        goals[goal_index]["id"]
        if type(goal_index) is int and 0 <= goal_index < len(goals)
        else None
    )
    return {
        "number": number,
        "status": attempt.get("status", "unknown"),
        "model": attempt.get("model") or "unknown",
        "cpp_transport": (
            attempt.get("cpp_transport") or attempt.get("output_format") or "unknown"
        ),
        "finish_reason": attempt.get("finish_reason") or "unknown",
        "usage": _usage(attempt.get("usage")),
        "response_received": attempt.get("raw_response") is not None,
        "route": stage.get("route") or (attempt.get("generation_plan") or {}).get("route"),
        "goal": goal,
        "candidate_sha256": candidate,
        "checked_current_revision": checked,
        "native_receipt_bound": bool(receipt),
        "validation_passed": feedback.get("validation_passed"),
        "simd_eligible": simd,
        "failure_stage": feedback.get("failure_stage"),
        "native_failure_kind": failure_kind,
        "sanitizer": native_failure.get("tool"),
        "memory_failure": memory_failure,
        "public_specials": public,
        "closed_qualification": closed,
        "structural_review": proof,
        "accepted_correctness_and_simd": accepted,
        "preliminary_timings": _timings(feedback),
    }


def _by_model(rows: list[dict]) -> dict:
    result = {}
    models = sorted({attempt["model"] for row in rows for attempt in row["attempts"]})
    for model in models:
        attempts = [
            attempt
            for row in rows
            for attempt in row["attempts"]
            if attempt["model"] == model
        ]
        result[model] = {
            "actual_attempts": len(attempts),
            "responses_received": sum(a["response_received"] for a in attempts),
            "attempts_without_response": sum(not a["response_received"] for a in attempts),
            "attempt_statuses": dict(Counter(a["status"] for a in attempts)),
            "finish_reasons": dict(Counter(a["finish_reason"] for a in attempts)),
            "cpp_transports": dict(Counter(a["cpp_transport"] for a in attempts)),
            "usage_recorded_attempts": sum(bool(a["usage"]) for a in attempts),
            "usage_tokens": {
                key: sum(a["usage"].get(key, 0) for a in attempts)
                for key in ("prompt_tokens", "completion_tokens", "total_tokens")
            },
            "usage_observations": {
                key: sum(key in a["usage"] for a in attempts)
                for key in ("prompt_tokens", "completion_tokens", "total_tokens")
            },
            "native_correct_attempts": sum(
                a["validation_passed"] is True for a in attempts
            ),
            "simd_eligible_attempts": sum(a["simd_eligible"] is True for a in attempts),
            "accepted_functions": sum(
                any(
                    a["model"] == model and a["accepted_correctness_and_simd"]
                    for a in row["attempts"]
                )
                for row in rows
            ),
        }
    return result


def build_summary(input_dir: Path) -> dict:
    """Read one set of atomic snapshots; live cases stay visibly incomplete."""
    directory = Path(input_dir).resolve()
    snapshot = _Snapshot(directory)
    protocol = snapshot.read(directory / "protocol.json")
    expected_sha = _digest(
        {key: value for key, value in protocol.items() if key != "sha256"}
    )
    if protocol.get("sha256") != expected_sha or protocol.get("numerical_mode") != "strict":
        raise ValueError("Pilot protocol hash/strict mode changed")
    amendment_chain = _protocol_chain(snapshot, protocol)
    state = snapshot.read(directory / "state.json")
    if state.get("protocol_sha256") != protocol["sha256"]:
        raise ValueError("Pilot state/protocol identity mismatch")
    baseline = snapshot.read(directory / "baseline/report.json")
    if baseline.get("identity_sha256") != protocol.get(
        "baseline_identity_sha256"
    ) or baseline.get("identity_sha256") != _digest(baseline.get("identity")):
        raise ValueError("Fresh baseline identity changed")
    canonical = {case["id"]: case for case in catalog()["cases"]}
    specs = protocol["cases"]
    if len(specs) != len({case["case"] for case in specs}):
        raise ValueError("Duplicate pilot function identity")
    runs = {run["case"]: run for run in state.get("runs", [])}
    compiled = {row["case_id"]: row for row in baseline["cases"]}
    rows = []
    incomplete = False
    for case in specs:
        name = case["case"]
        original = canonical.get(name)
        if (
            not original
            or original["source"] != case["source"]
            or original["source_sha256"] != case["source_sha256"]
        ):
            raise ValueError("Pilot source/catalog identity changed")
        source = (ROOT / case["source"]).read_text(encoding="utf-8")
        if _sha(source.encode()) != case["source_sha256"]:
            raise ValueError("Pinned TSVC2 source hash changed")
        if compiled.get(name, {}).get("source_sha256") != case["source_sha256"]:
            raise ValueError("Pilot source/fresh baseline identity changed")
        run = runs.get(name, {})
        if run.get("source_sha256", case["source_sha256"]) != case["source_sha256"]:
            raise ValueError("Pilot source/state identity changed")
        path = directory / "sessions" / (name + ".json")
        doc = snapshot.read(path) if path.exists() else {}
        if doc and (
            doc.get("source_sha256") != case["source_sha256"]
            or _sha(doc.get("source", "").encode()) != case["source_sha256"]
            or doc.get("id") != run.get("session_id")
        ):
            raise ValueError("Session source/session identity changed")
        attempts = []
        stages = run.get("stages") or []
        numbers = [attempt["number"] for attempt in doc.get("attempts", [])]
        if numbers != list(range(1, len(numbers) + 1)):
            raise ValueError("Session attempt numbering is incomplete")
        for attempt in doc.get("attempts", []):
            index = attempt["number"] - 1
            stage = stages[index] if index < len(stages) else {}
            attempts.append(_attempt(snapshot, case, attempt, protocol, stage))
        accepted = [
            attempt for attempt in attempts if attempt["accepted_correctness_and_simd"]
        ]
        missing = not doc or not run
        incomplete |= missing or bool(doc.get("active_job"))
        rows.append(
            {
                "case_id": name,
                "source_sha256": case["source_sha256"],
                "tier": case.get("tier"),
                "fresh_compiler_stratum": compiled[name].get("current_adapted_stratum"),
                "session_status": doc.get("status", "missing"),
                "controller_finished": run.get("finished") is True,
                "terminal_reason": run.get("terminal_reason"),
                "attempts": attempts,
                "accepted_candidate": (
                    {
                        "attempt": accepted[-1]["number"],
                        "candidate_sha256": accepted[-1]["candidate_sha256"],
                    }
                    if accepted
                    else None
                ),
            }
        )
    attempts = [attempt for row in rows for attempt in row["attempts"]]
    attempted = sum(bool(row["attempts"]) for row in rows)
    ledger = state.get("model_request_ledger") or []
    actual_keys = {
        (row["case_id"], attempt["number"]) for row in rows for attempt in row["attempts"]
    }

    def native_correct(row):
        return any(a["validation_passed"] is True for a in row["attempts"])

    summary = {
        "actual_attempts": len(attempts),
        "responses_received": sum(a["response_received"] for a in attempts),
        "ledger_reservations": len(ledger),
        "reserved_without_attempt": sum(
            (item["case"], item["target_attempt"]) not in actual_keys for item in ledger
        ),
        "attempts_without_response": sum(not a["response_received"] for a in attempts),
        "maximum_requests": protocol["maximum_requests"],
        "attempt_statuses": dict(Counter(a["status"] for a in attempts)),
        "preflight_failed_functions": sum(
            row["session_status"] == "preflight_failed" for row in rows
        ),
        "native_correct_attempts": sum(a["validation_passed"] is True for a in attempts),
        "native_correct_functions": sum(native_correct(row) for row in rows),
        "final_native_correct_functions": sum(
            bool(row["attempts"]) and row["attempts"][-1]["validation_passed"] is True
            for row in rows
        ),
        "correctness_failure_attempts": sum(
            a["validation_passed"] is False for a in attempts
        ),
        "memory_failure_attempts": sum(a["memory_failure"] for a in attempts),
        "failure_stages": dict(
            Counter(a["failure_stage"] for a in attempts if a["failure_stage"])
        ),
        "simd_eligible_functions": sum(
            any(a["simd_eligible"] is True for a in row["attempts"]) for row in rows
        ),
        "public_specials_passed_functions": sum(
            any(a["public_specials"]["status"] == "passed" for a in row["attempts"])
            for row in rows
        ),
        "closed_qualification_passed_functions": sum(
            any(a["closed_qualification"]["status"] == "passed" for a in row["attempts"])
            for row in rows
        ),
        "structurally_accepted_functions": sum(
            any(a["structural_review"]["status"] == "accepted" for a in row["attempts"])
            for row in rows
        ),
        "accepted_correctness_and_simd": sum(
            row["accepted_candidate"] is not None for row in rows
        ),
        "confirmed_accelerations": 0,
        "by_model": _by_model(rows),
    }
    incomplete |= state.get("status") != "finished"
    return {
        "version": VERSION,
        "protocol": protocol.get("protocol"),
        "status": state.get("status", "unknown"),
        "incomplete_snapshot": incomplete,
        "denominators": {
            "all_functions": len(canonical),
            "pilot_functions": len(rows),
            "attempted_functions": attempted,
        },
        "baseline": {
            "identity_sha256": baseline["identity_sha256"],
            "functions": len(compiled),
            "statuses": dict(Counter(row["status"] for row in compiled.values())),
            "current_adapted_strata": dict(
                Counter(
                    row.get("current_adapted_stratum", "unresolved")
                    for row in compiled.values()
                    if row["status"] == "complete"
                )
            ),
            "flags": baseline["identity"].get("flags"),
        },
        "summary": summary,
        "cases": rows,
        "provenance": {
            "protocol_sha256": protocol["sha256"],
            "protocol_revision": protocol.get("revision", 1),
            "parent_protocol_sha256": protocol.get("parent_protocol_sha256"),
            "amendment_chain": amendment_chain,
            "implementation_sha256": protocol["implementation_sha256"],
            "input_file_sha256": snapshot.hashes,
            "reporter_sha256": _sha(Path(__file__).read_bytes()),
        },
        "limitations": [
            "Source-derived development pilot, not an independent test cohort.",
            "Live session/state files are individual atomic snapshots, "
            "not one database transaction.",
            "Attempt records, controller reservations and received model responses "
            "are separate counts.",
            "Native correctness, public specials, closed qualification "
            "and structural proof are separate.",
            "Timings are preliminary; this protocol has no formal speedup confirmations.",
            "Closed inputs, native logs and model prose are omitted "
            "from every generated report.",
            "Model amendments preserve earlier costs; per-model counts are separate "
            "and are not one homogeneous model experiment.",
        ],
    }


def _markdown(report: dict) -> str:
    counts = report["summary"]
    denominator = report["denominators"]
    lines = [
        "# TSVC2: результаты пилота",
        "",
        f"Статус: **{report['status']}**. "
        + (
            "Снимок неполный; пилот ещё не завершён."
            if report["incomplete_snapshot"]
            else "Все функции пилота завершены."
        ),
        "",
        f"Датасет: {denominator['all_functions']} функций; пилот: "
        f"{denominator['pilot_functions']}; с попытками: "
        f"{denominator['attempted_functions']}.",
        f"Свежий baseline: {report['baseline']['functions']} функций, "
        f"группы {report['baseline']['current_adapted_strata']}.",
        "",
        f"Записано попыток: {counts['actual_attempts']}; ответов модели: "
        f"{counts['responses_received']}; резервов контроллера: "
        f"{counts['ledger_reservations']}; "
        f"резервов без попытки: {counts['reserved_without_attempt']}.",
        f"Статусы попыток: {counts['attempt_statuses']}. "
        f"Отказы preflight на {counts['preflight_failed_functions']} функциях. "
        f"Сборку или native-проверки не прошли {counts['correctness_failure_attempts']} "
        f"кандидатов. Этапы отказа {counts['failure_stages']}. "
        f"Ошибок памяти {counts['memory_failure_attempts']}.",
        "",
        f"Прошли native correctness: {counts['native_correct_functions']} функций; "
        f"public specials: {counts['public_specials_passed_functions']}; "
        f"closed qualification: {counts['closed_qualification_passed_functions']}; "
        f"structural review: {counts['structurally_accepted_functions']}.",
        f"Принято по корректности и SIMD: {counts['accepted_correctness_and_simd']}. "
        "**Формально подтверждённых ускорений: 0.** Времена и доверительные интервалы "
        "остаются предварительными наблюдениями.",
        "",
        "## Модели",
        "",
        "Смена модели сохраняет все прежние попытки в общем бюджете. "
        "Затраты и результаты разных моделей показаны отдельно; "
        "суммы токенов включают только записанные счётчики usage.",
        "",
        "| Модель | Попытки | Ответы | Output tokens | Native correct | Принято |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for model, group in counts["by_model"].items():
        lines.append(
            f"| {model} | {group['actual_attempts']} | "
            f"{group['responses_received']} | "
            f"{group['usage_tokens']['completion_tokens']} | "
            f"{group['native_correct_attempts']} | {group['accepted_functions']} |"
        )
    lines += [
        "",
        "| Функция | Группа | Попытки | Финальный статус | Принятый SHA |",
        "|---|---|---:|---|---|",
    ]
    for row in report["cases"]:
        accepted = row["accepted_candidate"]
        final = row["attempts"][-1]["status"] if row["attempts"] else row["session_status"]
        lines.append(
            f"| {row['case_id']} | {row['tier']} | {len(row['attempts'])} | "
            f"{final} | {accepted['candidate_sha256'] if accepted else '—'} |"
        )
    for row in report["cases"]:
        lines += ["", f"## {row['case_id']}", ""]
        if not row["attempts"]:
            lines.append("Записанных попыток пока нет.")
        for attempt in row["attempts"]:
            lines.append(
                f"- Попытка {attempt['number']}: {attempt['status']}; "
                f"model={attempt['model']}, transport={attempt['cpp_transport']}, "
                f"finish={attempt['finish_reason']}, usage={attempt['usage']}; "
                f"route={attempt['route']}, goal={attempt['goal']}; "
                f"correctness={attempt['validation_passed']}, "
                f"SIMD={attempt['simd_eligible']}; "
                f"failure={attempt['failure_stage']}; public="
                f"{attempt['public_specials']['status']}, closed="
                f"{attempt['closed_qualification']['status']}, structural="
                f"{attempt['structural_review']['status']}; "
                f"SHA={attempt['candidate_sha256']}."
            )
            review = attempt["structural_review"]
            if review.get("review_source") == "independent":
                lines.append(
                    f"  Независимое ревью: semantic={review['semantic_correctness']}; "
                    f"substantive SIMD={review['substantive_transformation']}; "
                    f"итог={review['status']}."
                )
            for timing in attempt["preliminary_timings"]:
                lines.append(
                    f"  Предварительный замер {timing['config']}: {timing['speedup']}x, "
                    f"CI=[{timing.get('speedup_ci_low')}, "
                    f"{timing.get('speedup_ci_high')}], "
                    f"samples={timing.get('sample_count')}."
                )
    lines += [
        "",
        "## Воспроизводимость",
        "",
        f"Protocol SHA-256: `{report['provenance']['protocol_sha256']}`.",
        f"Ревизия протокола: {report['provenance']['protocol_revision']}; "
        f"parent SHA-256: `{report['provenance']['parent_protocol_sha256']}`.",
        f"Baseline identity: `{report['baseline']['identity_sha256']}`.",
        f"Implementation SHA-256: `{report['provenance']['implementation_sha256']}`.",
        "Полные хеши входных файлов и все попытки сохранены в summary.json. "
        "Закрытые входы и логи в отчёт не копируются.",
        "",
    ]
    for amendment in report["provenance"]["amendment_chain"]:
        lines.append(
            f"- Ревизия {amendment['revision']}: "
            f"`{amendment['protocol_sha256']}`, `{amendment['path']}`."
        )
    return "\n".join(lines)


def _write_text(path: Path, content: str) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        os.replace(temporary, path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def write_report(input_dir: Path, output_dir: Path) -> dict:
    input_dir, output_dir = Path(input_dir).resolve(), Path(output_dir).resolve()
    protected = [
        input_dir,
        *(input_dir / name for name in ("sessions", "gates", "baseline")),
    ]
    if output_dir == input_dir or any(
        output_dir == path or path in output_dir.parents for path in protected[1:]
    ):
        raise ValueError("Choose a separate report directory outside controller artifacts")
    report = build_summary(input_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / "summary.json", report)
    _write_text(output_dir / "RESULTS.md", _markdown(report))
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(
        (
            "case",
            "tier",
            "fresh_baseline",
            "attempts",
            "session_status",
            "terminal_reason",
            "accepted_attempt",
            "accepted_candidate_sha256",
        )
    )
    for row in report["cases"]:
        accepted = row["accepted_candidate"] or {}
        writer.writerow(
            (
                row["case_id"],
                row["tier"],
                row["fresh_compiler_stratum"],
                len(row["attempts"]),
                row["session_status"],
                row["terminal_reason"],
                accepted.get("attempt"),
                accepted.get("candidate_sha256"),
            )
        )
    _write_text(output_dir / "cases.csv", stream.getvalue())
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = write_report(args.input, args.output)
    except (ValueError, OSError, KeyError) as error:
        print(json.dumps({"error": str(error)}), flush=True)
        return 1
    print(json.dumps({"status": report["status"], **report["summary"]}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
