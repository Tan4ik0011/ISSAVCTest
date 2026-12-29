from __future__ import annotations

import json
import os
import tempfile
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

from .llm_metrics import (
    LLMRunRecord,
    aggregate_llm_metrics,
    candidate_records_json,
    compiler_vectorization_json,
)


@dataclass(frozen=True, slots=True)
class HPCMetric:
    name: str
    value: str
    description: str
    line: int
    context: str


@dataclass(frozen=True, slots=True)
class AnalysisIssue:
    line: int
    category_id: str
    title: str
    detail: str
    severity: str
    recommendation: str | None = None
    extra_info: str | None = None
    fix_type: str | None = None
    original_fragment: str | None = None
    suggested_rewrite: str | None = None
    auto_safe: bool = True


@dataclass(frozen=True, slots=True)
class CompilerDiagnostic:
    line: int
    column: int
    severity: str
    message: str


@dataclass(frozen=True, slots=True)
class VerificationDiff:
    """Одно различие между оригинальным и переписанным кодом."""
    path: str
    property_name: str
    original_value: str
    optimized_value: str
    severity: str = "info"       # "info", "warning", "error"
    explanation: str = ""


@dataclass(frozen=True, slots=True)
class VerificationResult:
    """Результат верификации rewrite: AST/DFG diff + runtime check."""
    ast_equivalent: bool = True
    dfg_equivalent: bool = True
    diffs: tuple[VerificationDiff, ...] = ()
    similarity: float = 1.0
    runtime_passed: bool | None = None
    explanation: str = ""
    loop_splits: tuple[dict[str, object], ...] = ()

    @property
    def passed(self) -> bool:
        return self.ast_equivalent and self.dfg_equivalent and (self.runtime_passed is not False)


@dataclass(frozen=True, slots=True)
class AlignmentProperty:
    """Одно свойство выравнивания для переменной/цикла."""
    loop_id: str
    function: str
    property: str          # first_element_offset | tile_size | inner_step | leading_dim | first_block_offset
    variable: str = ""     # имя переменной (для first_element_offset, leading_dim)
    value: object = None   # int, str или None


@dataclass(slots=True)
class AnalysisResult:
    issues: list[AnalysisIssue] = field(default_factory=list)
    llm_suggestions: list[AnalysisIssue] = field(default_factory=list)
    metrics: list[HPCMetric] = field(default_factory=list)
    diagnostics: list[CompilerDiagnostic] = field(default_factory=list)
    alignment_properties: list[AlignmentProperty] = field(default_factory=list)
    annotated_code: str = ""
    diff: str = ""
    verification: VerificationResult | None = None
    # Optional SHA-bound source/LLVM/ELF evidence; no runtime or speedup claim.
    expression_provenance: dict[str, object] | None = None
    # Debug data for fact/rule reports (populated on demand)
    facts_per_loop: dict[str, list[dict[str, object]]] = field(default_factory=dict)
    rules_per_loop: dict[str, list[dict[str, object]]] = field(default_factory=dict)
    # Internal P6 observability data.  It is intentionally omitted from
    # ``to_dict`` so AnalysisResponse stays backward compatible and no raw LLM
    # context is accidentally exposed through the existing API.
    analyzed_loop_count: int = 0
    llm_runs: list[LLMRunRecord] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        d: dict[str, object] = {
            "issues": [asdict(item) for item in self.issues],
            "llm_suggestions": [asdict(item) for item in self.llm_suggestions],
            "metrics": [asdict(item) for item in self.metrics],
            "diagnostics": [asdict(item) for item in self.diagnostics],
            "alignment_properties": [asdict(item) for item in self.alignment_properties],
            "annotated_code": self.annotated_code,
            "diff": self.diff,
        }
        if self.expression_provenance is not None:
            d["expression_provenance"] = self.expression_provenance
        if self.verification is not None:
            d["verification"] = {
                "ast_equivalent": self.verification.ast_equivalent,
                "dfg_equivalent": self.verification.dfg_equivalent,
                "similarity": self.verification.similarity,
                "runtime_passed": self.verification.runtime_passed,
                "explanation": self.verification.explanation,
                "diffs": [asdict(item) for item in self.verification.diffs],
                "loop_splits": list(self.verification.loop_splits),
            }
        return d


