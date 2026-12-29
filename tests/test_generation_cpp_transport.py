"""The optional TSVC JSON envelope is explicit and preserves saved model bytes."""

import copy
import json
import re

import pytest

from Backend.config import Settings
from Backend.generation_client import SCHEMA, GenerationClient, GenerationError
from Backend.tsvc_context import ROOT, split_context


def original():
    return (ROOT / "eval/tsvc151/sources/va.cpp").read_text(encoding="utf-8")


def task(**updates):
    environment, source = split_context(original())
    return {
        "MODEL_INTERFACE": "cpp_dialogue_v1",
        "SOURCE": source,
        "IMMUTABLE_ENVIRONMENT": environment,
        "CONTRACT": {
            "order_policy": "No reassociation or FMA; preserve exact SOURCE order"
        },
        "SEARCH_OBJECTIVE": "simd_transformation",
        "GENERATION_PLAN": {"route": "source_refactor"},
        **updates,
    }


def prompt(**updates):
    return GenerationClient.structured_cpp_prompt(
        GenerationClient.format_prompt("Generate. ", task(**updates))
    )


def reply(raw, *, marker="json_cpp_v1", finish="stop"):
    result = {"raw_response": raw, "finish_reason": finish, "usage": {"total_tokens": 5}}
    if marker is not None:
        result["cpp_transport"] = marker
    return result


def object_reply(function=None, **updates):
    return json.dumps(
        {
            "replacement_function": function or split_context(original())[1].strip(),
            "required_headers": [],
            "explanation": "",
            **updates,
        }
    )


def test_optional_transport_preserves_entire_task_data_and_is_idempotent():
    payload = task()
    saved = copy.deepcopy(payload)
    marked = GenerationClient.structured_cpp_prompt(
        GenerationClient.format_prompt("", payload)
    )
    data = GenerationClient.prompt_data(marked)
    assert data.pop("CPP_OUTPUT_TRANSPORT") == "json_cpp_v1"
    assert data == saved == payload
    assert GenerationClient.structured_cpp_prompt(marked) == marked
    assert GenerationClient.output_format(marked) == "json_cpp_v1"


