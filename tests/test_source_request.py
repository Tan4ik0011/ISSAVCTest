import copy
import json

import pytest

from eval.tsvc151 import source_request
from eval.tsvc151.model_call_ledger import CallLedger


def protocol(**updates):
    return {
        "context_tokens": 24576,
        "tokens": 60000,
        "parameters": {"max_tokens": 6144},
        **updates,
    }


def server(monkeypatch, *, count=10483, context=24576, generation_error=None):
    calls = []

    def http(url, payload=None, *, timeout):
        calls.append((url, payload, timeout))
        if url.endswith("/apply-template"):
            return {"prompt": "rendered"}
        if url.endswith("/tokenize"):
            return {"tokens": [1] * count}
        if url.endswith("/props"):
            return {
                "model_alias": source_request.old.MODEL,
                "model_path": source_request.old.MODEL_PATH,
                "default_generation_settings": {"n_ctx": context},
            }
        if url.endswith("/slots"):
            return [{"is_processing": False}]
        if url.endswith("/v1/chat/completions"):
            if generation_error:
                raise generation_error
            return {"choices": [{"message": {"content": "{}"}}]}
        pytest.fail("Unexpected endpoint " + url)

    monkeypatch.setattr(source_request.old, "http_json", http)
    monkeypatch.setattr(source_request.time, "time", lambda: 0.0)
    return calls


def test_explicit_24k_context_allows_real_pilot_request_above_16k(tmp_path, monkeypatch):
    calls = server(monkeypatch)
    ledger = CallLedger(tmp_path / "calls.db", binding="source", limit=6)
    result = source_request.request([], protocol(), ledger, "turn-0", 23856, 1800)
    assert result["choices"][0]["message"]["content"] == "{}"
    assert calls[-1][0].endswith("/v1/chat/completions")
    assert ledger.rows()[0]["status"] == "success"


@pytest.mark.parametrize("context", [None, True, 0, -1, "24576"])
def test_context_is_explicit_validated_protocol_setting(tmp_path, monkeypatch, context):
    calls = server(monkeypatch)
    ledger = CallLedger(tmp_path / "calls.db", binding="source")
    with pytest.raises(ValueError, match="context_tokens"):
        source_request.request([], protocol(context_tokens=context), ledger, "x", 0, 10)
    assert calls == []
    assert ledger.rows() == []


def test_different_server_context_is_not_silently_accepted(tmp_path, monkeypatch):
    calls = server(monkeypatch, context=16384)
    ledger = CallLedger(tmp_path / "calls.db", binding="source")
    with pytest.raises(RuntimeError, match="Wrong model or context"):
        source_request.request([], protocol(), ledger, "x", 0, 10)
    assert not any(url.endswith("/v1/chat/completions") for url, *_ in calls)
    assert ledger.rows() == []


@pytest.mark.parametrize(
    "count,used,error",
    [(19000, 0, "Context token budget"), (10483, 50000, "Total token budget")],
)
def test_context_and_total_budgets_are_distinct(tmp_path, monkeypatch, count, used, error):
    calls = server(monkeypatch, count=count)
    ledger = CallLedger(tmp_path / "calls.db", binding="source")
    with pytest.raises(ValueError, match=error):
        source_request.request([], protocol(), ledger, "x", used, 10)
    assert not any(url.endswith("/v1/chat/completions") for url, *_ in calls)
    assert ledger.rows() == []


def test_absolute_deadline_covers_every_preflight(tmp_path, monkeypatch):
    ledger = CallLedger(tmp_path / "calls.db", binding="source")
    now = [0.0]
    timeouts = []

    def http(url, _payload=None, *, timeout):
        timeouts.append(timeout)
        now[0] += 3
        if url.endswith("/apply-template"):
            return {"prompt": "x"}
        if url.endswith("/tokenize"):
            return {"tokens": [1]}
        pytest.fail("Deadline already expired")

    monkeypatch.setattr(source_request.old, "http_json", http)
    monkeypatch.setattr(source_request.time, "time", lambda: now[0])
    with pytest.raises(ValueError, match="Wall time budget"):
        source_request.request([], protocol(), ledger, "x", 0, 5)
    assert timeouts == [5.0, 2.0]
    assert ledger.rows() == []


def test_uncertain_model_call_cannot_be_reissued(tmp_path, monkeypatch):
    calls = server(monkeypatch, generation_error=TimeoutError("lost connection"))
    ledger = CallLedger(tmp_path / "calls.db", binding="source", limit=6)
    with pytest.raises(RuntimeError, match="automatic retry forbidden"):
        source_request.request([], protocol(), ledger, "x", 0, 10)
    assert ledger.rows()[0]["status"] == "uncertain"
    attempted = len(calls)
    with pytest.raises(ValueError, match="audit before retry"):
        source_request.request([], protocol(), ledger, "x", 0, 10)
    assert len(calls) == attempted


def test_successful_replay_needs_no_second_http_request(tmp_path, monkeypatch):
    calls = server(monkeypatch)
    ledger = CallLedger(tmp_path / "calls.db", binding="source")
    response = source_request.request([], protocol(), ledger, "x", 0, 10)
    attempted = len(calls)
    assert source_request.request([], protocol(), ledger, "x", 0, 10) == response
    assert len(calls) == attempted


