"""Product boundary: static evidence and isolated manual candidate checks."""

import pytest
from fastapi.testclient import TestClient

import Backend.app as app_module
from Backend.config import Settings
from Backend.models import AnalysisResult


@pytest.mark.parametrize("route", [
    "/api/transform", "/api/checked-transform", "/api/numeric-portfolio",
    "/api/fixed-element", "/api/patterns/discover", "/api/patterns/apply",
    "/api/leading-vectors", "/api/analyze-benchmark",
])
def test_retired_product_routes_are_not_available(route, tmp_path):
    client = TestClient(app_module.create_app(Settings(benchmark_spool_dir=tmp_path)))
    assert client.post(route, json={"code": "void f() {}"}).status_code == 404


def test_web_analysis_cannot_start_old_template_selector(monkeypatch, tmp_path):
    captured = []

    class StaticAnalyzer:
        def __init__(self, repository, levels=None):
            captured.append(levels)

        def analyze(self, path, *, annotate, mode):
            return AnalysisResult(annotated_code=path.read_text(encoding="utf-8"))

    monkeypatch.setattr(app_module, "AnalyzerEngine", StaticAnalyzer)
    client = TestClient(app_module.create_app(Settings(
        isolate_analysis=False, llm_enabled=True, benchmark_spool_dir=tmp_path,
    )))
    assert client.post("/api/analyze", json={"code": "void f() {}"}).status_code == 200
    assert captured == [{1, 2, 5, 6, 7}]
    captured.clear()
    assert client.post("/api/analyze", json={
        "code": "void f() {}", "levels": "3,4",
    }).status_code == 422
    assert captured == []


def test_analysis_does_not_rewrite_source(tmp_path):
    client = TestClient(app_module.create_app(Settings(benchmark_spool_dir=tmp_path)))
    assert client.post("/api/analyze", json={
        "code": "void f() {}", "mode": "rewrite_all",
    }).status_code == 422


def test_product_recommendations_do_not_invent_alignment_or_thread_parallelism():
    result = app_module._workbench_analysis({
        "issues": [
            {"category_id": "PAR_FOR_01"}, {"category_id": "PRAGMA_ALI01"},
            {"category_id": "PRAGMA_ALI02"}, {"category_id": "ALI_SCORE01"},
            {"category_id": "PRAGMA_IVD01"}, {"category_id": "CG_ENT_01"},
            {"category_id": "DEP_SAFE01"}, {"category_id": "LOOP_STR01"},
        ],
        "metrics": [{"name": "FLOPs/iter", "value": "2"},
                    {"name": "Bytes/iter", "value": "16"}],
    })
    assert [issue["category_id"] for issue in result["issues"]] == ["DEP_SAFE01", "LOOP_STR01"]
    assert "требует проверки" in result["issues"][0]["recommendation"]
    assert result["metrics"][0]["value"] == "неизвестно"
    assert result["metrics"][1]["value"] == "16"


def test_exact_workbench_removes_conflicting_reduction_and_pragma_advice():
    result = app_module._workbench_analysis({"issues": [
        {"category_id": "PRAGMA_OMP04", "recommendation": "#pragma omp parallel for reduction(+:dot)"},
        {"category_id": "RED_DOT_01", "recommendation": "Use FMA"},
        {"category_id": "PRAGMA_SIMD02", "recommendation": "#pragma omp simd reduction(+:dot)"},
        {"category_id": "MATRIX_RESTRUCTURE", "recommendation": "SIMD across independent rows"},
    ]})
    assert [i["category_id"] for i in result["issues"]] == ["MATRIX_RESTRUCTURE"]


def test_manual_candidate_verification_still_uses_runner(monkeypatch, tmp_path):
    calls = []

    class Queue:
        def __init__(self, spool_dir, *, timeout_seconds):
            pass

        def run(self, original, candidate):
            calls.append((original, candidate))
            return {"success": True, "validation_passed": False,
                    "failure_stage": "correctness", "results": []}

    monkeypatch.setattr(app_module, "BenchmarkQueueClient", Queue)
    monkeypatch.setattr(app_module, "_runner_is_ready", lambda settings: True)
    client = TestClient(app_module.create_app(Settings(benchmark_spool_dir=tmp_path)))
    response = client.post("/api/benchmark", json={
        "original_code": "void f() {}", "optimized_code": "void f() { int x = 1; }",
    })
    assert response.status_code == 200
    assert response.json()["validation_passed"] is False
    assert calls == [("void f() {}", "void f() { int x = 1; }")]
