import json

import pytest

from eval.tsvc151 import catalog_night as night


def test_random_media_marker_does_not_change_frozen_runtime(monkeypatch):
    props = {
        "model_alias": "m",
        "model_path": "path",
        "default_generation_settings": {"n_ctx": 24576},
        "media_marker": "new",
    }
    protocol = {
        "model": "m",
        "model_path": "path",
        "runtime_snapshot": {**props, "media_marker": "old"},
    }
    monkeypatch.setattr(
        night.old, "http_json", lambda url, **_: props if url.endswith("/props") else []
    )
    monkeypatch.setattr(night.subprocess, "run", lambda *_, **__: None)
    night.health(protocol)
    props["default_generation_settings"] = {"n_ctx": 8192}
    with pytest.raises(RuntimeError, match="identity changed"):
        night.health(protocol)


def test_prepare_pins_all_cases_and_effective_budget(tmp_path, monkeypatch):
    source = tmp_path / "source.cpp"
    source.write_text("source", encoding="utf-8")
    monkeypatch.setattr(night, "ROOT", tmp_path)
    monkeypatch.setattr(
        night,
        "catalog",
        lambda: {
            "cases": [
                {
                    "id": "s1",
                    "source": "source.cpp",
                    "source_sha256": night.digest("source"),
                }
            ]
        },
    )
    monkeypatch.setattr(night, "hashes", lambda: {"fixed": "hash"})
    monkeypatch.setattr(night, "implementation_hash", lambda: "impl")
    manifest = night.prepare(
        tmp_path / "run",
        {
            "audit": {"complete": True},
            "cases": {"s1": {"remaining_requests": 2, "quarantined": False}},
        },
    )
    assert manifest["tasks"][0]["calls"] == 2
    assert manifest["seconds"] == 12 * 3600
    assert night.read(tmp_path / "run/s1/protocol.json")["context_tokens"] == 24576


def test_operation_never_reissues_uncertain(tmp_path):
    ledger = night.CallLedger(tmp_path / "tools.sqlite3", binding="x", limit=4)
    calls = []

    def fail():
        calls.append(1)
        raise RuntimeError("interrupted")

    with pytest.raises(RuntimeError):
        night.operation(ledger, "first", {}, fail)
    with pytest.raises(ValueError, match="audit before retry"):
        night.operation(ledger, "first", {}, fail)
    assert calls == [1]


def test_incomplete_history_refuses_prepare(tmp_path):
    with pytest.raises(ValueError, match="audit is incomplete"):
        night.prepare(tmp_path / "run", {"audit": {"complete": False}})


@pytest.fixture
def campaign(tmp_path, monkeypatch):
    monkeypatch.setattr(night, "ROOT", tmp_path)
    (tmp_path / "source.cpp").write_text("source", encoding="utf-8")
    cases = [
        {"id": f"s{i}", "source": "source.cpp", "source_sha256": night.digest("source")}
        for i in range(3)
    ]
    monkeypatch.setattr(night, "catalog", lambda: {"cases": cases})
    monkeypatch.setattr(night, "hashes", lambda: {"fixed": "hash"})
    monkeypatch.setattr(night, "implementation_hash", lambda: "impl")
    monkeypatch.setattr(night, "health", lambda *_: None)
    output = tmp_path / "run"
    night.prepare(
        output,
        {
            "audit": {"complete": True},
            "cases": {c["id"]: {"remaining_requests": 3} for c in cases},
        },
    )
    return output


def test_resume_covers_catalog_before_repairs(campaign, monkeypatch):
    stages = []

    def stage(folder, protocol, turn, _deadline):
        stages.append((protocol["case"], turn))
        result = {"status": "done"}
        night.write_json(folder / f"turn-{turn:03d}.json", result)
        return result

    monkeypatch.setattr(night, "run_stage", stage)
    assert night.run(campaign, max_tasks=1)["status"] == "paused"
    assert night.run(campaign, max_tasks=3)["status"] == "paused"
    assert stages == [("s0", 0), ("s1", 0), ("s2", 0), ("s0", 1)]


def test_case_failure_quarantined_without_reissue(campaign, monkeypatch):
    stages = []

    def stage(folder, protocol, turn, _deadline):
        stages.append((protocol["case"], turn))
        if protocol["case"] == "s0":
            raise RuntimeError("uncertain native dispatch")
        result = {"status": "done"}
        night.write_json(folder / f"turn-{turn:03d}.json", result)
        return result

    monkeypatch.setattr(night, "run_stage", stage)
    night.run(campaign)
    night.run(campaign)
    assert stages.count(("s0", 0)) == 1
    assert night.read(campaign / "s0/state.json")["status"] == "quarantined"


def test_changed_source_stops_before_work(campaign, monkeypatch):
    monkeypatch.setattr(night, "run_stage", lambda *_: pytest.fail("must not dispatch"))
    (campaign / "s0/source.cpp").write_text("changed", encoding="utf-8")
    with pytest.raises(RuntimeError, match="protocol/source changed"):
        night.run(campaign)


def test_expired_stage_does_not_create_tools(campaign, monkeypatch):
    monkeypatch.setattr(night, "NodePatchTools", lambda *_: pytest.fail("expired dispatch"))
    protocol = night.read(campaign / "s0/protocol.json")
    with pytest.raises(RuntimeError, match="wall time exhausted"):
        night.run_stage(campaign / "s0", protocol, 0, night.time.time() - 1)


def test_initial_promotes_same_saved_patch(campaign, monkeypatch):
    promoted = []

    class Tools:
        def __init__(self, *_args):
            self.timeout = 1

        def describe(self):
            return {"regions": [{"region_id": "R1"}]}

        def hypothesis(self, patch):
            assert patch["region_id"] == "R1"
            return {"executed": True, "status": "no_counterexample", "patch_id": "exact"}

        def promote(self, patch_id, _output, _protocol, timeout):
            promoted.append(patch_id)
            assert timeout > 0
            return {"accepted": True, "public_passed": True, "closed_passed": True}

    def request(_messages, _protocol, ledger, stage, _used, _deadline):
        payload = {"messages": "test"}
        saved = ledger.success(stage, payload)
        if saved:
            return saved
        ticket = ledger.reserve(stage, payload)
        reply = {
            "usage": {"total_tokens": 20},
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "content": json.dumps(
                            {
                                "action": "hypothesis",
                                "claim": "test",
                                "region_id": "R1",
                                "replacement": "{}",
                            }
                        )
                    },
                }
            ],
        }
        ledger.finish(ticket, status="success", response=reply)
        return reply

    monkeypatch.setattr(night, "NodePatchTools", Tools)
    monkeypatch.setattr(night, "request", request)
    folder = campaign / "s0"
    protocol = night.read(folder / "protocol.json")
    assert night.run_stage(folder, protocol, 0, night.time.time() + 100)["accepted"]
    assert night.run_stage(folder, protocol, 0, night.time.time() + 100)["accepted"]
    assert promoted == ["exact"]
