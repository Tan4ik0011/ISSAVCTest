import json
import shutil
import sqlite3

from eval.tsvc151 import catalog_history as history


def ledger(root, folder, case="s124", call_id="one", status="reserved", **protocol):
    path = root / folder
    path.mkdir(parents=True)
    if case is not None:
        (path / "protocol.json").write_text(json.dumps({"case": case, **protocol}))
    with sqlite3.connect(path / "calls.sqlite3") as db:
        db.execute(
            "CREATE TABLE calls (call_id TEXT, request TEXT, response TEXT, status TEXT)"
        )
        db.execute(
            "INSERT INTO calls VALUES (?, ?, ?, ?)",
            (
                call_id,
                json.dumps({"max_tokens": 20, "messages": [{"content": "hi"}]}),
                json.dumps({"usage": {"total_tokens": 12}})
                if status == "success"
                else None,
                status,
            ),
        )
    return path


def snap(root):
    return history.snapshot(
        [
            {
                "id": "s124",
                "remaining_requests": 10,
                "budget_history_status": "available",
                "session_id": "registered",
            },
            {"id": "s128", "remaining_requests": 9, "budget_history_status": "available"},
        ],
        work_root=root,
        case_ids=("s124", "s128"),
    )


def test_deduplicates_copied_ledgers_and_counts_uncertain_calls(tmp_path):
    source = ledger(tmp_path, "real")
    shutil.copytree(source, tmp_path / "copied")
    ledger(tmp_path, "later", call_id="two", status="uncertain")
    result = snap(tmp_path)
    row = result["cases"]["s124"]
    assert row["direct_calls"] == 2
    assert row["remaining_requests"] == 8
    assert row["tokens_unknown_calls"] == 2
    assert row["tokens_known"] == 0
    assert row["tokens_reserved_lower_bound"] == 40
    assert result["audit"]["duplicate_calls"] == 1


def test_excludes_calibration_and_implementation_snapshots(tmp_path):
    ledger(tmp_path, "calibration", calibration={"source": "anything"})
    ledger(tmp_path, "implementation-snapshot/copy", call_id="copy")
    assert snap(tmp_path)["cases"]["s124"]["direct_calls"] == 0


def test_conflicting_call_identity_quarantines_only_affected_cases(tmp_path):
    ledger(tmp_path, "a")
    ledger(tmp_path, "b", case="s128")
    result = snap(tmp_path)
    assert all(
        r["quarantined"] and r["remaining_requests"] == 0 for r in result["cases"].values()
    )


def test_missing_protocol_quarantines_inferred_case_without_reset(tmp_path):
    ledger(tmp_path, "repair/s124/missing", case=None)
    result = snap(tmp_path)
    assert result["cases"]["s124"]["quarantined"]
    assert result["cases"]["s124"]["remaining_requests"] == 0
    assert result["cases"]["s128"]["remaining_requests"] == 9


def test_usage_known_and_ui_session_not_double_counted(tmp_path):
    ledger(tmp_path, "real", status="success")
    session = ledger(tmp_path, "session", call_id="ui", session_id="registered")
    # A protocol explicitly referring to a registered UI session is already in UI totals.
    result = snap(tmp_path)
    assert session.exists()
    assert result["cases"]["s124"]["direct_calls"] == 1
    assert result["cases"]["s124"]["tokens_known"] == 12
    assert result["cases"]["s124"]["tokens_unknown_calls"] == 0


def test_registered_missing_run_is_not_silently_forgotten(tmp_path):
    (tmp_path / "value-trace-history.json").write_text(
        json.dumps(
            {
                "runs": [
                    {"path": str(tmp_path / "s124" / "removed"), "protocol_sha256": "lost"}
                ]
            }
        )
    )
    result = snap(tmp_path)
    assert result["cases"]["s124"]["quarantined"]
    assert result["cases"]["s128"]["remaining_requests"] == 9


