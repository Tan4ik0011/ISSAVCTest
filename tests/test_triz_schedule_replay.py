import hashlib
import json
import sqlite3
from contextlib import closing

import pytest

from eval.triz_schedule_replay import audit


def _identity(value):
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


@pytest.fixture
def archive(tmp_path):
    cases = []
    rows = []
    operations = []
    for case, choices in (
        ("s1", [(False, 5), (True, 1), (False, 10)]),
        ("s2", [(True, 8)]),
    ):
        source = _identity(case)
        proposals = []
        operations.append((f"{case}:description", "success", "{}", 1.0))
        for index, (confirmed, packed) in enumerate(choices):
            provider = (
                "eval.tsvc151.matrix_schedule_search_v3"
                if index == 0
                else "eval.tsvc151.matrix_family_tiles"
            )
            request = {"replacement": f"{case} replacement {index}"}
            proposal = {
                "provider": provider,
                "proposal_id": _identity(request),
                "request": request,
                "metadata": {"source_sha256": source},
            }
            proposals.append(proposal)
            candidate = _identity(proposal["proposal_id"])
            early = {
                "source_sha256": source,
                "candidate_sha256": candidate,
                "status": "no_counterexample",
                "executed": True,
            }
            phase = {"passed": confirmed}
            full = {
                "binding": {"source_sha256": source, "candidate_sha256": candidate},
                "mode": "strict",
                "native_status": "finished",
                "public_passed": True,
                "closed_passed": True,
                "accepted": False,
                "substantive_simd": False,
                "status": "pending_manual_review",
                "speed": {
                    "status": "confirmed" if confirmed else "not_confirmed",
                    "phase0": phase,
                    "phase1": phase,
                },
                "emission": {
                    "source": {"GCC": 1, "Clang": 1},
                    "candidate": {"GCC": packed, "Clang": packed},
                },
                "timings": {"0": [], "1": []},
            }
            rows.append(
                {
                    "case": case,
                    "proposal_id": proposal["proposal_id"],
                    "metadata": proposal["metadata"],
                    "candidate_sha256": candidate,
                    "novelty": {"status": "new", "source_sha256": source},
                    "early": early,
                    "full": full,
                }
            )
            operations.extend(
                (f"{case}:{stage}-{index}", "success", json.dumps(result), 2.0)
                for stage, result in (("early", early), ("full", full))
            )
        cases.append({"case": case, "source_sha256": source, "proposals": proposals})
    protocol = {
        "version": "family17-bounded-search-v1",
        "mode": "strict",
        "model_calls": 0,
        "cases": cases,
        "native_operations_cap": len(operations),
    }
    summary = {"cases": list(reversed(rows)), "model_calls": 0}
    (tmp_path / "protocol.json").write_text(json.dumps(protocol), encoding="utf-8")
    (tmp_path / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    with closing(sqlite3.connect(tmp_path / "native.sqlite3")) as ledger, ledger:
        ledger.execute("CREATE TABLE identity (value TEXT)")
        ledger.execute("CREATE TABLE calls (stage, status, response, seconds)")
        ledger.execute(
            "INSERT INTO identity VALUES (?)",
            (json.dumps({"binding": _identity(protocol), "limit": len(operations)}),),
        )
        ledger.executemany("INSERT INTO calls VALUES (?, ?, ?, ?)", operations)
    return tmp_path


def test_equal_caps_use_frozen_order_and_separate_acceptance(archive):
    report = audit(archive)
    assert report["legacy_only"]["timing_confirmed_cases"] == ["s2"]
    assert report["all_frozen"]["timing_confirmed_cases"] == ["s1", "s2"]
    assert report["all_frozen"]["correct_candidates"] == 4
    assert report["all_frozen"]["accepted_candidates"] == 0
    assert report["all_frozen"]["substantive_simd_candidates"] == 0
    assert report["all_frozen"]["native_operations_including_descriptions"] == 10
    first, second, third = report["caps"]
    assert first["expected_random_timing_cases_exact"] == "4/3"
    assert second["expected_random_timing_cases_exact"] == "5/3"
    assert third["expected_random_timing_cases_exact"] == "2"
    assert second["frozen"]["timing_confirmed_cases"] == ["s1", "s2"]
    assert second["packed_delta_order"]["timing_confirmed_cases"] == ["s2"]
    assert (
        second["frozen"]["candidate_checks"]
        == second["packed_delta_order"]["candidate_checks"]
    )
    assert report["packed_gain_gate"] == {"tp": 1, "fp": 2, "fn": 1, "tn": 0}


@pytest.mark.parametrize("edit", ["omit_result", "change_outcome", "change_order"])
def test_rejects_incomplete_or_inconsistent_archive(archive, edit):
    path = archive / ("protocol.json" if edit == "change_order" else "summary.json")
    value = json.loads(path.read_text(encoding="utf-8"))
    if edit == "omit_result":
        value["cases"].pop()
    elif edit == "change_outcome":
        value["cases"][0]["full"]["accepted"] = True
    else:
        value["cases"][0]["proposals"].reverse()
    path.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(ValueError, match="archive|ledger"):
        audit(archive)
