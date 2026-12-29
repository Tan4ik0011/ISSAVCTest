from concurrent.futures import ThreadPoolExecutor

import pytest

from eval.tsvc151.model_call_ledger import CallLedger


def test_reservation_survives_restart_and_never_reissues_uncertain_call(tmp_path):
    path = tmp_path / "calls.sqlite3"
    ledger = CallLedger(path, binding="source-contract", limit=2)
    call = ledger.reserve("plan", {"messages": ["original"]})
    restarted = CallLedger(path, binding="source-contract", limit=2)
    with pytest.raises(ValueError, match="already reserved"):
        restarted.reserve("plan", {"messages": ["original"]})
    assert restarted.rows()[0]["call_id"] == call
    assert len(restarted.rows()) == 1


def test_timeout_is_spent_and_cannot_be_refunded(tmp_path):
    ledger = CallLedger(tmp_path / "calls.sqlite3", binding="frozen", limit=2)
    call = ledger.reserve("plan", {"x": 1})
    ledger.finish(call, status="uncertain", error="timeout", seconds=1.5)
    ledger.reserve("code", {"x": 2})
    with pytest.raises(ValueError, match="budget"):
        ledger.reserve("third", {"x": 3})
    with pytest.raises(ValueError, match="terminal"):
        ledger.finish(call, status="success", response={"late": True}, seconds=2)


def test_only_one_worker_can_reserve_last_slot(tmp_path):
    ledger = CallLedger(tmp_path / "calls.sqlite3", binding="frozen", limit=1)

    def reserve(stage):
        try:
            return ledger.reserve(stage, {"stage": stage})
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = list(pool.map(reserve, ["plan", "code"]))
    assert sum(call is not None for call in calls) == 1
    assert len(ledger.rows()) == 1


def test_new_identity_or_limit_cannot_reset_existing_budget(tmp_path):
    path = tmp_path / "calls.sqlite3"
    CallLedger(path, binding="one", limit=2)
    with pytest.raises(ValueError, match="identity"):
        CallLedger(path, binding="two", limit=2)
    with pytest.raises(ValueError, match="identity"):
        CallLedger(path, binding="one", limit=3)


def test_saved_success_is_bound_to_exact_payload_and_returned_without_reserving(tmp_path):
    ledger = CallLedger(tmp_path / "calls.sqlite3", binding="frozen", limit=2)
    payload = {"messages": [{"role": "user", "content": "plan"}]}
    call = ledger.reserve("plan", payload)
    response = {"choices": [{"message": {"content": "answer"}}]}
    ledger.finish(call, status="success", response=response, seconds=3)
    assert ledger.success("plan", payload) == response
    with pytest.raises(ValueError, match="payload"):
        ledger.success("plan", {"different": "source"})
    assert len(ledger.rows()) == 1
