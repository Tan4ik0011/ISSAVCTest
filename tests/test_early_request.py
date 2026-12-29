import pytest

from eval.tsvc151 import early_request as request_module
from eval.tsvc151.model_call_ledger import CallLedger


def test_deadline_includes_preflight_and_prevents_generation(tmp_path, monkeypatch):
    ledger = CallLedger(tmp_path / "calls.db", binding="b")
    now = [0.0]
    seen = []

    def http(url, _payload=None, *, timeout):
        seen.append(timeout)
        now[0] += 3
        if url.endswith("/apply-template"):
            return {"prompt": "x"}
        if url.endswith("/tokenize"):
            return {"tokens": [1]}
        pytest.fail("Expired deadline allowed another HTTP request")

    monkeypatch.setattr(request_module.time, "time", lambda: now[0])
    monkeypatch.setattr(request_module.old, "http_json", http)
    with pytest.raises(ValueError, match="Wall time budget exhausted"):
        request_module.request(
            [], {"parameters": {"max_tokens": 1}, "tokens": 100}, ledger, "turn", 0, 5.0
        )
    assert seen == [5.0, 2.0]
    assert ledger.rows() == []
