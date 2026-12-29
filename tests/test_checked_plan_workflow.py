import json
from types import SimpleNamespace

import pytest

from Backend.candidate_patch import digest
from eval.tsvc151 import checked_plan as cli


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    calls = []
    plans = SimpleNamespace(
        build_plan_messages=lambda source: [{"role": "user", "content": source}],
        parse_plan=json.loads,
        check_plan=lambda _source, plan: {"status": plan["verdict"]},
        plan_response_format=lambda _source: {"type": "json_object"},
    )

    def code_messages(source, plan, *, require_verified=True):
        calls.append(("prompt", require_verified))
        return [{"role": "user", "content": source + json.dumps(plan)}]

    plans.build_code_messages = code_messages
    ir = SimpleNamespace(extract_source=lambda source: {
        "status": "supported", "source_sha256": digest(source),
        "contract_sha256": "1" * 64, "effect": {},
    })
    monkeypatch.setattr(cli, "_modules", lambda: (ir, plans))
    monkeypatch.setattr(cli, "implementation_hash", lambda: "stable-test-implementation")

    def configure(gate, verdict):
        output = tmp_path / gate
        cli.prepare(output, gate=gate)

        def http(url, payload=None, timeout=30):
            del timeout
            if url.endswith("/props"):
                return {"model_alias": cli.MODEL, "model_path": cli.MODEL_PATH,
                        "default_generation_settings": {"n_ctx": 16384}}
            if url.endswith("/slots"):
                return []
            calls.append(("request", payload))
            text = json.dumps({"verdict": verdict}) if len(
                [call for call in calls if call[0] == "request"]
            ) == 1 else (
                "float s271(int n, void* arg_info) {"
                "tsvc_observed_scalar=0.; return 0.;}"
            )
            return {"choices": [{"finish_reason": "stop", "message": {"content": text}}]}

        monkeypatch.setattr(cli, "http_json", http)
        return output, calls

    return configure


def test_enforce_stops_nonverified_plan_and_counts_its_request(prepared):
    output, calls = prepared("enforce", "unsupported")
    cli.generate(output)
    assert len([call for call in calls if call[0] == "request"]) == 1
    assert cli.read(output / "progress.json")["status"] == "plan_not_verified"
    assert not (output / "candidate.cpp").exists()
    assert len(cli.read(output / "calls.json")) == 1


def test_observe_retains_nonverified_plan_and_generates_code_for_same_pool(prepared):
    output, calls = prepared("observe", "unsupported")
    cli.generate(output)
    assert len([call for call in calls if call[0] == "request"]) == 2
    assert ("prompt", False) in calls
    assert (output / "candidate.cpp").is_file()
    assert len(cli.read(output / "calls.json")) == 2


def test_missing_history_cannot_reset_request_budget(prepared):
    output, _ = prepared("enforce", "verified")
    (output / "calls.sqlite3").unlink()
    with pytest.raises(ValueError, match="Missing call history"):
        cli.load_protocol(output)


def test_changed_source_or_effect_blocks_resume_before_model_request(prepared):
    output, calls = prepared("enforce", "verified")
    (output / "source.cpp").write_text("different source")
    with pytest.raises(ValueError, match="Frozen source"):
        cli.generate(output)
    assert not calls


def test_successful_resume_reuses_two_calls_and_replays_candidate(prepared):
    output, calls = prepared("enforce", "verified")
    cli.generate(output)
    cli.generate(output)
    assert len([call for call in calls if call[0] == "request"]) == 2
    protocol, source, ledger = cli.load_protocol(output)
    plan, code = cli.recorded_candidate(protocol, source, ledger)
    assert plan == cli.read(output / "plan.json")
    assert code == (output / "candidate.cpp").read_text(encoding="utf-8")
