import json

import pytest

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest
from eval.tsvc151 import cpp_probe_pilot as pilot
from eval.tsvc151.model_call_ledger import CallLedger


def test_simple_actions_need_no_source_excerpt_or_evidence_metadata():
    request = {
        "action": "hypothesis",
        "claim": "check a local operation",
        "original": "for(int i=0;i<n;++i)a[i]=-a[i];",
        "proposed": "for(int i=0;i<n;++i)a[i]=0.0f-a[i];",
    }
    assert pilot.parse_action(json.dumps(request)) == request
    candidate = {"action": "candidate", "code": "function", "evidence": [{"turn": 1}]}
    assert pilot.parse_action(json.dumps(candidate))["code"] == "function"


@pytest.mark.parametrize(
    "value",
    [
        [],
        {},
        {"action": "candidate", "code": ""},
        {"action": "hypothesis", "original": "x"},
        {"action": "unknown"},
    ],
)
def test_malformed_actions_rejected(value):
    with pytest.raises(ValueError):
        pilot.parse_action(json.dumps(value))


def test_last_model_call_is_reserved_for_candidate_when_early_probe_still_missing():
    p = {"calls": 6, "candidates": 4, "experiments": 3}
    c = {"candidates": 0, "experiments": 0}
    assert pilot.allowed_actions(p, c, False, 1) == ["finish"]
    assert pilot.allowed_actions(p, c, True, 1) == ["finish", "candidate"]
    assert "lookup" not in pilot.allowed_actions(p, c, False, 2)
    c["experiments"] = 3
    assert pilot.allowed_actions(p, c, False, 4) == ["finish"]


def test_only_an_executed_nontrivial_probe_satisfies_gate():
    assert pilot.executed_probe({"status": "counterexample", "executed": True})
    assert pilot.executed_probe({"status": "no_counterexample", "executed": True})
    for result in (
        {"status": "non_distinguishing_hypothesis", "executed": False},
        {"status": "no_counterexample", "executed": False},
        {"status": "compile_failed"},
        {"status": "found"},
    ):
        assert not pilot.executed_probe(result)


def make_case(output, monkeypatch):
    monkeypatch.setattr(pilot, "ROOT", output)
    monkeypatch.setattr(pilot, "hashes", lambda: {})
    monkeypatch.setattr(pilot, "implementation_hash", lambda: "impl")
    monkeypatch.setattr(
        pilot,
        "build_brief",
        lambda *_a, **_kw: {"base": {"source": "source", "contract": {}}, "facts": {}},
    )
    protocol = {
        "version": pilot.VERSION,
        "case": "s271",
        "source_sha256": digest("source"),
        "helpers": {},
        "implementation": "impl",
        "calls": 6,
        "experiments": 3,
        "candidates": 4,
        "seconds": 1800,
        "tokens": 60000,
        "parameters": {"max_tokens": 6144},
        "system": "system",
    }
    (output / "source.cpp").write_text("source")
    write_json(output / "protocol.json", protocol)
    write_json(output / "state.json", {"status": "prepared"})
    write_json(
        output / "baseline-result.json", {"passed": True, "source_sha256": digest("source")}
    )
    write_json(output / "source-measurement.json", {})
    for name in ("calls", "tools"):
        CallLedger(output / (name + ".sqlite3"), binding=pilot.identity(protocol), limit=6)
    return protocol


