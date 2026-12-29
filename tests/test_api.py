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
        "loop_evidence",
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


def test_capabilities_describe_frontend_analysis_modules(tmp_path) -> None:
    application = app_module.create_app(
        Settings(
            llm_enabled=False,
            benchmark_mode="disabled",
            benchmark_spool_dir=tmp_path,
        )
    )

    response = TestClient(application).get("/api/capabilities")

    assert response.status_code == 200
    payload = response.json()
    assert payload["schema_version"] == 2
    modules = {item["id"]: item for item in payload["modules"]}
    assert set(modules) == {1, 2, 5, 6, 7}
    assert all(item["available"] for item in modules.values())
    assert "transformations" not in payload
    assert payload["workflow"]["available"] is True
    assert payload["workflow"]["status"] == "implemented"
    assert payload["workflow"]["max_attempts"] == 20
    assert payload["workflow"]["default_review_mode"] == "step"


def test_capabilities_expose_new_registry_module(monkeypatch, tmp_path) -> None:
    extra = {
        "id": 8,
        "name": "Experimental backend module",
        "description": "Added by the backend registry.",
        "group": "insights",
        "default_enabled": False,
    }
    monkeypatch.setattr(
        app_module,
        "ANALYSIS_MODULES",
        (*app_module.ANALYSIS_MODULES, extra),
    )
    application = app_module.create_app(
        Settings(benchmark_mode="disabled", benchmark_spool_dir=tmp_path)
    )

    response = TestClient(application).get("/api/capabilities")

    assert response.status_code == 200
    assert any(item["id"] == 8 for item in response.json()["modules"])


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