class AnalysisRepository(Protocol):
    """Protocol for saving analysis sessions.

    Implementations may be null, file-based, or SQLite-backed.
    """

    def save_session(self, result: AnalysisResult, **metadata: object) -> Path | None:
        """Save an analysis result. Returns a path/session id or None."""
        ...

    def load_session(self, session_id: str) -> AnalysisResult | None:
        """Load a previously saved session by its id."""
        ...

    def get_baseline(self, source_file: str) -> AnalysisResult | None:
        """Get the baseline (first saved) result for a source file."""
        ...

    def compare_to_baseline(
        self, result: AnalysisResult, source_file: str
    ) -> dict[str, object]:
        """Compare a fresh analysis to its stored baseline.

        Returns a dict with:
          - regression_count: how many new HIGH issues appeared
          - fixed_issues: issues present in baseline but gone now
          - new_issues: issues not present in baseline
          - has_baseline: whether a baseline exists
        """
        ...


class NullRepository:
    """Repository used by the web API: analysis does not mutate shared state."""

    def save_session(self, result: AnalysisResult, **metadata: object) -> None:
        return None

    def load_session(self, session_id: str) -> AnalysisResult | None:
        return None

    def get_baseline(self, source_file: str) -> AnalysisResult | None:
        return None

    def compare_to_baseline(
        self, result: AnalysisResult, source_file: str
    ) -> dict[str, object]:
        return {
            "has_baseline": False,
            "regression_count": 0,
            "fixed_issues": [],
            "new_issues": [],
        }


