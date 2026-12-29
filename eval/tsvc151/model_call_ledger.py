"""Durable, per-call budget for the opt-in checked-plan CLI, not session history."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


class CallLedger:
    def __init__(self, path: Path, *, binding: str, limit: int = 2):
        if type(limit) is not int or limit < 1:
            raise ValueError("Invalid call limit")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.limit = limit
        with self._transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS identity (value TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS calls (
                call_id TEXT PRIMARY KEY, stage TEXT NOT NULL UNIQUE,
                request TEXT NOT NULL, status TEXT NOT NULL,
                response TEXT, error TEXT, seconds REAL, created_at REAL NOT NULL)""")
            identity = _json({"binding": binding, "limit": limit, "version": 1})
            saved = db.execute("SELECT value FROM identity").fetchone()
            if saved is None:
                db.execute("INSERT INTO identity VALUES (?)", (identity,))
            elif saved[0] != identity:
                raise ValueError("Ledger identity or budget differs from frozen run")

    @contextmanager
    def _transaction(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def reserve(self, stage, payload):
        request = _json(payload)
        with self._transaction() as db:
            if db.execute("SELECT 1 FROM calls WHERE stage=?", (stage,)).fetchone():
                raise ValueError("Stage already reserved; do not reissue uncertain calls")
            if db.execute("SELECT COUNT(*) FROM calls").fetchone()[0] >= self.limit:
                raise ValueError("Model request budget exhausted")
            call_id = uuid.uuid4().hex
            db.execute("INSERT INTO calls VALUES (?,?,?,'reserved',NULL,NULL,NULL,?)",
                       (call_id, stage, request, time.time()))
            return call_id

    def finish(self, call_id, *, status, response=None, error=None, seconds=None):
        if status not in {"success", "failure", "uncertain"}:
            raise ValueError("Invalid call status")
        if status == "success" and not isinstance(response, dict):
            raise ValueError("Successful response must be a JSON object")
        encoded = _json(response) if response is not None else None
        with self._transaction() as db:
            changed = db.execute(
                "UPDATE calls SET status=?,response=?,error=?,seconds=? "
                "WHERE call_id=? AND status='reserved'",
                (status, encoded, error, seconds, call_id),
            ).rowcount
            if changed != 1:
                raise ValueError("Unknown or already terminal model call")

    def success(self, stage, payload):
        with self._transaction() as db:
            row = db.execute("SELECT * FROM calls WHERE stage=?", (stage,)).fetchone()
            if row is None:
                return None
            if row["request"] != _json(payload):
                raise ValueError("Saved model call uses a different payload")
            if row["status"] != "success":
                raise ValueError("Call already reserved or failed; audit before retry")
            return json.loads(row["response"])

    def rows(self):
        with self._transaction() as db:
            return [
                {**dict(row), "request": json.loads(row["request"]),
                 "response": json.loads(row["response"]) if row["response"] else None}
                for row in db.execute("SELECT * FROM calls ORDER BY created_at,call_id")
            ]
