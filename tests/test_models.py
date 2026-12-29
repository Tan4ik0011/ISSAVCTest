import json

from Backend.models import (
    AnalysisIssue,
    AnalysisResult,
    HPCMetric,
    JsonRepository,
    NullRepository,
    SQLiteRepository,
    _result_from_dict,
)


def test_json_repository_uses_unique_files(tmp_path) -> None:
    repository = JsonRepository(tmp_path)
    first = repository.save_session(AnalysisResult(annotated_code="first"))
    second = repository.save_session(AnalysisResult(annotated_code="second"))

    assert first != second
    assert json.loads(first.read_text(encoding="utf-8"))["annotated_code"] == "first"
    assert json.loads(second.read_text(encoding="utf-8"))["annotated_code"] == "second"
    assert not list(tmp_path.glob("*.tmp"))


# ── SQLiteRepository ────────────────────────────────────────────────────


def test_sqlite_save_and_load(tmp_path) -> None:
    db = tmp_path / "test.db"
    repo = SQLiteRepository(db)
    result = AnalysisResult(
        annotated_code="int main() {}",
        issues=[AnalysisIssue(
            line=1, category_id="TEST01", title="test",
            detail="detail", severity="HIGH",
        )],
        metrics=[HPCMetric(name="loops", value="1", description="d", line=1, context="")],
    )
    path = repo.save_session(result, source_file="test.c", source_hash="abc123")
    session_id = path.name

    loaded = repo.load_session(session_id)
    assert loaded is not None
    assert loaded.annotated_code == "int main() {}"
    assert len(loaded.issues) == 1
    assert loaded.issues[0].category_id == "TEST01"
    assert len(loaded.metrics) == 1
    assert loaded.metrics[0].name == "loops"


def test_sqlite_baseline_round_trip(tmp_path) -> None:
    db = tmp_path / "test.db"
    repo = SQLiteRepository(db)

    # Save baseline
    result1 = AnalysisResult(
        annotated_code="v1",
        issues=[AnalysisIssue(
            line=2, category_id="HIGH01", title="high",
            detail="d", severity="HIGH",
        )],
    )
    repo.save_session(result1, source_file="kernel.c", baseline=True)

    # Save newer result with fewer issues
    result2 = AnalysisResult(
        annotated_code="v2",
        issues=[],
    )
    repo.save_session(result2, source_file="kernel.c", baseline=False)

    comparison = repo.compare_to_baseline(result2, "kernel.c")
    assert comparison["has_baseline"] is True
    assert comparison["regression_count"] == 0
    assert len(comparison["fixed_issues"]) == 1
    assert comparison["fixed_issues"][0]["category_id"] == "HIGH01"


def test_sqlite_regression_detection(tmp_path) -> None:
    db = tmp_path / "test.db"
    repo = SQLiteRepository(db)

    # Baseline: clean
    baseline = AnalysisResult(annotated_code="clean", issues=[])
    repo.save_session(baseline, source_file="buggy.c", baseline=True)

    # New run: has a HIGH issue
    regressed = AnalysisResult(
        annotated_code="buggy",
        issues=[AnalysisIssue(
            line=3, category_id="REG01", title="regression",
            detail="d", severity="HIGH",
        )],
    )
    comparison = repo.compare_to_baseline(regressed, "buggy.c")
    assert comparison["has_baseline"] is True
    assert comparison["regression_count"] == 1
    assert len(comparison["new_issues"]) == 1


def test_sqlite_no_baseline(tmp_path) -> None:
    db = tmp_path / "test.db"
    repo = SQLiteRepository(db)
    result = AnalysisResult(annotated_code="x")
    comparison = repo.compare_to_baseline(result, "unknown.c")
    assert comparison["has_baseline"] is False
    assert comparison["regression_count"] == 0


def test_sqlite_get_history(tmp_path) -> None:
    db = tmp_path / "test.db"
    repo = SQLiteRepository(db)
    for i in range(3):
        repo.save_session(
            AnalysisResult(annotated_code=f"v{i}"),
            source_file="hist.c",
        )
    history = repo.get_history("hist.c")
    assert len(history) == 3
    assert all(h["source_file"] == "hist.c" for h in history)


def test_sqlite_load_nonexistent(tmp_path) -> None:
    db = tmp_path / "test.db"
    repo = SQLiteRepository(db)
    assert repo.load_session("nonexistent") is None


def test_sqlite_get_baseline_nonexistent(tmp_path) -> None:
    db = tmp_path / "test.db"
    repo = SQLiteRepository(db)
    assert repo.get_baseline("missing.c") is None


def test_json_repository_load_session(tmp_path) -> None:
    repo = JsonRepository(tmp_path)
    result = AnalysisResult(annotated_code="hello")
    path = repo.save_session(result, session_id="myid")
    loaded = repo.load_session("myid")
    assert loaded is not None
    assert loaded.annotated_code == "hello"


def test_json_repository_load_nonexistent(tmp_path) -> None:
    repo = JsonRepository(tmp_path)
    assert repo.load_session("nope") is None


def test_null_repository_returns_none() -> None:
    repo = NullRepository()
    assert repo.load_session("x") is None
    assert repo.get_baseline("x.c") is None
    comparison = repo.compare_to_baseline(AnalysisResult(), "x.c")
    assert comparison["has_baseline"] is False
    assert repo.save_session(AnalysisResult()) is None


def test_result_from_dict_round_trip() -> None:
    result = AnalysisResult(
        annotated_code="test",
        issues=[AnalysisIssue(
            line=10, category_id="C01", title="T", detail="D",
            severity="LOW", recommendation="fix it",
        )],
        metrics=[HPCMetric(name="m", value="v", description="d", line=1, context="ctx")],
        expression_provenance={"status": "unknown", "functions": {}},
    )
    d = result.to_dict()
    restored = _result_from_dict(d)
    assert restored.annotated_code == "test"
    assert len(restored.issues) == 1
    assert restored.issues[0].line == 10
    assert len(restored.metrics) == 1
    assert restored.expression_provenance == {"status": "unknown", "functions": {}}
    assert "expression_provenance" not in AnalysisResult().to_dict()


def test_sqlite_persists_across_instances(tmp_path) -> None:
    db = tmp_path / "persist.db"
    repo1 = SQLiteRepository(db)
    repo1.save_session(
        AnalysisResult(annotated_code="persist_me"),
        source_file="p.c", source_hash="h1",
    )
    del repo1

    repo2 = SQLiteRepository(db)
    history = repo2.get_history("p.c")
    assert len(history) == 1
    assert history[0]["source_hash"] == "h1"
