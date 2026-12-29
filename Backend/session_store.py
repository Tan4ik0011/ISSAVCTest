"""Transactional local sessions and durable single-session jobs."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Callable


class SessionConflict(ValueError):
    pass


class SessionNotFound(KeyError):
    pass


def encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


class SessionStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, document TEXT NOT NULL, updated REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
                    created REAL NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS events_session ON events(session_id,id);
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, session_id TEXT NOT NULL, kind TEXT NOT NULL,
                    payload TEXT NOT NULL, state TEXT NOT NULL, owner TEXT, lease REAL,
                    created REAL NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS one_active_job ON jobs(session_id)
                    WHERE state IN ('queued','running');
                CREATE TABLE IF NOT EXISTS requests (
                    session_id TEXT NOT NULL, request_key TEXT NOT NULL,
                    fingerprint TEXT NOT NULL, job_id TEXT NOT NULL,
                    PRIMARY KEY(session_id,request_key)
                );
                CREATE TABLE IF NOT EXISTS create_requests (
                    request_key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, session_id TEXT NOT NULL
                );
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=15000")
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _load(db, session_id):
        row = db.execute("SELECT document FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row is None:
            raise SessionNotFound(session_id)
        return json.loads(row[0])

    @staticmethod
    def _save(db, doc, kind, detail):
        doc["revision"] += 1
        doc["updated_at"] = time.time()
        db.execute("UPDATE sessions SET document=?,updated=? WHERE id=?",
                   (encode(doc), doc["updated_at"], doc["id"]))
        db.execute("INSERT INTO events(session_id,created,kind,detail) VALUES(?,?,?,?)",
                   (doc["id"], doc["updated_at"], kind, encode(detail)))

    def create(self, source, max_attempts=20, request_key=None, *, evidence_profile="standard", study_seed=None,
               success_objective="confirmed_acceleration", verification_profile="standard", generation_strategy="hybrid",numerical_contract=None,
               search_policy=None, family_scheduler=None):
        if search_policy is not None and (
            search_policy != "contract_family_routes_v1" or generation_strategy != "adaptive_hybrid"
        ):
            raise SessionConflict("Семейная политика требует adaptive_hybrid и известной версии.")
        if family_scheduler is not None and (search_policy != "contract_family_routes_v1" or
                family_scheduler not in {"public_cost_ucb", "public_ucb", "balanced"}):
            raise SessionConflict("Планировщик требует известной семейной политики.")
        now = time.time()
        doc = {
            "id": uuid.uuid4().hex, "source": source,
            "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
            "created_at": now, "updated_at": now, "revision": 0,
            "status": "analyzing", "mode": "step", "max_attempts": max_attempts,
            "active_job": None, "stop_requested": False, "pause_requested": False,
            "analysis": None, "evidence": None, "baseline": None,
            "attempts": [], "best": None, "best_correct": None, "error": None, "selected_loop": None,
            "success_objective": success_objective,
            "verification_profile": verification_profile,
            "generation_strategy": generation_strategy,
            "floating_point_policy": "exact", "target": "avx2",
            "evidence_profile": evidence_profile, "study_seed": study_seed,
            "generation_policy": {"version": "bounded_restart_v2", "max_restarts": max_attempts - 1},
        }
        if numerical_contract:
            from .numerical_contract import validate
            validate(numerical_contract)
            doc.update(numerical_contract=numerical_contract,floating_point_policy=numerical_contract['mode'])
        if search_policy is not None:
            doc["search_policy"] = search_policy
        if family_scheduler is not None:
            doc["family_scheduler"] = family_scheduler
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            creation = {"source": source, "max_attempts": max_attempts}
            creation["generation_strategy"] = generation_strategy
            if search_policy is not None:
                creation["search_policy"] = search_policy
            if family_scheduler is not None:
                creation["family_scheduler"] = family_scheduler
            if numerical_contract:creation['numerical_contract']=numerical_contract
            if success_objective != "confirmed_acceleration":
                creation["success_objective"] = success_objective
            if verification_profile != "standard":
                creation["verification_profile"] = verification_profile
            if evidence_profile != "standard" or study_seed is not None:
                creation.update(evidence_profile=evidence_profile, study_seed=study_seed)
            fingerprint = hashlib.sha256(encode(creation).encode()).hexdigest()
            if request_key:
                old = db.execute("SELECT fingerprint,session_id FROM create_requests WHERE request_key=?", (request_key,)).fetchone()
                if old:
                    if old["fingerprint"] != fingerprint:
                        raise SessionConflict("Ключ создания уже использован с другим исходником или лимитом.")
                    return self._load(db, old["session_id"])
            db.execute("INSERT INTO sessions VALUES(?,?,?)", (doc["id"], encode(doc), now))
            if request_key:
                db.execute("INSERT INTO create_requests VALUES(?,?,?)", (request_key, fingerprint, doc["id"]))
            job_id = uuid.uuid4().hex
            db.execute("INSERT INTO jobs(id,session_id,kind,payload,state,created) VALUES(?,?,?,?,?,?)",
                       (job_id, doc["id"], "analyze", "{}", "queued", now))
            doc["active_job"] = job_id
            self._save(db, doc, "session_created", {"status": "analyzing"})
        return doc

    def get(self, session_id):
        with self.connection() as db:
            return self._load(db, session_id)

    def list_recent(self):
        with self.connection() as db:
            rows = db.execute("SELECT document FROM sessions ORDER BY updated DESC LIMIT 50").fetchall()
            documents = [json.loads(row[0]) for row in rows]
            return [{"id": doc["id"], "status": doc["status"], "updated_at": doc["updated_at"],
                     "attempt_count": len(doc["attempts"]), "max_attempts": doc["max_attempts"]} for doc in documents]

    def mutate(self, session_id: str, change: Callable, kind="state", detail=None):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            doc = self._load(db, session_id)
            change(doc)
            self._save(db, doc, kind, detail or {})
            return doc

    def enqueue(self, session_id, kind, payload, request_key, change):
        fingerprint = hashlib.sha256(encode({"kind": kind, "payload": payload}).encode()).hexdigest()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            doc = self._load(db, session_id)
            old = db.execute("SELECT fingerprint FROM requests WHERE session_id=? AND request_key=?",
                             (session_id, request_key)).fetchone()
            if old:
                if old[0] != fingerprint:
                    raise SessionConflict("Ключ запроса уже использован для другого действия.")
                return doc

            if doc["active_job"]:
                raise SessionConflict("В сессии уже выполняется действие.")
            change(doc)
            job_id = uuid.uuid4().hex
            doc["active_job"] = job_id
            db.execute("INSERT INTO jobs(id,session_id,kind,payload,state,created) VALUES(?,?,?,?,?,?)",
                       (job_id, session_id, kind, encode(payload), "queued", time.time()))
            db.execute("INSERT INTO requests VALUES(?,?,?,?)",
                       (session_id, request_key, fingerprint, job_id))
            self._save(db, doc, "job_queued", {"kind": kind})
            return doc

    def command(self, session_id, payload, request_key, change):
        fingerprint = hashlib.sha256(encode(payload).encode()).hexdigest()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            doc = self._load(db, session_id)
            old = db.execute("SELECT fingerprint FROM requests WHERE session_id=? AND request_key=?",
                             (session_id, request_key)).fetchone()
            if old:
                if old[0] != fingerprint:
                    raise SessionConflict("Ключ запроса уже использован для другого действия.")
                return doc
            change(doc)
            db.execute("INSERT INTO requests VALUES(?,?,?,?)", (session_id, request_key, fingerprint, "command"))
            self._save(db, doc, "command", {"action": payload.get("action")})
            return doc

    def events(self, session_id, after=0):
        with self.connection() as db:
            self._load(db, session_id)
            rows = db.execute("SELECT * FROM events WHERE session_id=? AND id>? ORDER BY id LIMIT 200",
                              (session_id, after)).fetchall()
            return [{**dict(row), "detail": json.loads(row["detail"])} for row in rows]

    def claim(self, owner, lease_seconds=30):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            expired = db.execute("SELECT * FROM jobs WHERE state='running' AND lease<?", (time.time(),)).fetchall()
            for job in expired:
                db.execute("UPDATE jobs SET state='interrupted' WHERE id=?", (job["id"],))
                doc = self._load(db, job["session_id"])
                if doc["active_job"] == job["id"]:
                    doc.update(active_job=None, status="interrupted", mode="step",
                               error="Рабочий процесс прерван. Повтор выполняется только вручную.")
                    for attempt in doc["attempts"]:
                        if attempt["status"] in {"generating", "validating", "confirming"}:
                            attempt["status"] = "interrupted"
                    self._save(db, doc, "interrupted", {"job_id": job["id"]})
            row = db.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY created LIMIT 1").fetchone()
            if row is None:
                return None
            db.execute("UPDATE jobs SET state='running',owner=?,lease=? WHERE id=?",
                       (owner, time.time() + lease_seconds, row["id"]))
            return {**dict(row), "payload": json.loads(row["payload"])}

    def renew(self, job_id, owner):
        with self.connection() as db:
            db.execute("UPDATE jobs SET lease=? WHERE id=? AND owner=? AND state='running'",
                       (time.time() + 30, job_id, owner))

    def finish(self, job_id, owner):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT session_id FROM jobs WHERE id=? AND owner=?", (job_id, owner)).fetchone()
            if row:
                db.execute("UPDATE jobs SET state='done' WHERE id=?", (job_id,))
                doc = self._load(db, row[0])
                if doc["active_job"] == job_id:
                    doc["active_job"] = None
                    if doc["stop_requested"]:
                        doc["status"] = "stopped"
                    elif doc["pause_requested"]:
                        doc["status"] = "paused"
                    self._save(db, doc, "job_finished", {"job_id": job_id})
                return doc
        return None