class JsonRepository:
    """Stores each report in a separate file using an atomic rename."""

    def __init__(self, output_dir: str | Path):
        self.output_dir = Path(output_dir)
        self._sessions: dict[str, Path] = {}  # session_id → file path (in-memory index)

    def save_session(self, result: AnalysisResult, **metadata: object) -> Path:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        session_id = metadata.get("session_id", uuid.uuid4().hex)
        destination = self.output_dir / f"analysis-{session_id}.json"

        fd, temporary_name = tempfile.mkstemp(
            prefix=".analysis-",
            suffix=".tmp",
            dir=self.output_dir,
            text=True,
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(result.to_dict(), stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_name, destination)
        except Exception:
            try:
                os.unlink(temporary_name)
            except FileNotFoundError:
                pass
            raise

        self._sessions[session_id] = destination
        return destination

    def load_session(self, session_id: str) -> AnalysisResult | None:
        path = self._sessions.get(session_id)
        if path is None or not path.exists():
            return None
        return _result_from_dict(json.loads(path.read_text(encoding="utf-8")))

    def get_baseline(self, source_file: str) -> AnalysisResult | None:
        return None  # JSON repository cannot track baselines reliably

    def compare_to_baseline(
        self, result: AnalysisResult, source_file: str
    ) -> dict[str, object]:
        return {
            "has_baseline": False,
            "regression_count": 0,
            "fixed_issues": [],
            "new_issues": [],
        }


# ── SQLite-backed repository ──────────────────────────────────────────────


class SQLiteRepository:
    """SQLite-backed storage for analysis results with CI support.

    Schema stores each session with metadata (source_file, git info,
    baseline flag) and the full result as JSON.  Baselines are the
    *first* session saved for a given source file; subsequent saves
    with ``baseline=False`` are treated as new runs that can be
    compared against the baseline.

    Thread-safe: uses WAL mode and each operation opens its own connection.
    """

    _SCHEMA_SQL = """
    CREATE TABLE IF NOT EXISTS analysis_sessions (
        id          TEXT PRIMARY KEY,
        source_file TEXT NOT NULL,
        source_hash TEXT NOT NULL DEFAULT '',
        created_at  TEXT NOT NULL,
        baseline    INTEGER NOT NULL DEFAULT 0,
        commit_sha  TEXT DEFAULT '',
        branch      TEXT DEFAULT '',
        issue_count INTEGER NOT NULL DEFAULT 0,
        loop_count  INTEGER NOT NULL DEFAULT 0,
        result_json TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_analysis_source_hash
        ON analysis_sessions(source_hash);
    CREATE INDEX IF NOT EXISTS idx_analysis_source_file
        ON analysis_sessions(source_file);
    CREATE INDEX IF NOT EXISTS idx_analysis_baseline
        ON analysis_sessions(source_file, baseline);
    CREATE TABLE IF NOT EXISTS llm_runs (
        id                       TEXT PRIMARY KEY,
        analysis_id              TEXT NOT NULL,
        loop_id                  TEXT NOT NULL,
        provider                 TEXT NOT NULL,
        model                    TEXT NOT NULL,
        prompt_version           TEXT NOT NULL,
        schema_version           TEXT NOT NULL,
        levels_json              TEXT NOT NULL,
        evidence_hash            TEXT NOT NULL,
        evidence_sufficient      INTEGER NOT NULL DEFAULT 0,
        candidate_count          INTEGER NOT NULL DEFAULT 0,
        llm_request_count        INTEGER NOT NULL DEFAULT 0,
        check_statuses_json      TEXT NOT NULL,
        candidates_json          TEXT NOT NULL,
        llm_time_ms              REAL NOT NULL DEFAULT 0,
        verifier_time_ms         REAL NOT NULL DEFAULT 0,
        measured_speedup         REAL,
        selected_candidate_index INTEGER,
        selected_category        TEXT,
        no_result_reason         TEXT,
        optimization_eligible    INTEGER NOT NULL DEFAULT 1,
        eligibility_status       TEXT NOT NULL DEFAULT 'legacy_eligible',
        safety_expectation       TEXT NOT NULL DEFAULT 'unknown',
        outcome_status           TEXT NOT NULL DEFAULT 'unknown',
        compiler_vectorization_json TEXT NOT NULL DEFAULT '[]',
        created_at               TEXT NOT NULL,
        FOREIGN KEY (analysis_id) REFERENCES analysis_sessions(id)
            ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_llm_runs_analysis
        ON llm_runs(analysis_id);
    CREATE INDEX IF NOT EXISTS idx_llm_runs_loop
        ON llm_runs(loop_id);
    CREATE INDEX IF NOT EXISTS idx_llm_runs_status
        ON llm_runs(no_result_reason);
    """

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = Path(db_path)
        self._init_db()

    # ── public API ────────────────────────────────────────────────────────

    def save_session(self, result: AnalysisResult, **metadata: object) -> Path:
        """Save a session and return a synthetic Path whose name is the id."""
        session_id = metadata.get("session_id", uuid.uuid4().hex)
        source_file = str(metadata.get("source_file", ""))
        source_hash = str(metadata.get("source_hash", ""))
        commit_sha = str(metadata.get("commit_sha", "") or "")
        branch = str(metadata.get("branch", "") or "")
        is_baseline = bool(metadata.get("baseline", False))
        created_at = _now_iso()

        result_json = json.dumps(result.to_dict(), ensure_ascii=False)
        issue_count = len(result.issues)
        loop_count = result.analyzed_loop_count or len({
            run.loop_id for run in result.llm_runs if run.loop_id
        }) or len(result.metrics)

        import sqlite3

        with sqlite3.connect(str(self._db_path)) as con:
            con.execute("PRAGMA foreign_keys=ON")
            con.execute(
                """INSERT INTO analysis_sessions
                   (id, source_file, source_hash, created_at, baseline,
                    commit_sha, branch, issue_count, loop_count, result_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                     source_file=excluded.source_file,
                     source_hash=excluded.source_hash,
                     created_at=excluded.created_at,
                     baseline=excluded.baseline,
                     commit_sha=excluded.commit_sha,
                     branch=excluded.branch,
                     issue_count=excluded.issue_count,
                     loop_count=excluded.loop_count,
                     result_json=excluded.result_json""",
                (session_id, source_file, source_hash, created_at,
                 int(is_baseline), commit_sha, branch,
                 issue_count, loop_count, result_json),
            )
            con.execute("DELETE FROM llm_runs WHERE analysis_id = ?", (session_id,))
            for run in result.llm_runs:
                self._insert_llm_run(con, str(session_id), run)
        return Path(session_id)

    def save_llm_run(self, analysis_id: str, run: LLMRunRecord) -> None:
        """Persist one sanitized LLM run for an existing analysis session."""
        import sqlite3

        with sqlite3.connect(str(self._db_path)) as con:
            con.execute("PRAGMA foreign_keys=ON")
            self._insert_llm_run(con, analysis_id, run)

    def get_llm_runs(
        self, analysis_id: str | None = None
    ) -> list[dict[str, object]]:
        """Return sanitized LLM history, optionally scoped to one analysis."""
        import sqlite3

        query = """SELECT id, analysis_id, loop_id, provider, model,
                          prompt_version, schema_version, levels_json,
                          evidence_hash, evidence_sufficient, candidate_count,
                          llm_request_count, check_statuses_json, candidates_json,
                          llm_time_ms, verifier_time_ms, measured_speedup,
                          selected_candidate_index, selected_category,
                          no_result_reason, optimization_eligible,
                          eligibility_status, safety_expectation,
                          outcome_status, compiler_vectorization_json, created_at
                   FROM llm_runs"""
        parameters: tuple[object, ...] = ()
        if analysis_id is not None:
            query += " WHERE analysis_id = ?"
            parameters = (analysis_id,)
        query += " ORDER BY created_at, analysis_id, loop_id, id"
        with sqlite3.connect(str(self._db_path)) as con:
            rows = con.execute(query, parameters).fetchall()
        return [self._llm_row_to_dict(row) for row in rows]

    def get_llm_report(self, analysis_id: str | None = None) -> dict[str, object]:
        """Build the reproducible P6 quality report from stored measurements."""
        import sqlite3

        with sqlite3.connect(str(self._db_path)) as con:
            if analysis_id is None:
                row = con.execute(
                    "SELECT COALESCE(SUM(loop_count), 0) FROM analysis_sessions"
                ).fetchone()
            else:
                row = con.execute(
                    "SELECT COALESCE(loop_count, 0) FROM analysis_sessions WHERE id = ?",
                    (analysis_id,),
                ).fetchone()
        total_loops = int(row[0]) if row else 0
        return aggregate_llm_metrics(
            self.get_llm_runs(analysis_id), total_loops=total_loops
        )

    def load_session(self, session_id: str) -> AnalysisResult | None:
        import sqlite3

        with sqlite3.connect(str(self._db_path)) as con:
            row = con.execute(
                "SELECT result_json FROM analysis_sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
        if row is None:
            return None
        return _result_from_dict(json.loads(row[0]))

    def get_baseline(self, source_file: str) -> AnalysisResult | None:
        """Return the earliest baseline result for the given file."""
        import sqlite3

        with sqlite3.connect(str(self._db_path)) as con:
            row = con.execute(
                """SELECT result_json FROM analysis_sessions
                   WHERE source_file = ? AND baseline = 1
                   ORDER BY created_at ASC LIMIT 1""",
                (source_file,),
            ).fetchone()
        if row is None:
            return None
        return _result_from_dict(json.loads(row[0]))

    def compare_to_baseline(
        self, result: AnalysisResult, source_file: str
    ) -> dict[str, object]:
        """Compare a fresh result against the stored baseline."""
        baseline = self.get_baseline(source_file)
        if baseline is None:
            return {
                "has_baseline": False,
                "regression_count": 0,
                "fixed_issues": [],
                "new_issues": [],
            }

        baseline_keys = {(i.line, i.category_id, i.title) for i in baseline.issues}
        current_keys = {(i.line, i.category_id, i.title) for i in result.issues}

        fixed = [
            {"line": line, "category_id": cid, "title": title}
            for (line, cid, title) in (baseline_keys - current_keys)
        ]
        new = [
            {"line": line, "category_id": cid, "title": title}
            for (line, cid, title) in (current_keys - baseline_keys)
        ]

        regression_count = sum(
            1 for i in result.issues
            if (i.line, i.category_id, i.title) in (current_keys - baseline_keys)
            and i.severity == "HIGH"
        )

        return {
            "has_baseline": True,
            "regression_count": regression_count,
            "fixed_issues": fixed,
            "new_issues": new,
            "baseline_issue_count": len(baseline.issues),
            "current_issue_count": len(result.issues),
        }

    def get_history(
        self, source_file: str, limit: int = 20
    ) -> list[dict[str, object]]:
        """Return recent sessions for a source file (metadata only, no JSON)."""
        import sqlite3

        with sqlite3.connect(str(self._db_path)) as con:
            rows = con.execute(
                """SELECT id, source_file, source_hash, created_at,
                          baseline, commit_sha, branch, issue_count, loop_count
                   FROM analysis_sessions
                   WHERE source_file = ?
                   ORDER BY created_at DESC LIMIT ?""",
                (source_file, limit),
            ).fetchall()
        return [
            {
                "id": r[0],
                "source_file": r[1],
                "source_hash": r[2],
                "created_at": r[3],
                "baseline": bool(r[4]),
                "commit_sha": r[5],
                "branch": r[6],
                "issue_count": r[7],
                "loop_count": r[8],
            }
            for r in rows
        ]

    # ── internal ──────────────────────────────────────────────────────────

    def _init_db(self) -> None:
        import sqlite3

        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(str(self._db_path)) as con:
            con.execute("PRAGMA foreign_keys=ON")
            con.executescript(self._SCHEMA_SQL)
            self._migrate_llm_run_columns(con)
            con.execute("PRAGMA journal_mode=WAL")

    @staticmethod
    def _migrate_llm_run_columns(con) -> None:
        """Add P6 metric-semantics fields to existing SQLite databases."""
        existing = {
            str(row[1]) for row in con.execute("PRAGMA table_info(llm_runs)")
        }
        migrations = {
            "optimization_eligible": (
                "INTEGER NOT NULL DEFAULT 1"
            ),
            "eligibility_status": (
                "TEXT NOT NULL DEFAULT 'legacy_eligible'"
            ),
            "safety_expectation": (
                "TEXT NOT NULL DEFAULT 'unknown'"
            ),
            "outcome_status": (
                "TEXT NOT NULL DEFAULT 'unknown'"
            ),
            "compiler_vectorization_json": (
                "TEXT NOT NULL DEFAULT '[]'"
            ),
        }
        for column, declaration in migrations.items():
            if column not in existing:
                con.execute(
                    f"ALTER TABLE llm_runs ADD COLUMN {column} {declaration}"
                )

    @staticmethod
    def _insert_llm_run(con, analysis_id: str, run: LLMRunRecord) -> None:
        statuses = [
            {
                "candidate_index": item.candidate_index,
                "repair_attempt": item.repair_attempt,
                "status": item.status,
                "stage": item.stage,
            }
            for item in run.candidates
        ]
        con.execute(
            """INSERT OR REPLACE INTO llm_runs
               (id, analysis_id, loop_id, provider, model, prompt_version,
                schema_version, levels_json, evidence_hash, evidence_sufficient,
                candidate_count, llm_request_count, check_statuses_json,
                candidates_json, llm_time_ms, verifier_time_ms,
                measured_speedup, selected_candidate_index, selected_category,
                no_result_reason, optimization_eligible, eligibility_status,
                safety_expectation, outcome_status, compiler_vectorization_json,
                created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run.run_id,
                analysis_id,
                run.loop_id,
                run.provider,
                run.model,
                run.prompt_version,
                run.schema_version,
                json.dumps(run.levels, separators=(",", ":")),
                run.evidence_hash,
                int(run.evidence_sufficient),
                run.candidate_count,
                run.llm_request_count,
                json.dumps(statuses, sort_keys=True, separators=(",", ":")),
                candidate_records_json(run.candidates),
                run.llm_time_ms,
                run.verifier_time_ms,
                run.measured_speedup,
                run.selected_candidate_index,
                run.selected_category,
                run.no_result_reason,
                int(run.optimization_eligible),
                run.eligibility_status,
                run.safety_expectation,
                run.outcome_status,
                compiler_vectorization_json(run.compiler_vectorization),
                run.created_at,
            ),
        )

    @staticmethod
    def _llm_row_to_dict(row: tuple[object, ...]) -> dict[str, object]:
        return {
            "id": row[0],
            "analysis_id": row[1],
            "loop_id": row[2],
            "provider": row[3],
            "model": row[4],
            "prompt_version": row[5],
            "schema_version": row[6],
            "levels": json.loads(str(row[7])),
            "evidence_hash": row[8],
            "evidence_sufficient": bool(row[9]),
            "candidate_count": int(row[10]),
            "llm_request_count": int(row[11]),
            "check_statuses": json.loads(str(row[12])),
            "candidates": json.loads(str(row[13])),
            "llm_time_ms": float(row[14]),
            "verifier_time_ms": float(row[15]),
            "measured_speedup": row[16],
            "selected_candidate_index": row[17],
            "selected_category": row[18],
            "no_result_reason": row[19],
            "optimization_eligible": bool(row[20]),
            "eligibility_status": row[21],
            "safety_expectation": row[22],
            "outcome_status": row[23],
            "compiler_vectorization": json.loads(str(row[24])),
            "created_at": row[25],
        }

    def _clear_for_testing(self) -> None:
        """Drop all rows (used in tests)."""
        import sqlite3

        with sqlite3.connect(str(self._db_path)) as con:
            con.execute("DELETE FROM llm_runs")
            con.execute("DELETE FROM analysis_sessions")


# ── helpers ────────────────────────────────────────────────────────────────


def _result_from_dict(d: dict[str, object]) -> AnalysisResult:
    """Reconstruct an AnalysisResult from a dict (inverse of to_dict)."""
    issues_raw: list[dict] = d.get("issues", [])  # type: ignore[assignment]
    llm_raw: list[dict] = d.get("llm_suggestions", [])  # type: ignore[assignment]
    metrics_raw: list[dict] = d.get("metrics", [])  # type: ignore[assignment]
    diag_raw: list[dict] = d.get("diagnostics", [])  # type: ignore[assignment]
    align_raw: list[dict] = d.get("alignment_properties", [])  # type: ignore[assignment]

    v = d.get("verification")
    verification: VerificationResult | None = None
    if isinstance(v, dict):
        diffs_raw: list[dict] = v.get("diffs", [])  # type: ignore[assignment]
        verification = VerificationResult(
            ast_equivalent=bool(v.get("ast_equivalent", True)),
            dfg_equivalent=bool(v.get("dfg_equivalent", True)),
            diffs=tuple(
                VerificationDiff(**dr) for dr in diffs_raw  # type: ignore[arg-type]
            ),
            similarity=float(v.get("similarity", 1.0)),
            runtime_passed=v.get("runtime_passed"),
            explanation=str(v.get("explanation", "")),
            loop_splits=tuple(v.get("loop_splits", [])),
        )

    return AnalysisResult(
        issues=[AnalysisIssue(**i) for i in issues_raw],  # type: ignore[arg-type]
        llm_suggestions=[AnalysisIssue(**i) for i in llm_raw],  # type: ignore[arg-type]
        metrics=[HPCMetric(**m) for m in metrics_raw],  # type: ignore[arg-type]
        diagnostics=[CompilerDiagnostic(**d_) for d_ in diag_raw],  # type: ignore[arg-type]
        alignment_properties=[AlignmentProperty(**a) for a in align_raw],  # type: ignore[arg-type]
        annotated_code=str(d.get("annotated_code", "")),
        diff=str(d.get("diff", "")),
        verification=verification,
        expression_provenance=d.get("expression_provenance"),  # type: ignore[arg-type]
    )


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


# Make sqlite3 available at module level (imported only when used)
