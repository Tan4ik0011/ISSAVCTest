"""Offline regression tests for the TSVC2 patch pilot's request provenance."""

import json
from pathlib import Path

import pytest

from Backend.candidate_patch import digest
from Backend.tsvc_context import ROOT
from eval.tsvc151 import patch_pilot

ENDPOINT = "http://127.0.0.1:8083/v1/chat/completions"


@pytest.fixture
def bundle(tmp_path):
    source = (ROOT / "eval/tsvc151/sources/s243.cpp").read_text(encoding="utf-8")
    path = tmp_path / "bundle.json"
    path.write_text(
        json.dumps(
            {"tasks": [{
                "case": "s243",
                "source": source,
                "source_sha256": digest(source),
                "base": source,
                "base_sha256": digest(source),
                "note": "Public compiler evidence only.",
                "example": "Example from a separate TSVC case.",
            }]}
        ),
        encoding="utf-8",
    )
    return path


def run(bundle, tmp_path, *args, before_dispatch=None):
    patch_pilot.main([
        "generate", "--bundle", str(bundle), "--output", str(tmp_path / "output"),
        "--endpoint", ENDPOINT, "--model", "local-test-model", *args,
    ], before_dispatch=before_dispatch)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def reply(search="i < n-1", replacement="i + 1 < n"):
    return json.dumps({"choices": [{
        "finish_reason": "stop",
        "message": {"content": json.dumps({
            "explanation": "Single loop bound rewrite.",
            "edits": [{"search": search, "replacement": replacement}],
        })},
    }]}).encode()


def test_materialization_is_bound_to_recorded_model_request(bundle, tmp_path, monkeypatch):
    slot = tmp_path / "output/s243/01"
    calls = []
    charges = []

    def charge(case, stage):
        assert read_json(slot / "request.json")["stage"] == stage
        charges.append((case, stage))

    def fake_request(endpoint, payload, timeout):
        assert endpoint == ENDPOINT
        assert read_json(slot / "request.json")["payload"] == payload
        assert charges == [("s243", 1)]
        calls.append(timeout)
        return reply()

    monkeypatch.setattr(patch_pilot, "request", fake_request)
    run(bundle, tmp_path, before_dispatch=charge)
    candidate = (slot / "candidate.cpp").read_text(encoding="utf-8")
    task = read_json(bundle)["tasks"][0]
    assert candidate == task["base"].replace("i < n-1", "i + 1 < n")
    assert (slot / "reply.json").read_bytes() == reply()
    result = read_json(slot / "result.json")
    assert result["status"] == "candidate"
    assert result["source_sha256"] == task["source_sha256"]
    assert result["base_sha256"] == task["base_sha256"]
    assert result["candidate_sha256"] == digest(candidate)
    (slot / "result.json").unlink()
    run(bundle, tmp_path, before_dispatch=charge)
    assert read_json(slot / "result.json") == result
    assert len(calls) == 1
    assert len(charges) == 1

    (slot / "reply.json").write_bytes(reply() + b" ")
    with pytest.raises(ValueError, match="Saved reply bytes"):
        run(bundle, tmp_path, before_dispatch=charge)
    assert len(calls) == 1


def test_uncertain_slot_is_not_dispatched_again(bundle, tmp_path, monkeypatch):
    calls = []

    def interrupted(endpoint, payload, timeout):
        calls.append((endpoint, payload, timeout))
        raise KeyboardInterrupt

    monkeypatch.setattr(patch_pilot, "request", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run(bundle, tmp_path)
    assert (tmp_path / "output/s243/01/request.json").exists()
    run(bundle, tmp_path)
    assert len(calls) == 1
    with pytest.raises(SystemExit):
        run(bundle, tmp_path, "--stage", "4")
    assert len(calls) == 1


def test_bundle_digest_must_match_before_dispatch(bundle, tmp_path, monkeypatch):
    task = read_json(bundle)["tasks"][0]
    task["base"] += "\n"
    bundle.write_text(json.dumps({"tasks": [task]}), encoding="utf-8")
    monkeypatch.setattr(
        patch_pilot, "request", lambda *_: pytest.fail("Unexpected request")
    )
    with pytest.raises(ValueError, match="base SHA-256"):
        run(bundle, tmp_path)
    assert not (tmp_path / "output/s243/01").exists()


@pytest.mark.parametrize("endpoint", [
    "https://api.example.com/v1/chat/completions",
    "http://127.0.0.1@other.test/v1/chat/completions",
    "http://127.0.0.1/v1/chat/completions?redirect=other.test",
])
def test_model_endpoint_is_restricted_to_local_completion(endpoint):
    with pytest.raises(ValueError, match="loopback"):
        patch_pilot.validate_endpoint(endpoint)


def test_patch_cannot_edit_the_immutable_context(bundle, tmp_path, monkeypatch):
    monkeypatch.setattr(
        patch_pilot, "request", lambda *_: reply("constexpr int LEN_2D = 256", "int z")
    )
    run(bundle, tmp_path)
    slot = tmp_path / "output/s243/01"
    assert read_json(slot / "result.json")["status"] == "invalid"
    assert not (slot / "candidate.cpp").exists()