def test_diagnostics_are_bounded_without_mutating_exact_counterexample():
    witness = {
        "inputs": [{"n": 40, "a": ["80000000"] * 40}],
        "expected_bits": "80000000",
        "actual_bits": "00000000",
        "patch_id": "source-patch-1",
    }
    raw = {
        "status": "counterexample",
        "reports": [
            {"diagnostics": "HEAD" + "x" * 9000 + "TAIL", "counterexample": witness}
        ],
        "artifact_directory": "work/experiment/turn-0",
    }
    before = copy.deepcopy(raw)
    bounded = source_request.bounded_feedback(raw, diagnostic_chars=200)
    assert len(bounded["reports"][0]["diagnostics"]) <= 200
    assert bounded["reports"][0]["diagnostics"].startswith("HEAD")
    assert bounded["reports"][0]["diagnostics"].endswith("TAIL")
    assert bounded["reports"][0]["counterexample"] == witness
    assert bounded["artifact_directory"] == raw["artifact_directory"]
    assert bounded["feedback_truncations"][0]["original_characters"] == 9008
    assert raw == before
    assert source_request.bounded_feedback(bounded, diagnostic_chars=200) == bounded


def test_history_keeps_counterexample_action_but_not_unrelated_code_or_reasoning():
    context = 'SOURCE: return "exact source";\nCONTRACT: signed-zero is observable'
    witness = {"inputs": [{"a": "80000000"}], "expected_bits": "80000000"}
    history = [
        {
            "turn": 0,
            "action": {"action": "hypothesis", "proposed": "old code" * 900},
            "patch_id": "discarded",
            "result": {"status": "no_counterexample"},
            "reasoning_content": "private reasoning" * 900,
        },
        {
            "turn": 1,
            "action": {
                "action": "hypothesis",
                "claim": "This replacement preserves inactive lanes",
                "replacement": "for(int i=0;i<n;++i) a[i]+=0.0f;",
            },
            "patch_id": "p0",
            "result": {"status": "counterexample", "counterexample": witness},
            "reasoning_content": "private reasoning" * 900,
        },
        {
            "turn": 2,
            "action": {"action": "lookup", "name": "_mm256_blendv_ps"},
            "result": {"status": "found", "reports": [{"diagnostics": "x" * 10000}]},
            "remaining": {"model_calls": 4, "candidates": 4},
            "patch_id": "p1",
        },
    ]
    before = copy.deepcopy(history)
    messages = source_request.build_messages("SYSTEM", context, history)
    assert messages[:2] == [
        {"role": "system", "content": "SYSTEM"},
        {"role": "user", "content": context},
    ]
    memory = json.loads(messages[2]["content"])
    assert memory["earlier_attempts"][1]["patch_id"] == "p0"
    assert memory["preserved_counterexample"]["evidence"][0]["counterexample"] == witness
    assert memory["preserved_counterexample"]["action"] == history[1]["action"]
    assert json.loads(messages[-2]["content"]) == history[-1]["action"]
    feedback = json.loads(messages[-1]["content"])
    assert feedback["remaining"] == history[-1]["remaining"]
    assert feedback["patch_id"] == "p1"
    assert "old code" not in json.dumps(messages)
    assert "private reasoning" not in json.dumps(messages)
    assert history == before


@pytest.mark.parametrize("next_status", ["found", "no_counterexample"])
def test_failing_replacement_claim_and_source_survive_later_unrelated_result(next_status):
    failing_action = {
        "action": "hypothesis",
        "claim": "The inactive source value can be preserved by adding zero",
        "region_id": "loop-0",
        "replacement": "for(int i=0;i<n;++i){ a[i] += 0.0f; }",
    }
    source_binding = {"source_sha256": "a" * 64, "case": "s271"}
    witness = {
        "inputs": [{"n": 40, "a": ["80000000"] * 40}],
        "expected_bits": "80000000",
        "actual_bits": "00000000",
    }
    history = [
        {
            "turn": 0,
            "action": failing_action,
            "result": {
                "status": "counterexample",
                "patch_id": "failed-patch",
                "source_sha256": "a" * 64,
                "binding": source_binding,
                "reports": [{"counterexample": witness}],
            },
            "remaining": {"model_calls": 5},
            "model_reply_sha256": "c" * 64,
            "charged": True,
            "dispatched": True,
        },
        {
            "turn": 1,
            "action": {"action": "lookup", "name": "_mm256_blendv_ps"}
            if next_status == "found"
            else {
                "action": "hypothesis",
                "claim": "Another idea",
                "replacement": "a[0]=b[0];",
            },
            "result": {"status": next_status, "patch_id": "different-patch"},
            "remaining": {"model_calls": 4},
            "model_reply_sha256": "d" * 64,
            "charged": True,
            "dispatched": True,
        },
    ]
    before = copy.deepcopy(history)
    messages = source_request.build_messages("system", "fixed SOURCE", history)
    retained = json.loads(messages[2]["content"])["preserved_counterexample"]
    assert retained["action"] == failing_action
    assert retained["patch_id"] == "failed-patch"
    assert retained["source_origin"]["source_sha256"] == "a" * 64
    assert retained["source_origin"]["binding"] == source_binding
    assert retained["evidence"][0]["counterexample"] == witness
    assert json.loads(messages[-1]["content"])["patch_id"] == "different-patch"
    assert history == before


def test_latest_counterexample_is_not_duplicated_in_history_memory():
    latest = {
        "turn": 0,
        "action": {"action": "hypothesis", "patch_id": "p0"},
        "result": {"status": "counterexample", "counterexample": {"inputs": ["80000000"]}},
        "remaining": {"model_calls": 5},
    }
    messages = source_request.build_messages("system", {"source": "SOURCE"}, [latest])
    assert len(messages) == 4
    assert json.loads(messages[-1]["content"])["result"] == latest["result"]
