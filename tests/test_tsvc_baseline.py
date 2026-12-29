"""Fresh TSVC2 baseline inventories bind compiler evidence to its provenance."""

import copy
import json

import pytest

from Backend.candidate_patch import function_contract
from Backend.tsvc_context import ROOT, catalog
from eval.tsvc151 import baseline

pytestmark = pytest.mark.usefixtures("fake_runtime")


def source(name):
    case = next(item for item in catalog()["cases"] if item["id"] == name)
    return (ROOT / case["source"]).read_text(encoding="utf-8")


@pytest.fixture
def fake_runtime(monkeypatch):
    runtime = {"compiler": "test-version", "flags": list(baseline.FLAGS), "cpu": "test-cpu"}
    monkeypatch.setattr(
        baseline, "runtime_identity", lambda _engine: copy.deepcopy(runtime),
    )
    monkeypatch.setattr(baseline, "_clang_assembly", lambda *_args: {
        "compile_ok": True, "packed_compute_operation_count": 0,
        "packed_data_operation_count": 0, "target_symbol_found": True,
    })

    def evidence(_engine, code, flags):
        assert tuple(flags) == baseline.FLAGS
        target = function_contract(code)[1]
        line = next((node.location.line for node in target.walk_preorder()
                     if node.kind.name == "FOR_STMT"), target.location.line)
        return {
            "reports": [{
                "compiler": compiler, "compile_ok": True, "compile_error": "",
                "flags": list(flags), "remarks": [
                    {"line": 4, "kind": "vectorized", "message": "helper loop"},
                    {"line": line, "kind": "not_vectorized", "message": "target loop"},
                ],
            } for compiler in ("GCC", "Clang")],
            "flags": list(flags), "assembly_compile_ok": True,
            "packed_compute_operation_count": 0, "packed_data_operation_count": 0,
            "scope": "target only",
        }

    monkeypatch.setattr(baseline, "compiler_evidence", evidence)
    return runtime


def test_initial_manifest_retains_all151_without_claiming_completed_checks(tmp_path):
    report = baseline.collect_baseline(tmp_path, max_cases=0)
    assert len(report["cases"]) == 151
    assert report["summary"]["pending"] == 151
    assert report["exit_code"] != 0
    assert report["model_requests"] == 0
    assert all(row["status"] == "pending" for row in report["cases"])
    assert json.loads((tmp_path / "report.json").read_text())["identity"]


def test_target_loop_reports_exclude_immutable_helpers(tmp_path):
    report = baseline.collect_baseline(tmp_path, ["va"])
    assert report["exit_code"] == 0
    case = json.loads((tmp_path / "cases/va.json").read_text())
    assert case["current_adapted_stratum"] == "missed_both"
    assert case["source_sha256"] == next(
        item["source_sha256"] for item in catalog()["cases"] if item["id"] == "va"
    )
    assert all("helper" not in str(row["remarks"]) for row in case["compilers"])
    assert case["correctness"]["status"] == "not_run"
    assert case["speedup"]["status"] == "not_measured"


def test_helper_only_target_cannot_inherit_helper_vectorization(tmp_path):
    baseline.collect_baseline(tmp_path, ["s151"])
    case = json.loads((tmp_path / "cases/s151.json").read_text())
    assert case["current_adapted_stratum"] == "unresolved"
    assert all(not row["loop_remarks"] for row in case["compilers"])


@pytest.mark.parametrize("field", ["compiler", "cpu", "flags", "implementation_hashes"])
def test_resume_reuses_only_same_identity_and_source(
    tmp_path, fake_runtime, monkeypatch, field,
):
    baseline.collect_baseline(tmp_path, ["va"])
    monkeypatch.setattr(
        baseline, "compiler_evidence", lambda *_args: pytest.fail("recompiled"),
    )
    assert baseline.collect_baseline(tmp_path, ["va"], resume=True)["exit_code"] == 0
    fake_runtime[field] = "different-identity"
    with pytest.raises(ValueError, match="identity"):
        baseline.collect_baseline(tmp_path, ["va"], resume=True)


