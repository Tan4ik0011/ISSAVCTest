from fastapi.testclient import TestClient

import Backend.app as app_module
from Backend.config import Settings
from Backend.models import AnalysisResult, HPCMetric


class FakeAnalyzer:
    def __init__(self, repository, levels=None):
        self.repository = repository
        self.levels = levels

    def analyze(self, path, *, annotate=True, mode="annotate"):
        return AnalysisResult(
            metrics=[
                HPCMetric(
                    name="Access",
                    value="sequential",
                    description="stride=1",
                    line=2,
                    context="loop i",
                )
            ],
            annotated_code="void process() {}",
        )


def test_analysis_response_schema_remains_backward_compatible() -> None:
    fields = (
        app_module.AnalysisResponse.model_fields
        if hasattr(app_module.AnalysisResponse, "model_fields")
        else app_module.AnalysisResponse.__fields__
    )
    assert set(fields) == {
        "issues",
        "llm_suggestions",
        "metrics",
        "diagnostics",
        "alignment_properties",
        "annotated_code",
        "diff",
        "verification",
    }
    assert "evidence_pack" not in fields


def test_health_and_analysis(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(app_module, "AnalyzerEngine", FakeAnalyzer)
    application = app_module.create_app(
        Settings(
            max_code_bytes=1000,
            isolate_analysis=False,
            benchmark_mode="disabled",
            benchmark_spool_dir=tmp_path,
            benchmark_timeout_seconds=5,
        )
    )
    client = TestClient(application)

    health = client.get("/api/health")
    response = client.post("/api/analyze", json={"code": "void f() {}"})

    assert health.status_code == 200
    assert health.json()["benchmark_enabled"] is False
    assert response.status_code == 200
    assert response.json()["metrics"][0]["value"] == "sequential"


def test_code_size_limit(tmp_path) -> None:
    application = app_module.create_app(
        Settings(
            max_code_bytes=10,
            benchmark_mode="disabled",
            benchmark_spool_dir=tmp_path,
            benchmark_timeout_seconds=5,
        )
    )
    response = TestClient(application).post(
        "/api/analyze", json={"code": "x" * 11}
    )
    assert response.status_code == 413


def test_benchmark_is_disabled_by_default(tmp_path) -> None:
    application = app_module.create_app(
        Settings(
            benchmark_mode="disabled",
            benchmark_spool_dir=tmp_path,
        )
    )
    response = TestClient(application).post(
        "/api/benchmark",
        json={"original_code": "void f() {}", "optimized_code": "void f() {}"},
    )
    assert response.status_code == 503


def test_health_detects_runner_heartbeat(tmp_path) -> None:
    (tmp_path / "runner.ready").touch()
    application = app_module.create_app(
        Settings(benchmark_mode="spool", benchmark_spool_dir=tmp_path)
    )
    response = TestClient(application).get("/api/health")
    assert response.status_code == 200
    assert response.json()["benchmark_enabled"] is True


def test_web_analysis_rejects_include_directives(tmp_path) -> None:
    application = app_module.create_app(
        Settings(isolate_analysis=False, benchmark_spool_dir=tmp_path)
    )
    response = TestClient(application).post(
        "/api/analyze",
        json={"code": "#include </etc/passwd>\nvoid f() {}"},
    )
    assert response.status_code == 422


def test_benchmark_feedback_uses_real_runner_result(monkeypatch, tmp_path) -> None:
    benchmark_result = {
        "success": True,
        "validation_passed": True,
        "results": [
            {
                "config": "GCC -O3",
                "original": 120.0,
                "optimized": 80.0,
                "speedup": 1.5,
                "valid": True,
            }
        ],
    }
    captured: dict[str, object] = {}

    class FakeQueueClient:
        def __init__(self, spool_dir, *, timeout_seconds):
            pass

        def run(self, original_code, optimized_code):
            return benchmark_result

    class FakeLLMEngine:
        def suggest_benchmark_analysis(
            self, original_code, optimized_code, benchmark_result=None
        ):
            captured["benchmark_result"] = benchmark_result
            return "Use the measured 1.5x candidate."

    monkeypatch.setattr(app_module, "BenchmarkQueueClient", FakeQueueClient)
    monkeypatch.setattr("Backend.llm_engine.LLMEngine", FakeLLMEngine)
    (tmp_path / "runner.ready").touch()
    application = app_module.create_app(Settings(
        benchmark_mode="spool",
        benchmark_spool_dir=tmp_path,
        benchmark_timeout_seconds=5,
    ))

    response = TestClient(application).post(
        "/api/analyze-benchmark",
        json={"original_code": "void f() {}", "optimized_code": "void f() {}"},
    )

    assert response.status_code == 200
    assert captured["benchmark_result"] == benchmark_result
    assert response.json()["benchmark"] == benchmark_result
