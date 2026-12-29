import json

import pytest

from eval import triz_qwen_choice as pilot
from eval.tsvc151.model_call_ledger import CallLedger


def test_model_sees_only_opaque_labels_and_source_code():
    candidates = [
        {"code": f"candidate {i}", "proposal_id": f"id{i}", "speed": i * 2}
        for i in range(3)
    ]
    payload, mapping = pilot.build_payload("s1115", "original code", candidates)
    packet = json.loads(payload["messages"][1]["content"])
    assert packet["original_code"] == "original code"
    assert set(mapping) == {"A", "B", "C"}
    assert {row["code"] for row in packet["candidate_kernels"]} == {
        candidate["code"] for candidate in candidates
    }
    assert all(set(row) == {"choice_id", "code"} for row in packet["candidate_kernels"])
    assert pilot.build_payload("s1115", "original code", candidates) == (payload, mapping)


@pytest.mark.parametrize(
    "content, finish_reason",
    [
        ('{"choice_id":"Z","reason":"code"}', "stop"),
        ('{"choice_id":"A","reason":"code"}', "length"),
        ('{"choice_id":"A","choice_id":"B","reason":"code"}', "stop"),
        ('[["choice_id", "A"], ["reason", "code"]]', "stop"),
    ],
)
def test_invalid_choice_is_not_scored(content, finish_reason):
    reply = {"choices": [{"finish_reason": finish_reason, "message": {"content": content}}]}
    with pytest.raises(ValueError):
        pilot.parse_choice(reply, {"A": {}, "B": {}})


def test_uncertain_dispatch_spends_slot_and_cannot_be_reissued(tmp_path, monkeypatch):
    requests = []

    def http(url, data=None, timeout=8):
        assert timeout > 0
        if url.endswith("/apply-template"):
            return {"prompt": "test"}
        if url.endswith("/tokenize"):
            return {"tokens": [0]}
        requests.append((url, data))
        raise TimeoutError("timeout")

    monkeypatch.setattr(pilot, "http_json", http)
    monkeypatch.setattr(pilot, "_service", dict)
    packet = {"payload": {"messages": [], "chat_template_kwargs": {}}}
    ledger = CallLedger(tmp_path / "calls.sqlite3", binding="test", limit=1)
    with pytest.raises(RuntimeError, match="response uncertain"):
        pilot.dispatch(packet, ledger, {})
    assert ledger.rows()[0]["status"] == "uncertain"
    with pytest.raises(ValueError, match="already reserved"):
        pilot.dispatch(packet, ledger, {})
    assert len(requests) == 1
