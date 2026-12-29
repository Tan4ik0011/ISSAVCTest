"""Durable TSVC full-function JSON generation and native-failure repair routing."""

import json
from pathlib import Path

import pytest

from Backend.config import Settings
from Backend.generation_client import GenerationClient
from Backend.session_service import SessionService

ROOT = Path(__file__).resolve().parents[1]


class Client:
    def __init__(self):
        self.prompts = []
        self.checked = None
        self.replies = []

    def check_context(self, prompt):
        self.checked = prompt
        assert GenerationClient.output_format(prompt) == "json_cpp_v1"
        return 2000

    def generate(self, prompt):
        assert prompt == self.checked
        self.prompts.append(prompt)
        width = len(self.prompts) + 1
        stores = "".join(f"a[i+{index}]=b[i+{index}];" for index in range(width))
        function = (
            "float va(int n, void* arg_info) {int i=0;"
            f"for(;i+{width - 1}<n;i+={width}){{{stores}}}"
            "for(;i<n;++i)a[i]=b[i];tsvc_observed_scalar=0.0f;return 0.0f;}"
        )
        raw = json.dumps({"replacement_function": function,
                          "required_headers": [], "explanation": ""})
        self.replies.append(raw)
        return {"raw_response": raw, "usage": {}, "finish_reason": "stop",
                "cpp_transport": "json_cpp_v1"}


class Queue:
    def generated(self, _source, _candidate, on_progress=None):
        if on_progress:
            on_progress({"stage": "baseline"})
        return {"success": True, "validation_passed": True,
                "compiler_feedback": {"packed_compute_operation_count": 0},
                "results": []}


@pytest.mark.integration
def test_saved_json_transport_and_full_function_native_failure_repair(tmp_path, monkeypatch):
    settings = Settings(session_db_path=tmp_path / "sessions.sqlite3",
                        isolate_analysis=False, generation_cpp_transport="json")
    client = Client()
    service = SessionService(settings, lambda _source: {"issues": [], "metrics": []},
                             client=client, queue=Queue())
    source = (ROOT / "eval/tsvc151/sources/va.cpp").read_text(encoding="utf-8")
    document = service.create(source, 3, generation_strategy="direct_simd")
    sid = document["id"]
    assert service.process_one()
    assert service.store.get(sid)["status"] == "ready"
    service.generate(sid, "first-json-request", note="One source-derived task")
    assert service.process_one()
    first = service.store.get(sid)["attempts"][0]
    assert first["status"] == "awaiting_review"
    assert first["request_messages"] == GenerationClient.messages(client.prompts[0])
    assert first["response_schema"] == GenerationClient.response_schema(client.prompts[0])
    assert first["raw_response"] == client.replies[0]
    assert first["cpp_transport"] == first["output_format"] == "json_cpp_v1"

    def failed_native(doc):
        doc["attempts"][0].update(
            status="checked", checked_revision=1,
            feedback={"validation_passed": False, "failure_stage": "correctness",
                      "error": "Public native mismatch", "results": []},
        )
        doc["status"] = "ready"

    service.store.mutate(sid, failed_native)

    def forbidden_line_repair(*_args, **_kwargs):
        raise AssertionError("Full-function JSON must not use the line-edit decoder")

    monkeypatch.setattr(GenerationClient, "parse_line_repair", forbidden_line_repair)
    service.generate(sid, "json-native-repair", note="Repair the public mismatch")
    assert service.process_one()
    repaired = service.store.get(sid)["attempts"][1]
    payload = GenerationClient.prompt_data(repaired["prompt"])
    assert payload["TASK"] == "repair_failed_candidate"
    assert repaired["status"] == "awaiting_review"
    assert repaired["raw_response"] == client.replies[1]
    assert repaired["revisions"][0]["code"].startswith(source.split(
        "// ISAC_TSVC_KERNEL_BEGIN\n")[0])
    assert repaired["feedback"] is None