def test_saved_messages_and_schema_are_exactly_the_request_transport():
    client = GenerationClient(
        Settings(generation_cpp_transport="json", llm_api_url="local")
    )
    marked = prompt()
    expected_messages = client.messages(marked)
    expected_schema = client.response_schema(marked)
    sent = []
    raw = " \n" + object_reply() + "\n "

    def post(_url, body):
        sent.append(body)
        return {
            "choices": [
                {
                    "message": {"content": raw, "reasoning_content": "separate"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"total_tokens": 5},
        }

    client._json = post
    generated = client.generate(marked)
    assert sent[0]["messages"] == expected_messages
    assert sent[0]["response_format"]["schema"] == expected_schema
    assert generated["cpp_transport"] == "json_cpp_v1"
    assert generated["raw_response"] == raw
    assert generated["reasoning_content"] == "separate"
    joined = "\n".join(message["content"] for message in expected_messages)
    assert "json_cpp_v1" in joined and "replacement_function" in joined
    assert "No JSON" not in expected_messages[0]["content"]
    assert split_context(original())[1] in joined


def test_schema_uses_standard_json_string_and_empty_explanation():
    schema = GenerationClient.response_schema(prompt())
    assert schema["properties"]["replacement_function"] == (
        SCHEMA["properties"]["replacement_function"]
    )
    assert "pattern" not in schema["properties"]["replacement_function"]
    assert schema["properties"]["explanation"]["const"] == ""
    schema["properties"]["replacement_function"]["minLength"] = 900
    assert SCHEMA["properties"]["replacement_function"]["minLength"] == 1


def test_postparse_function_validator_has_anchored_signature_and_ascii_body():
    pattern = GenerationClient._cpp_function_pattern(
        GenerationClient.prompt_data(prompt())
    )
    assert pattern.startswith("^") and pattern.endswith("$")
    function = (
        "float va(int n, void* arg_info) {\n  tsvc_observed_scalar=0.;\n  return 0.;\n}"
    )
    assert re.fullmatch(pattern, function)
    assert not re.fullmatch(pattern, "Let's analyze this first.\n" + function)
    assert not re.fullmatch(pattern, function[:-1])
    assert not re.fullmatch(pattern, function.replace("va(", "other("))


def test_marked_json_preserves_function_headers_and_raw_exactly():
    function = (
        "float va(int n, void* arg_info) {\n  tsvc_observed_scalar=0.;\n  return 0.;\n}"
    )
    raw = object_reply(function, required_headers=["immintrin.h"])
    parsed = GenerationClient.parse_cpp(reply(raw), original=original())
    assert parsed.raw_response == raw
    assert parsed.function == function
    assert parsed.headers == ["immintrin.h"] and parsed.explanation == ""
    assert parsed.cpp_transport == "json_cpp_v1"


@pytest.mark.parametrize(
    "function",
    [
        "float va(int n,void*arg_info) {\nreturn 0.;\n}",
        "float va(int n, void *arg_info)\n{\nreturn 0.;\n}",
        " \nfloat\tva ( int n ,\nvoid * arg_info )\n{\nreturn 0.;\n}\n ",
    ],
)
def test_marked_function_accepts_signature_whitespace_without_rewriting(function):
    raw = object_reply(function)
    parsed = GenerationClient.parse_cpp(reply(raw), original=original())
    assert parsed.function == function
    assert parsed.raw_response == raw


@pytest.mark.parametrize(
    "signature",
    ["float other(int n, void *arg_info)", "float va(int size, void *arg_info)",
     "float va(long n, void *arg_info)"],
)
def test_signature_whitespace_support_keeps_name_and_types_exact(signature):
    with pytest.raises(GenerationError):
        GenerationClient.parse_cpp(
            reply(object_reply(signature + " { return 0.; }")), original=original(),
        )


@pytest.mark.parametrize(
    "raw,finish",
    [
        ('{"replacement_function":', "stop"),
        (object_reply(), "length"),
        (object_reply(required_headers="immintrin.h"), "stop"),
        (object_reply(required_headers=[123]), "stop"),
        (object_reply(required_headers=["fstream"]), "stop"),
        (object_reply(explanation="analysis"), "stop"),
        (object_reply(extra="field"), "stop"),
        (object_reply("float other(int n, void* arg_info) { return 0.; }"), "stop"),
        (object_reply("Analysis first.\n" + split_context(original())[1].strip()), "stop"),
        (object_reply("float va(int n, void* arg_info) { return 0.;"), "stop"),
    ],
)
def test_marked_truncated_or_malformed_envelopes_are_rejected(raw, finish):
    with pytest.raises(GenerationError):
        GenerationClient.parse_cpp(reply(raw, finish=finish), original=original())


def test_historical_plain_cpp_and_explicit_legacy_json_remain_unchanged():
    code = "void f(float*a,int n){for(int i=0;i<n;++i)a[i]=0;}"
    assert GenerationClient.parse_cpp(reply(code, marker=None)).function == code
    legacy = object_reply(code, explanation="old explanation")
    assert (
        GenerationClient.parse(reply(legacy, marker=None)).explanation == "old explanation"
    )
    with pytest.raises(GenerationError):
        GenerationClient.parse_cpp(reply(legacy, marker=None))
    plain = GenerationClient.format_prompt("", task())
    assert GenerationClient.response_schema(plain) is None
    assert GenerationClient.output_format(plain) == "plain_cpp_v1"


def test_non_cpp_and_literal_patch_prompts_keep_historical_transport():
    for payload in (
        {"TASK": "repair_failed_candidate"},
        {"MODEL_INTERFACE": "cpp_dialogue_v1", "prompt_strategy": "targeted_patch_v1"},
    ):
        plain = GenerationClient.format_prompt("", payload)
        assert GenerationClient.structured_cpp_prompt(plain) == plain
    with pytest.raises(GenerationError):
        GenerationClient.structured_cpp_prompt(
            GenerationClient.format_prompt(
                "",
                {"MODEL_INTERFACE": "cpp_dialogue_v1", "SOURCE": "void f(){}"},
            )
        )


def test_cpp_transport_env_defaults_plain_and_rejects_invalid_providers(monkeypatch):
    monkeypatch.delenv("GENERATION_CPP_TRANSPORT", raising=False)
    assert Settings.from_env().generation_cpp_transport == "plain"
    monkeypatch.setenv("GENERATION_CPP_TRANSPORT", "json")
    monkeypatch.setenv("LLM_PROVIDER", "llama_cpp")
    assert Settings.from_env().generation_cpp_transport == "json"
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    with pytest.raises(ValueError, match="llama_cpp"):
        Settings.from_env()
    monkeypatch.setenv("LLM_PROVIDER", "llama_cpp")
    monkeypatch.setenv("GENERATION_CPP_TRANSPORT", "unknown")
    with pytest.raises(ValueError, match="GENERATION_CPP_TRANSPORT"):
        Settings.from_env()


def test_marked_request_cannot_use_incompatible_provider():
    client = GenerationClient(Settings(llm_provider="vllm"))
    with pytest.raises(GenerationError, match="llama_cpp"):
        client.generate(prompt())


def test_cpp_dialogue_full_function_repair_keeps_structured_envelope():
    marked = prompt(
        TASK="repair_failed_candidate",
        PREVIOUS_CANDIDATE={
            "candidate": split_context(original())[1],
            "feedback": {"validation_passed": False, "failure_stage": "correctness"},
        },
    )
    messages = GenerationClient.messages(marked)
    assert [message["role"] for message in messages] == [
        "system",
        "user",
        "assistant",
        "user",
    ]
    assert "json_cpp_v1" in messages[-1]["content"]
    assert "replacement_function" in GenerationClient.response_schema(marked)["properties"]
    parsed = GenerationClient.parse_cpp(reply(object_reply()), original=original())
    assert parsed.function == split_context(original())[1].strip()
