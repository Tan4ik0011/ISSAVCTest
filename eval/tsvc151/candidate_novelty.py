"""Durable conservative C++ candidate deduplication, not an equivalence prover.

Only identical lexical token streams (with directive spelling retained) block a
native dispatch. AST resemblance is advisory: it cannot certify equivalence.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from Backend.analyzer import setup_clang
from Backend.candidate_patch import function_contract


def _identity(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _sha(source):
    return hashlib.sha256(source.encode()).hexdigest()


def lexical_fingerprint(source: str) -> str:
    """Lex without executing; keep literals, token boundaries and directives exact.

    Raw uncovered bytes are retained, including malformed lexical fragments. A
    compiler syntax error therefore does not erase material from the identity.
    """
    import clang.cindex as clang

    if not isinstance(source, str) or not source:
        raise ValueError("Require nonempty C++ source")
    setup_clang()
    raw = source.encode()
    unit = clang.Index.create().parse(
        "novelty.cpp",
        args=["-x", "c++", "-std=c++17"],
        unsaved_files=[("novelty.cpp", source)],
    )
    tokens = list(unit.get_tokens(extent=unit.cursor.extent))
    # Location-sensitive predefined macros (possibly hidden behind an alias) and
    # token pasting cannot safely use whitespace-insensitive identity. Keep the
    # entire source exact in these cases rather than infer macro expansion.
    location_sensitive = {
        b"__LINE__",
        b"__FILE__",
        b"__BASE_FILE__",
        b"__FILE_NAME__",
        b"__INCLUDE_LEVEL__",
        b"__COUNTER__",
        b"__TIMESTAMP__",
        b"__DATE__",
        b"__TIME__",
        b"__builtin_LINE",
        b"__builtin_FILE",
        b"__builtin_COLUMN",
        b"##",
        b"%:%:",
    }
    if any(
        raw[t.extent.start.offset : t.extent.end.offset] in location_sensitive
        for t in tokens
    ):
        return _identity(("location-sensitive-source-v2", source))
    # A directive has whitespace-sensitive grammar (#define F(x) vs F (x)).
    spans = []
    for token in tokens:
        start, end = token.extent.start.offset, token.extent.end.offset
        if raw[start:end] not in (b"#", b"%:", b"??="):
            continue
        lo = raw.rfind(b"\n", 0, start) + 1
        hi = raw.find(b"\n", end)
        hi = len(raw) if hi < 0 else hi + 1
        while raw[lo:hi].rstrip(b"\r\n").endswith(b"\\") and hi < len(raw):
            following = raw.find(b"\n", hi)
            hi = len(raw) if following < 0 else following + 1
        if not spans or lo >= spans[-1][1]:
            spans.append((lo, hi))
    events = [(lo, hi, "directive", raw[lo:hi]) for lo, hi in spans]
    for token in tokens:
        lo, hi = token.extent.start.offset, token.extent.end.offset
        if any(lo < end and hi > start for start, end in spans):
            continue
        kind = "comment" if token.kind == clang.TokenKind.COMMENT else "token"
        events.append((lo, hi, kind, raw[lo:hi]))
    cursor, normalized = 0, []
    for lo, hi, kind, value in sorted(events):
        gap = raw[cursor:lo]
        if gap.strip():
            normalized.append(("uncovered", gap.hex()))
        if kind != "comment":
            normalized.append((kind, value.hex()))
        cursor = max(cursor, hi)
    if raw[cursor:].strip():
        normalized.append(("uncovered", raw[cursor:].hex()))
    return _identity(normalized)


def advisory_ast_fingerprint(source: str) -> str | None:
    """Ignore compounds/local names for feedback ONLY; never reject from this hash."""
    try:
        unit, function, _ = function_contract(source)
        if any(
            d.severity >= 3
            and d.location.file
            and d.location.file.name == function.location.file.name
            and d.location.offset >= function.extent.start.offset
            for d in unit.diagnostics
        ):
            return None
        nodes = list(function.walk_preorder())
        locals_ = {
            n.hash: f"local{index}"
            for index, n in enumerate(
                n for n in nodes if n.kind.name in {"VAR_DECL", "PARM_DECL"}
            )
        }
        shape = []
        for node in nodes:
            kind = node.kind.name
            if kind == "COMPOUND_STMT":
                continue
            name = node.spelling
            if node.hash in locals_:
                name = locals_[node.hash]
            elif node.referenced is not None and node.referenced.hash in locals_:
                name = locals_[node.referenced.hash]
            detail = []
            if "LITERAL" in kind or kind in {
                "BINARY_OPERATOR",
                "UNARY_OPERATOR",
                "COMPOUND_ASSIGNMENT_OPERATOR",
            }:
                # Keeping every literal/operator is useful, but not a proof.
                detail = [t.spelling for t in node.get_tokens() if t.kind.name != "COMMENT"]
                by_name = {n.spelling: locals_[n.hash] for n in nodes if n.hash in locals_}
                detail = [by_name.get(t, t) for t in detail if t not in {"{", "}"}]
            shape.append((kind, node.type.get_canonical().spelling, name, detail))
        return _identity(shape)
    except Exception:
        # Optional trusted parsing failure cannot authorize or reject native code.
        return None


class CandidateRegistry:
    def __init__(self, path: Path, *, case_id: str, source: str, numerical_contract: dict):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.source_sha256 = _sha(source)
        self.binding = _identity(
            {
                "case": case_id,
                "source_sha256": self.source_sha256,
                "contract": numerical_contract,
                "version": 2,
            }
        )
        with self._transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS binding (value TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS candidates (
                id INTEGER PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL,
                source_sha256 TEXT NOT NULL, origin TEXT NOT NULL,
                advisory_ast TEXT, outcome TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS attempts (
                attempt_id TEXT PRIMARY KEY, source_sha256 TEXT NOT NULL,
                classification TEXT NOT NULL, candidate_id INTEGER,
                origin TEXT NOT NULL)""")
            saved = db.execute("SELECT value FROM binding").fetchone()
            if saved is None:
                db.execute("INSERT INTO binding VALUES (?)", (self.binding,))
            elif saved[0] != self.binding:
                raise ValueError(
                    "Candidate registry source/case/numerical contract differs"
                )
        self.reference_fingerprint = lexical_fingerprint(source)
        self.import_history(source, origin="reference")

    @contextmanager
    def _transaction(self):
        db = sqlite3.connect(self.path, timeout=15)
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

    def import_history(self, candidate: str, *, origin: str):
        """Seed verified attributable history; no model call or retry is manufactured."""
        fingerprint = lexical_fingerprint(candidate)
        advisory = advisory_ast_fingerprint(candidate)
        with self._transaction() as db:
            db.execute(
                """INSERT OR IGNORE INTO candidates
                (fingerprint, source_sha256, origin, advisory_ast) VALUES (?,?,?,?)""",
                (fingerprint, _sha(candidate), origin, advisory),
            )
            row = db.execute(
                "SELECT * FROM candidates WHERE fingerprint=?", (fingerprint,)
            ).fetchone()
        return dict(row)

    def reserve(self, candidate: str, *, attempt_id: str, origin: str):
        if not isinstance(attempt_id, str) or not attempt_id:
            raise ValueError("Require an explicit durable attempt identifier")
        sha = _sha(candidate)
        try:
            fingerprint = lexical_fingerprint(candidate)
        except Exception as exc:
            with self._transaction() as db:
                if db.execute(
                    "SELECT 1 FROM attempts WHERE attempt_id=?", (attempt_id,)
                ).fetchone():
                    raise ValueError(
                        "Attempt already reserved; do not repeat dispatch"
                    ) from exc
                db.execute(
                    "INSERT INTO attempts VALUES (?,?,?,?,?)",
                    (attempt_id, sha, "indeterminate", None, origin),
                )
            return {
                "status": "indeterminate",
                "record_id": None,
                "fingerprint": None,
                "duplicate_of": None,
                "source_sha256": self.source_sha256,
                "error": f"Lexical identity unavailable: {type(exc).__name__}",
            }
        advisory = advisory_ast_fingerprint(candidate)
        with self._transaction() as db:
            if db.execute(
                "SELECT 1 FROM attempts WHERE attempt_id=?", (attempt_id,)
            ).fetchone():
                raise ValueError("Attempt already reserved; do not repeat dispatch")
            row = db.execute(
                "SELECT * FROM candidates WHERE fingerprint=?", (fingerprint,)
            ).fetchone()
            status = (
                "unchanged"
                if fingerprint == self.reference_fingerprint
                else ("duplicate" if row else "new")
            )
            similar = (
                db.execute(
                    "SELECT origin FROM candidates WHERE advisory_ast=?", (advisory,)
                ).fetchone()
                if advisory
                else None
            )
            if row is None:
                cursor = db.execute(
                    """INSERT INTO candidates
                    (fingerprint,source_sha256,origin,advisory_ast) VALUES (?,?,?,?)""",
                    (fingerprint, sha, origin, advisory),
                )
                record_id = cursor.lastrowid
            else:
                record_id = row["id"]
            db.execute(
                "INSERT INTO attempts VALUES (?,?,?,?,?)",
                (attempt_id, sha, status, record_id, origin),
            )
        return {
            "status": status,
            "record_id": record_id,
            "fingerprint": fingerprint,
            "duplicate_of": row["origin"] if row else None,
            "previous_outcome": json.loads(row["outcome"])
            if row and row["outcome"] is not None
            else None,
            "source_sha256": self.source_sha256,
            "advisory_similar_to": similar["origin"] if similar else None,
            "advisory_is_proof": False,
        }

    def record_outcome(self, record_id: int, outcome: dict):
        with self._transaction() as db:
            row = db.execute(
                "SELECT outcome FROM candidates WHERE id=?", (record_id,)
            ).fetchone()
            if row is None:
                raise ValueError("Unknown candidate reservation")
            encoded = json.dumps(outcome, sort_keys=True, allow_nan=False)
            if row["outcome"] is not None and row["outcome"] != encoded:
                raise ValueError(
                    "Existing outcome differs; preserve previous native evidence"
                )
            db.execute("UPDATE candidates SET outcome=? WHERE id=?", (encoded, record_id))
