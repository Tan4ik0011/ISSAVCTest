"""Read-only lifetime request accounting across UI sessions and direct experiments.

No old protocol is imported or changed. Every dispatch reservation spends a call;
unknown token usage remains explicitly unknown. Ambiguous attributable history
quarantines its cases, while unattributed evidence is surfaced for operator review.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from Backend.tsvc_context import ROOT, catalog


def _read(path):
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("Historical JSON artifact must be an object")
    return value


def _identity(value):
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def _json(value):
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _excluded(path, work_root):
    return any(
        part.lower().startswith(("implementation", "snapshot"))
        for part in path.relative_to(work_root).parts[:-1]
    )


def _protocol(path):
    local = path.parent / "protocol.json"
    if local.is_file():
        return _read(local)
    # The original 30-case explain/code batch stored one signed parent protocol.
    # Verify both that manifest and the per-case SQLite binding before attribution.
    parent = path.parents[2] / "protocol.json"
    if path.parent.parent.name != "cases" or not parent.is_file():
        return _read(local)  # Preserve the missing-evidence error.
    protocol = _read(parent)
    if protocol.get("version") != "qwen9b-tsvc2-30-explain-code-v1":
        raise ValueError("Unrecognized parent ledger protocol")
    if protocol.get("sha256") != _identity(
        {key: value for key, value in protocol.items() if key != "sha256"}
    ):
        raise ValueError("Parent batch protocol binding changed")
    selected = [row for row in protocol["cases"] if row["case"] == path.parent.name]
    if len(selected) != 1:
        raise ValueError("Parent batch case attribution missing or duplicated")
    row = selected[0]
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        saved = db.execute("SELECT value FROM identity").fetchall()
    expected = {
        "binding": _identity(
            {"protocol": protocol["sha256"], "source": row["source_sha256"]}
        ),
        "limit": row["max_calls"],
        "version": 1,
    }
    if len(saved) != 1 or _json(saved[0][0]) != expected:
        raise ValueError("Parent batch ledger identity changed")
    return {"case": row["case"], "version": protocol["version"]}


def snapshot(
    ui_rows=None,
    *,
    work_root=None,
    case_ids=None,
    api_url="http://127.0.0.1:8002/api/tsvc151",
):
    """Return net per-case budgets and the evidence used to derive them.

    ``ui_rows`` accepts the /api/tsvc151 document or its cases list. Case IDs
    default to the pinned full catalog, never to the subset present in UI data.
    SQLite databases are opened read-only, including reserved/failed rows.
    """
    if ui_rows is None:
        from eval.tsvc151.checked_plan import http_json

        ui_rows = http_json(api_url)
    if isinstance(ui_rows, dict):
        ui_rows = ui_rows["cases"]
    work_root = Path(work_root or ROOT / "work").resolve()
    case_ids = tuple(
        case_ids if case_ids is not None else (row["id"] for row in catalog()["cases"])
    )
    rows = {row["id"]: row for row in ui_rows}
    sessions = {row["session_id"] for row in ui_rows if row.get("session_id")}
    cases = {}
    for case in case_ids:
        remaining = rows.get(case, {}).get("remaining_requests")
        valid = (
            type(remaining) is int
            and remaining >= 0
            and rows.get(case, {}).get("budget_history_status") == "available"
        )
        cases[case] = {
            "ui_remaining": remaining if valid else None,
            "remaining_requests": remaining if valid else 0,
            "direct_calls": 0,
            "tokens_known": 0,
            "tokens_unknown_calls": 0,
            "tokens_reserved_lower_bound": 0,
            "quarantined": not valid,
            "issues": [] if valid else ["UI remaining request budget missing or invalid"],
        }
    audit = {
        "issues": [],
        "unattributed": [],
        "calls": [],
        "duplicate_calls": 0,
        "excluded": [],
        "policy": "Every reservation spends one request; deduplicate call_id. "
        "Unknown token usage is not zero. UI session calls are already counted.",
    }
    seen = {}

    def infer(path):
        parts = set(re.split(r"[^a-zA-Z0-9]+", str(path.relative_to(work_root))))
        return sorted(parts & cases.keys())

    def issue(path, reason, affected=()):
        affected = [case for case in affected if case in cases] or infer(path)
        entry = {"artifact": str(path), "reason": reason, "cases": affected}
        audit["issues"].append(entry)
        if not affected:
            audit["unattributed"].append(entry)
        for case in affected:
            cases[case]["quarantined"] = True
            cases[case]["issues"].append(reason)

    def add(case, key, path, request, response, status):
        request, response = _json(request), _json(response)
        fingerprint = _identity(request)
        if key in seen:
            previous = seen[key]
            audit["duplicate_calls"] += 1
            if previous["case"] != case or previous["request_sha256"] != fingerprint:
                issue(path, "Historical call identity conflicts", [case, previous["case"]])
                return
            # A copied reserved snapshot may precede the completed source ledger.
            usage = _json(response.get("usage"))
            total = usage.get("total_tokens")
            if type(total) is int and total >= 0 and previous["tokens"] is None:
                cases[case]["tokens_unknown_calls"] -= 1
                cases[case]["tokens_known"] += total
                previous["tokens"] = total
            return
        usage = _json(response.get("usage"))
        total = usage.get("total_tokens")
        known = type(total) is int and total >= 0
        maximum = request.get("max_tokens", request.get("max_completion_tokens"))
        reserved = maximum if type(maximum) is int and maximum >= 0 else 0
        receipt = {
            "case": case,
            "key": key,
            "artifact": str(path),
            "status": status,
            "request_sha256": fingerprint,
            "tokens": total if known else None,
            "reserved_output_tokens": maximum if reserved else None,
            "prompt_tokens": usage.get("prompt_tokens"),
        }
        seen[key] = receipt
        audit["calls"].append(receipt)
        row = cases[case]
        row["direct_calls"] += 1
        row["tokens_known"] += total if known else 0
        row["tokens_unknown_calls"] += int(not known)
        row["tokens_reserved_lower_bound"] += reserved if not known else total

    # Registries keep removed/moved experiment evidence from disappearing silently.
    # Manifest task bindings also identify a missing protocol without guessing case.
    for registry in sorted(work_root.glob("*-history.json")):
        try:
            document = _read(registry)
            entries = document.get(
                "runs", document.get("pilots", document.get("campaigns", []))
            )
            for entry in entries:
                value = entry if isinstance(entry, str) else entry["path"]
                folder = Path(value)
                folder = (folder if folder.is_absolute() else work_root / folder).resolve()
                if not folder.is_relative_to(work_root):
                    issue(registry, "Registered history is outside work directory")
                    continue
                if not folder.is_dir():
                    issue(folder, "Registered historical run is missing")
                    continue
                expected = entry if isinstance(entry, dict) else {}
                protocol_path = folder / "protocol.json"
                if expected.get("protocol_sha256"):
                    if not protocol_path.is_file():
                        issue(folder, "Registered protocol is missing")
                    elif _identity(_read(protocol_path)) != expected["protocol_sha256"]:
                        issue(
                            protocol_path,
                            "Registered protocol binding changed",
                            [_read(protocol_path).get("case")],
                        )
                if protocol_path.is_file() and not (folder / "calls.sqlite3").is_file():
                    issue(
                        folder,
                        "Registered historical call ledger missing",
                        [_read(protocol_path).get("case")],
                    )
                manifests = [
                    p
                    for p in folder.glob("*.json")
                    if p.name
                    in {
                        "campaign.json",
                        "pilot.json",
                        "source-pilot.json",
                        "repair-pilot.json",
                        "catalog-night.json",
                    }
                ]
                for manifest_path in manifests:
                    manifest = _read(manifest_path)
                    tasks = manifest.get("tasks", [])
                    affected = [task.get("case") for task in tasks]
                    if (
                        expected.get("manifest_sha256")
                        and _identity(manifest) != expected["manifest_sha256"]
                    ):
                        issue(
                            manifest_path, "Registered manifest binding changed", affected
                        )
                    for task in tasks:
                        arm = (folder / task.get("directory", "")).resolve()
                        if not arm.is_relative_to(folder):
                            issue(
                                manifest_path,
                                "Historical task path escapes manifest",
                                [task.get("case")],
                            )
                            continue
                        expects_ledger = not (
                            manifest.get("version") == "tsvc-catalog-night-v1"
                            and task.get("calls") == 0
                        )
                        if expects_ledger and not (arm / "calls.sqlite3").is_file():
                            issue(
                                arm,
                                "Historical task call ledger missing",
                                [task.get("case")],
                            )
                        protocol = arm / "protocol.json"
                        if not protocol.is_file():
                            issue(
                                arm, "Historical task protocol missing", [task.get("case")]
                            )
                        elif (
                            task.get("protocol_sha256")
                            and _identity(_read(protocol)) != task["protocol_sha256"]
                        ):
                            issue(
                                protocol,
                                "Historical task protocol binding changed",
                                [task.get("case")],
                            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            issue(registry, "Historical registry unreadable: " + str(exc))

    for path in sorted(work_root.rglob("calls.sqlite3")):
        if _excluded(path, work_root):
            audit["excluded"].append(str(path))
            continue
        protocol = {}
        try:
            protocol = _protocol(path)
            if protocol.get("calibration") or str(protocol.get("case", "")).startswith(
                "calibration"
            ):
                audit["excluded"].append(str(path))
                continue
            if protocol.get("session_id") in sessions:
                audit["excluded"].append(str(path))
                continue
            case = protocol.get("case")
            if case not in cases:
                issue(path, "Ledger case is outside catalog or missing")
                continue
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                ledger_rows = [dict(row) for row in db.execute("SELECT * FROM calls")]
            for row in ledger_rows:
                if not row.get("call_id"):
                    issue(path, "Historical call_id missing", [case])
                    continue
                add(
                    case,
                    "call:" + str(row["call_id"]),
                    path,
                    row.get("request"),
                    row.get("response"),
                    row.get("status", "unknown"),
                )
        except (OSError, ValueError, sqlite3.Error, TypeError) as exc:
            issue(
                path,
                "Historical ledger or protocol unreadable: " + str(exc),
                [protocol.get("case")],
            )

    # These pre-ledger direct requests are not UI sessions; preserve the existing
    # historical collector's explicit attribution rather than guessing from text.
    for path in sorted((work_root / "proof-before-code-20261110").glob("*/*-request.json")):
        if "s271" in cases:
            try:
                request = _read(path)
                if not isinstance(request, dict) or not request.get("messages"):
                    raise ValueError("Invalid historical request")
                add(
                    "s271",
                    "request:" + str(path.resolve()).casefold(),
                    path,
                    request,
                    None,
                    "historical_request",
                )
            except (OSError, ValueError) as exc:
                issue(path, str(exc), ["s271"])
    for row in cases.values():
        row["remaining_requests"] = (
            0 if row["quarantined"] else max(0, row["ui_remaining"] - row["direct_calls"])
        )
    audit["total_direct_calls"] = sum(row["direct_calls"] for row in cases.values())
    audit["quarantined_cases"] = sorted(
        case for case, row in cases.items() if row["quarantined"]
    )
    audit["complete"] = not audit["unattributed"]
    return {"cases": cases, "audit": audit}