def test_unattributed_ledger_reported_and_missing_ui_row_quarantined(tmp_path):
    ledger(tmp_path, "unattributed", case=None)
    result = history.snapshot(
        [
            {
                "id": "s124",
                "remaining_requests": 10,
                "budget_history_status": "available",
                "session_id": "registered",
            }
        ],
        work_root=tmp_path,
        case_ids=("s124", "s128"),
    )
    assert result["audit"]["unattributed"]
    assert result["cases"]["s128"]["quarantined"]


def test_registered_existing_protocol_missing_ledger_quarantines(tmp_path):
    folder = tmp_path / "s124" / "run"
    folder.mkdir(parents=True)
    protocol = {"case": "s124"}
    (folder / "protocol.json").write_text(json.dumps(protocol))
    (tmp_path / "value-trace-history.json").write_text(
        json.dumps(
            {
                "runs": [
                    {"path": str(folder), "protocol_sha256": history._identity(protocol)}
                ]
            }
        )
    )
    assert snap(tmp_path)["cases"]["s124"]["quarantined"]


def test_unknown_ui_status_is_not_trusted(tmp_path):
    result = history.snapshot(
        [{"id": "s124", "remaining_requests": 10}], work_root=tmp_path, case_ids=("s124",)
    )
    assert result["cases"]["s124"]["remaining_requests"] == 0
    assert result["cases"]["s124"]["quarantined"]


def test_identical_preledger_requests_are_separate_paid_calls(tmp_path):
    folder = tmp_path / "proof-before-code-20261110" / "9b"
    folder.mkdir(parents=True)
    for stage in ("plan", "code"):
        (folder / (stage + "-request.json")).write_text(json.dumps({"messages": ["same"]}))
    result = history.snapshot(
        [{"id": "s271", "remaining_requests": 20, "budget_history_status": "available"}],
        work_root=tmp_path,
        case_ids=("s271",),
    )
    assert result["cases"]["s271"]["direct_calls"] == 2


def test_legacy_batch_parent_protocol_and_ledger_binding(tmp_path):
    folder = ledger(tmp_path, "batch/cases/s124", case=None)
    row = {"case": "s124", "source_sha256": "source", "max_calls": 2}
    protocol = {"version": "qwen9b-tsvc2-30-explain-code-v1", "cases": [row]}
    protocol["sha256"] = history._identity(protocol)
    (tmp_path / "batch" / "protocol.json").write_text(json.dumps(protocol))
    binding = {
        "binding": history._identity({"protocol": protocol["sha256"], "source": "source"}),
        "version": 1,
        "limit": 2,
    }
    with sqlite3.connect(folder / "calls.sqlite3") as db:
        db.execute("CREATE TABLE identity (value TEXT)")
        db.execute("INSERT INTO identity VALUES (?)", (json.dumps(binding),))
    result = snap(tmp_path)
    assert result["cases"]["s124"]["direct_calls"] == 1
    assert not result["cases"]["s124"]["quarantined"]
    with sqlite3.connect(folder / "calls.sqlite3") as db:
        db.execute("UPDATE identity SET value=?", ("{}",))
    assert snap(tmp_path)["cases"]["s124"]["quarantined"]


def test_catalog_night_registry_missing_paid_ledger_but_zero_budget_allowed(tmp_path):
    tasks = []
    for case, calls in [("s124", 2), ("s128", 0)]:
        folder = tmp_path / "night" / case
        folder.mkdir(parents=True)
        protocol = {"case": case, "calls": calls}
        (folder / "protocol.json").write_text(json.dumps(protocol))
        tasks.append(
            {
                "case": case,
                "directory": case,
                "calls": calls,
                "protocol_sha256": history._identity(protocol),
            }
        )
    (tmp_path / "night" / "catalog-night.json").write_text(
        json.dumps({"version": "tsvc-catalog-night-v1", "tasks": tasks})
    )
    (tmp_path / "catalog-night-history.json").write_text(
        json.dumps({"runs": [{"path": str(tmp_path / "night")}]})
    )
    result = snap(tmp_path)
    assert result["cases"]["s124"]["quarantined"]
    assert not result["cases"]["s128"]["quarantined"]
