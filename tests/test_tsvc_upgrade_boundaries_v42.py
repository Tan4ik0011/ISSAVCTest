import importlib
import json
import sys

import pytest

from Backend import tsvc_commands
from Backend.numerical_contract import contract
from Backend.session_store import SessionConflict

gate = importlib.import_module("work.tsvc151-20261011.public_special_gate")
qualifier = importlib.import_module("work.tsvc151-20261011.qualify")


def test_old_frozen_study_cannot_enqueue_resume_after_implementation_change(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("TSVC_STUDY_DIR", str(tmp_path))
    (tmp_path / "tolerance").mkdir()
    (tmp_path / "tolerance/run-state.json").write_text(
        json.dumps({"implementation_sha256": "old"})
    )
    monkeypatch.setattr("Backend.evidence_study.implementation_hash", lambda: "new")
    with pytest.raises(SessionConflict, match="прежней реализации"):
        tsvc_commands.require_compatible_implementation("tolerance", "resume")
    assert tsvc_commands.require_compatible_implementation("tolerance", "pause") is None


def test_public_gate_passes_the_same_frozen_tolerance_to_policy_and_runner(monkeypatch):
    seen = []
    monkeypatch.setattr(
        gate,
        "validate_candidate",
        lambda _a, _b, **kw: seen.append(kw["numerical_contract"]),
    )
    monkeypatch.setattr(gate, "source_case", lambda _source: {"minimum_n": 40})
    monkeypatch.setattr("Backend.tsvc_context.contract", lambda _source: {})

    def run(_engine, _source, _candidate, _harness, numeric, **kwargs):
        seen.append(numeric)
        assert kwargs["independent_specials"] and not kwargs["measure_performance"]
        return {
            "validation_passed": False,
            "numerical_contract": numeric,
            "sanitizers": [],
            "results": [],
        }

    monkeypatch.setattr("Backend.numerical_tsvc.run", run)
    result = gate.audit("source", "candidate", "tolerance")
    assert seen == [contract("tolerance")] * 2
    assert result["numerical_contract"] == seen[0]


def test_closed_qualification_passes_contract_before_execution(tmp_path, monkeypatch):
    files = [tmp_path / name for name in ("source.cpp", "candidate.cpp", "result.json")]
    files[0].write_text("source")
    files[1].write_text("candidate")
    seen = []
    monkeypatch.setattr(
        sys, "argv", ["qualify", *map(str, files), "--numerical-mode", "tolerance"]
    )
    monkeypatch.setattr(
        qualifier,
        "validate_candidate",
        lambda _a, _b, **kw: seen.append(kw["numerical_contract"]),
    )
    monkeypatch.setattr(qualifier, "contract", lambda _source: {})

    def run(_engine, _source, _candidate, _harness, numeric, **kwargs):
        seen.append(numeric)
        assert kwargs["heldout_count"] == 256 and not kwargs["measure_performance"]
        return {
            "validation_passed": False,
            "sanitizers": [],
            "results": [],
            "verification_matrix": {"case_ids": []},
        }

    monkeypatch.setattr("Backend.numerical_tsvc.run", run)
    qualifier.main()
    assert seen == [contract("tolerance")] * 2
    assert json.loads(files[2].read_text())["passed"] is False


def test_tolerance_special_failure_guidance_does_not_reintroduce_exact_tree_ban():
    report = {
        "numerical_contract": contract("tolerance"),
        "reports": [
            {
                "config": "Clang",
                "cases": [
                    {
                        "valid": False,
                        "case_id": "public",
                        "counterexample": {"first_actual": "-0", "first_expected": "+0"},
                    }
                ],
            }
        ],
    }
    note = gate.rejection_note(report)
    assert (
        "reassociation is allowed" in note
        and "exact floating-point expression trees" not in note
    )
    del report["numerical_contract"]
    assert "exact floating-point expression trees" in gate.rejection_note(report)
