from eval.expression_study import integer_reduction_study as study


def test_missing_native_driver_is_recorded_as_infrastructure_error(tmp_path):
    result = study._native({"original": "", "candidate": ""}, tmp_path)
    assert result["infrastructure_errors"] == 1
    assert result["mismatches"] == 0
    assert result["errors"][0]["stage"] == "native_driver"


def test_provenance_failure_fails_closed_and_preserves_case(monkeypatch, tmp_path):
    def fail(*_args, **_kwargs):
        raise RuntimeError("compiler unavailable")

    monkeypatch.setattr(study, "build_clang_provenance", fail)
    case = {
        "case_id": "broken_adapter",
        "original": "void kernel() {}",
        "candidate": "void kernel() {}",
    }
    result = study._run_case(case, tmp_path)
    assert result["certificate"]["status"] == "unknown"
    assert result["certificate"]["reason"] == "analysis_infrastructure_error"
    assert not result["independent_verification"]["valid"]
    assert result["summary"]["analysis_infrastructure_errors"] == 2
    assert result["summary"]["native_infrastructure_errors"] == 1


def test_one_native_configuration_failure_does_not_abort(monkeypatch, tmp_path):
    monkeypatch.setattr(study, "CONFIGS", [("test", "compiler", ("-O0",))])

    def fail(*_args, **_kwargs):
        raise RuntimeError("adapter compilation failed")

    monkeypatch.setattr(study, "_execute", fail)
    case = {
        "original": "void kernel() {}",
        "candidate": "void kernel() {}",
        "provenance": {"native_driver": "int main() { return 0; }"},
    }
    result = study._native(case, tmp_path)
    assert result["infrastructure_errors"] == 1
    assert result["executions"][0]["status"] == "infrastructure_error"
    assert "adapter compilation failed" in result["executions"][0]["errors"][0]["error"]
