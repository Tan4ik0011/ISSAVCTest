import pytest

from Backend.atomic_json import write_json
from eval.tsvc151 import early_agent as agent
from eval.tsvc151 import early_calibration as calibration
from eval.tsvc151.model_call_ledger import CallLedger


def calibration_fixture(
    output,
    monkeypatch,
    *,
    delivered=True,
    availability="unavailable",
    replay_bits="00000000",
):
    monkeypatch.setattr(agent, "hashes", lambda: {})
    monkeypatch.setattr(agent, "implementation_hash", lambda: "impl")
    protocol = {"source_sha256": "source", "calls": 4}
    write_json(output / "protocol.json", protocol)
    write_json(output / "state.json", {"status": "finished"})
    counterexample = {
        "status": "counterexample",
        "reports": [
            {
                "counterexample": {
                    "inputs": [{"x": ["00000000"]}],
                    "expected_bits": "80000000",
                    "actual_bits": "00000000",
                }
            }
        ],
    }
    rows = [
        {
            "turn": 0,
            "action": "lookup",
            "request": {"name": "_mm256_mask_add_ps"},
            "result": {"status": "found", "availability": availability},
        },
        {
            "turn": 1,
            "action": "hypothesis",
            "request": {"kind": "scalar"},
            "result": counterexample,
        },
        {
            "turn": 2,
            "action": "hypothesis",
            "request": {
                "kind": "simd",
                "dtype": "float",
                "inputs": [{"x": [replay_bits] * 8}],
            },
            "result": {
                "status": "no_counterexample",
                "explicit_input_count": 1,
                "reports": [{"explicit_results": [{"passed": True}]}],
            },
        },
        {
            "turn": 3,
            "action": "candidate",
            "request": {},
            "result": {"validation_passed": True},
            "experiment_links": [{"turn": 1, "status": "counterexample"}],
        },
    ]
    write_json(output / "results.json", rows)
    ledger = CallLedger(output / "calls.sqlite3", binding=agent.identity(protocol), limit=4)
    for turn in range(4):
        messages = []
        if turn > 1 and delivered:
            messages = [
                {
                    "role": "user",
                    "content": __import__("json").dumps(
                        {"turn": 1, "result": counterexample}
                    ),
                }
            ]
        elif turn > 1:
            messages = [
                {"role": "user", "content": "counterexample mentioned without actual data"}
            ]
        ticket = ledger.reserve(f"turn-{turn:03d}", {"messages": messages})
        ledger.finish(ticket, status="success", response={})
    agent.old.terminal_receipt(output)


def test_mechanical_pass_requires_separate_semantic_review(tmp_path, monkeypatch):
    calibration_fixture(tmp_path, monkeypatch)
    result = calibration.assess(tmp_path)
    assert result["passed"] is True
    assert result["ready_for_main"] is False
    assert result["artifacts"]


@pytest.mark.parametrize(
    "kwargs,failed",
    [
        ({"delivered": False}, "counterexample_delivered"),
        ({"availability": "available"}, "lookup"),
        ({"replay_bits": "3f800000"}, "simd_specific_input"),
    ],
)
def test_mentioned_but_unverified_evidence_does_not_pass(
    tmp_path, monkeypatch, kwargs, failed
):
    calibration_fixture(tmp_path, monkeypatch, **kwargs)
    result = calibration.assess(tmp_path)
    assert result["checks"][failed] is False
    assert result["passed"] is False