def test_recovery_early_gate_counterexample_delivery_and_restart(tmp_path, monkeypatch):
    make_case(tmp_path, monkeypatch)
    actions = [
        {"action": "candidate", "code": "too early"},
        {
            "action": "hypothesis",
            "claim": "bad body",
            "original": "prose",
            "proposed": "prose",
        },
        {
            "action": "hypothesis",
            "claim": "selected operation",
            "original": "actual original body",
            "proposed": "actual changed body",
        },
        {"action": "candidate", "code": "corrected function"},
    ]
    dispatched, requests = [], []

    def http(url, payload=None, **_kwargs):
        if url.endswith("/apply-template"):
            return {"prompt": "test"}
        if url.endswith("/tokenize"):
            return {"tokens": [1]}
        if url.endswith("/props"):
            return {
                "model_alias": pilot.old.MODEL,
                "model_path": pilot.old.MODEL_PATH,
                "default_generation_settings": {"n_ctx": 16384},
            }
        if url.endswith("/slots"):
            return []
        requests.append(json.loads(json.dumps(payload)))
        return {
            "usage": {"total_tokens": 25},
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"content": json.dumps(actions.pop(0))},
                }
            ],
        }

    def dispatch(_output, action, _reply, _protocol, _source, _timeout):
        dispatched.append(action["action"])
        if action["action"] == "candidate":
            return {
                "status": "accepted",
                "accepted": True,
                "public_passed": True,
                "closed_passed": True,
            }
        if action["original"] == "prose":
            return {
                "status": "compile_failed",
                "executed": False,
                "diagnostics": "not valid C++",
            }
        return {
            "status": "counterexample",
            "executed": True,
            "reports": [
                {
                    "counterexample": {
                        "expected_bits": "80000000",
                        "actual_bits": "00000000",
                        "inputs": [
                            {"n": 40, "a": ["80000000"] * 40, "b": ["00000000"] * 40}
                        ],
                    }
                }
            ],
        }

    monkeypatch.setattr(pilot.old, "http_json", http)
    monkeypatch.setattr(pilot, "dispatch", dispatch)
    result = pilot.run_case(tmp_path)
    assert result["model_calls"] == 4 and result["tokens"] == 100
    assert result["candidates"] == 1 and result["experiments"] == 2
    assert result["reached_full_candidate"] is True
    assert dispatched == ["hypothesis", "hypothesis", "candidate"]
    assert "80000000" in requests[-1]["messages"][-1]["content"]
    example = json.loads(requests[-1]["messages"][-1]["content"])["result"]["reports"][0][
        "counterexample"
    ]
    assert example["inputs"][0]["a"] == "80000000"
    raw_results = pilot.read(tmp_path / "results.json")
    assert (
        raw_results[2]["result"]["reports"][0]["counterexample"]["inputs"][0]["a"]
        == ["80000000"] * 40
    )
    result["status"] = "needs_attention"
    result["started_at"] -= 2000
    write_json(tmp_path / "state.json", result)
    monkeypatch.setattr(
        pilot.old, "http_json", lambda *_a, **_kw: pytest.fail("repeated HTTP")
    )
    resumed = pilot.run_case(tmp_path)
    assert resumed["tokens"] == 100 and resumed["model_calls"] == 4
    assert len(dispatched) == 3


def test_missing_history_fails_closed(tmp_path, monkeypatch):
    make_case(tmp_path, monkeypatch)
    (tmp_path / "calls.sqlite3").unlink()
    with pytest.raises(RuntimeError, match="history missing"):
        pilot.run_case(tmp_path)


