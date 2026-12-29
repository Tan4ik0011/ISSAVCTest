import copy
import json
import time

from eval.tsvc151 import trace_reference_repair as continuation
from eval.tsvc151.model_call_ledger import CallLedger


def test_direct_profile_preserves_sampler_model_and_context():
    parent = {"temperature": 0.6, "top_p": 0.95, "seed": 17, "max_tokens": 6144}
    parameters = continuation.direct_parameters(parent)
    assert parameters["temperature"] == 0.6 and parameters["seed"] == 17
    assert parameters["max_tokens"] == 2048
    assert parameters["chat_template_kwargs"] == {"enable_thinking": False}
    assert parameters["response_format"] == {"type": "json_object"}
    assert parent["max_tokens"] == 6144
    assert continuation.CAPS == {
        **continuation.base.previous.LIMITS,
        "compilation_requests": 14,
    }


def test_compaction_preserves_actual_strings_and_mask_bits_without_float_math():
    trace = {
        "input_recipe": {"n": 40},
        "compiler": "GCC",
        "byte_order": "little",
        "initial_buffers": {
            "b": {"values": ["-0", "nan"], "object_bytes_hex": ["00000080", "0000c07f"]}
        },
        "source_conditions": [{"value": False, "index": 0}, {"value": True, "index": 1}],
        "candidate_values": [
            {
                "name": "mask",
                "lane0": {"decimal": "-nan", "uint32_hex": "ffffffff"},
                "uint32_hex": ["ffffffff"] * 8,
                "lane_count": 8,
            }
        ],
        "outputs": [{"values": ["-0", "1"], "uint32_hex": ["80000000", "3f800000"]}],
    }
    old = copy.deepcopy(trace)
    compact = continuation.compact_trace(trace)
    assert trace == old
    assert compact["initial_buffers"]["b"]["values"] == ["-0"]
    assert compact["candidate_values"][0]["lane0"]["decimal"] == "-nan"
    assert compact["candidate_values"][0]["uint32_hex"] == ["ffffffff"] * 8
    assert compact["outputs"][0]["uint32_hex"] == ["80000000"]


def test_current_bad_patch_is_not_replaced_by_historical_trace_or_old_claim():
    context = {
        "initial_patch_id": "old-traced-id",
        "runtime_trace": {"input_recipe": {"n": 40}},
        "initial_failure": {"status": "memory_error", "counterexample": {"offset": -4}},
        "prior_model_assumptions_unverified": {"dependencies": ["old assumption"]},
        "compiler_reference": {"header_sha256": "primary-header", "entries": []},
    }
    current = {
        "patch_id": "latest-bad-id",
        "request": {
            "claim": "old wrong claim",
            "region_id": "r",
            "replacement": "store(&a[j]);",
        },
    }
    message = continuation.messages(context, current, [], {"model_calls": 2})
    packet = json.loads(message[-1]["content"])
    assert packet["runtime_trace_applies_to_current"] is False
    assert packet["current_saved_proposal"]["replacement"] == "store(&a[j]);"
    assert packet["initial_failure"]["status"] == "memory_error"
    assert "old wrong claim" not in json.dumps(message)
    assert "old assumption" not in json.dumps(message)
    assert packet["compiler_reference"]["header_sha256"] == "primary-header"


def test_request_tokenizes_same_template_kwargs_and_replays_without_dispatch(
    tmp_path, monkeypatch
):
    protocol = {
        "context_tokens": 24576,
        "tokens": 13391,
        "model": "m",
        "model_path": "weights",
        "parameters": continuation.direct_parameters({"temperature": 0.6}),
    }
    ledger = CallLedger(tmp_path / "calls.sqlite3", binding="b", limit=2)
    messages = [{"role": "user", "content": "question"}]
    calls = []

    def http(url, payload=None, timeout=30):
        calls.append((url, payload, timeout))
        if url.endswith("/apply-template"):
            assert payload["chat_template_kwargs"] == {"enable_thinking": False}
            return {"prompt": "closed think block"}
        if url.endswith("/tokenize"):
            return {"tokens": [1, 2, 3]}
        if url.endswith("/props"):
            return {
                "model_alias": "m",
                "model_path": "weights",
                "default_generation_settings": {"n_ctx": 24576},
            }
        if url.endswith("/slots"):
            return []
        assert payload["chat_template_kwargs"] == {"enable_thinking": False}
        return {"choices": [{"message": {"content": "{}"}}], "usage": {"total_tokens": 4}}

    monkeypatch.setattr(continuation.base.old, "http_json", http)
    result = continuation.request(messages, protocol, ledger, "turn0", 0, time.time() + 60)
    before = len(calls)
    assert (
        continuation.request(messages, protocol, ledger, "turn0", 0, time.time() - 1)
        == result
    )
    assert len(calls) == before


def test_initialize_imports_trace_with_zero_native_cost_and_retains_bad_current(
    tmp_path, monkeypatch
):
    source = "immutable original"
    current = {
        "patch_id": "bad-current",
        "candidate_sha256": "bad-bytes",
        "request": {"region_id": "region", "replacement": "store(&a[j]);"},
    }
    saved = {
        "status": "traced",
        "fidelity_passed": True,
        "binding": {
            "candidate_sha256": "old-traced-bytes",
            "source_sha256": continuation.base.previous.digest(source),
        },
        "feedback": {"input_recipe": {"n": 40}},
        "compiler_invocations": 24,
        "runtime_invocations": 6,
        "experiments_executed": 1,
    }
    path = tmp_path / "diagnostic/sealed/result.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(saved), encoding="utf-8")
    protocol = {
        "parent_proposal": current,
        "source_sha256": saved["binding"]["source_sha256"],
        "cached_diagnostic_result_sha256": continuation.base.file_sha(path),
        "trace_origin_candidate_sha256": "old-traced-bytes",
        "trace_origin_patch_id": "old-traced-id",
        "task_contract": {},
        "compiler_reference": {"header_sha256": "header"},
    }

    class Tools:
        def __init__(self, *_args):
            pass

        def get_patch(self, patch_id):
            assert patch_id == "bad-current"
            return current

        def get_result(self, _patch_id):
            return {"status": "memory_error", "counterexample": {"offset": -4}}

        def describe(self):
            return {
                "function": source,
                "environment_declarations": [],
                "regions": [{"region_id": "region"}],
            }

    monkeypatch.setattr(continuation, "RepairPatchTools", Tools)
    monkeypatch.setattr(continuation, "verify_seal", lambda _path: None)
    ledger = CallLedger(tmp_path / "tools.sqlite3", binding="binding", limit=2)
    context, selected, diagnostic = continuation.initialize(
        tmp_path, source, protocol, ledger, time.time() - 60
    )
    assert selected == current and context["initial_failure"]["status"] == "memory_error"
    assert context["initial_patch_id"] == "old-traced-id"
    assert diagnostic["compiler_invocations"] == diagnostic["runtime_invocations"] == 0
    assert diagnostic["experiments_executed"] == 0
    assert diagnostic["origin_diagnostic_cost"]["compiler_invocations"] == 24