def test_resume_rejects_tampered_source_identity_and_new_run_will_not_overwrite(
    tmp_path,
):
    baseline.collect_baseline(tmp_path, ["va"])
    path = tmp_path / "cases/va.json"
    saved = json.loads(path.read_text())
    saved["source_sha256"] = "changed"
    path.write_text(json.dumps(saved), encoding="utf-8")
    with pytest.raises(ValueError, match="source"):
        baseline.collect_baseline(tmp_path, ["va"], resume=True)
    with pytest.raises(ValueError, match="resume"):
        baseline.collect_baseline(tmp_path, ["va"])


def test_failed_compilation_is_retained_and_returns_nonzero(tmp_path, monkeypatch):
    def fail(*_args):
        raise RuntimeError("compiler timed out")

    monkeypatch.setattr(baseline, "compiler_evidence", fail)
    report = baseline.collect_baseline(tmp_path, ["va", "s311"])
    assert report["exit_code"] != 0
    assert report["summary"]["failed"] == 2
    assert len(report["cases"]) == 2
    assert json.loads((tmp_path / "cases/va.json").read_text())["error"]


def test_explicit_correctness_subset_never_measures_performance(
    tmp_path, monkeypatch,
):
    calls = []

    def verify(_engine, original, candidate, contract, **kwargs):
        assert original == candidate == source("va")
        assert contract["case_id"] == "va"
        assert kwargs == {"measure_performance": False}
        calls.append("va")
        return {"validation_passed": True, "sanitizers": [], "results": []}

    monkeypatch.setattr(baseline, "run_tsvc_job", verify)
    baseline.collect_baseline(tmp_path, ["va", "s311"], verify_case_ids=["va"])
    assert calls == ["va"]
    case = json.loads((tmp_path / "cases/va.json").read_text())
    assert case["correctness"]["status"] == "passed"
    assert case["verifier_inputs_sha256"]


def test_current_stratum_requires_reports_from_both_compilers():
    report = [{"compiler": "GCC", "compile_ok": True,
               "loop_remarks": [{"kind": "not_vectorized"}]}]
    assert baseline.current_stratum(report) == "unresolved"


def test_missing_nested_loop_diagnostic_is_unresolved():
    reports = [{
        "compiler": compiler, "compile_ok": True,
        "loop_remarks": [{"kind": "not_vectorized"}],
        "loop_statuses": [{"kinds": ["not_vectorized"]}, {"kinds": []}],
    } for compiler in ("GCC", "Clang")]
    assert baseline.current_stratum(reports) == "unresolved"


def test_incomplete_checkpoint_cannot_silently_skip_work(tmp_path):
    baseline.collect_baseline(tmp_path, ["va"])
    path = tmp_path / "cases/va.json"
    saved = json.loads(path.read_text())
    saved["status"] = "unknown"
    path.write_text(json.dumps(saved), encoding="utf-8")
    with pytest.raises(ValueError, match="incomplete"):
        baseline.collect_baseline(tmp_path, ["va"], resume=True)


def test_resume_completes_remaining_selected_cases(tmp_path):
    first = baseline.collect_baseline(tmp_path, ["va", "s311"], max_cases=1)
    assert first["summary"]["pending"] == 1
    resumed = baseline.collect_baseline(tmp_path, ["va", "s311"], resume=True)
    assert resumed["exit_code"] == 0
    assert resumed["summary"]["complete"] == 2


def test_clang_assembly_scope_excludes_helper_and_scalar_arithmetic():
    assembly = """helper:
 vaddps %ymm0, %ymm1, %ymm2
 .size helper, .-helper
target: # @target
 vaddss %xmm0, %xmm1, %xmm2
 vmovups (%rax), %ymm0
 vmulps %ymm1, %ymm0, %ymm0
 .size target, .Lfunc_end-target
"""
    counts = baseline._assembly_counts(assembly, "target")
    assert counts["target_symbol_found"]
    assert counts["packed_compute_operation_count"] == 1
    assert counts["packed_data_operation_count"] == 2