def test_registered_pilot_history_is_counted_and_missing_protocol_cannot_free_calls(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(pilot, "ROOT", tmp_path)
    monkeypatch.setattr(
        pilot.early_campaign,
        "historical_counts",
        lambda: {
            "counts": dict.fromkeys(pilot.CASES, 0),
            "calls": [],
            "total_direct_calls": 0,
        },
    )
    folder = tmp_path / "work/previous/s271"
    folder.mkdir(parents=True)
    protocol = {"case": "s271", "version": pilot.VERSION}
    write_json(folder / "protocol.json", protocol)
    ledger = CallLedger(folder / "calls.sqlite3", binding="history", limit=6)
    ledger.reserve("turn-000", {"any": "request"})
    manifest = {
        "version": pilot.VERSION,
        "tasks": [
            {
                "case": "s271",
                "directory": "s271",
                "protocol_sha256": pilot.identity(protocol),
            }
        ],
    }
    manifest["sha256"] = pilot.identity(manifest)
    write_json(folder.parent / "pilot.json", manifest)
    write_json(
        tmp_path / "work/cpp-probe-pilot-history.json",
        {
            "version": 1,
            "pilots": [
                {"path": str(folder.parent), "manifest_sha256": pilot.identity(manifest)}
            ],
        },
    )
    assert pilot.historical_counts()["counts"]["s271"] == 1
    (folder / "protocol.json").unlink()
    with pytest.raises(ValueError, match="historical"):
        pilot.historical_counts()


def test_insufficient_historical_budget_refuses_pilot_before_creating_tasks(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(pilot, "ROOT", tmp_path)
    monkeypatch.setattr(
        pilot,
        "historical_counts",
        lambda: {"counts": dict.fromkeys(pilot.CASES, 35), "calls": []},
    )
    budgets = {
        "cases": [
            {"id": case, "budget_history_status": "available", "remaining_requests": 40}
            for case in pilot.CASES
        ]
    }
    with pytest.raises(ValueError, match="Insufficient remaining"):
        pilot.prepare(tmp_path / "pilot", budgets)
    assert not (tmp_path / "pilot").exists()


def test_feedback_fill_compression_expands_to_exact_original_native_inputs():
    from eval.tsvc151.cpp_probe_tools import validate_request

    constant = {
        "n": 40,
        "a": ["80000000"] * 40,
        "b": ["00000000"] * 40,
        "c": ["3f800000"] * 40,
        "d": ["bf800000"] * 40,
        "e": ["7fc00000"] * 40,
        "f": ["7f800000"] * 40,
    }
    mixed = {"n": 80, "a": ["00000000", "80000000"] * 40}
    result = {
        "status": "counterexample",
        "executed": True,
        "reports": [
            {
                "counterexample": {
                    "expected_bits": "80000000",
                    "actual_bits": "00000000",
                    "inputs": [constant, mixed],
                }
            }
        ],
    }
    raw = json.loads(json.dumps(result))
    feedback = pilot.feedback_result(result)
    example = feedback["reports"][0]["counterexample"]
    assert example["inputs"][0]["a"] == "80000000"
    assert example["inputs"][0]["b"] == "00000000"
    assert example["inputs"][0]["c"] == "3f800000"
    assert example["inputs"][1] == mixed
    request = {
        "claim": "check exact transport",
        "original": "for(int i=0;i<n;++i)f[i]=a[i];",
        "proposed": "for(int i=0;i<n;++i)f[i]=a[i]+0.0f;",
        "inputs": example["inputs"],
    }
    assert (
        validate_request(request)["inputs"] == raw["reports"][0]["counterexample"]["inputs"]
    )
    assert result == raw


def test_feedback_zero_labels_are_exact_fixed_bit_labels_and_raw_data_is_unchanged():
    raw = {
        "reports": [
            {
                "counterexample": {
                    "expected_bits": "0x80000000",
                    "actual_bits": "00000000",
                    "inputs": [
                        {
                            "n": 40,
                            "a": ["80000000"] * 40,
                            "b": ["00000000"] * 40,
                            "c": ["3f800000"] * 40,
                        }
                    ],
                }
            }
        ]
    }
    saved = json.loads(json.dumps(raw))
    example = pilot.feedback_result(raw)["reports"][0]["counterexample"]
    assert example["expected_display"] == "-0"
    assert example["actual_display"] == "+0"
    assert example["inputs_display"] == [{"n": 40, "a": "-0", "b": "+0", "c": "+1"}]
    assert raw == saved


def test_feedback_preserves_long_compiler_diagnostic_and_nonconstant_bit_arrays():
    diagnostic = "actual compiler diagnostic\n" * 700
    mixed = ["00000000", "80000000"] * 20
    raw = {
        "status": "compile_failed",
        "reports": [
            {
                "diagnostics": diagnostic,
                "counterexample": {"inputs": [{"n": 40, "a": mixed}]},
            }
        ],
    }
    feedback = pilot.feedback_result(raw)
    assert feedback["reports"][0]["diagnostics"] == diagnostic
    assert feedback["reports"][0]["counterexample"]["inputs"][0]["a"] == mixed
    feedback["reports"][0]["counterexample"]["inputs"][0]["a"][0] = "3f800000"
    assert raw["reports"][0]["counterexample"]["inputs"][0]["a"][0] == "00000000"
