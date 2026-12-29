import json

from eval import polybench_qwen_campaign_v3 as study
from eval.tsvc151.source_patch_tools import identity


def test_compiler_facts_precede_model_and_generator_requires_explicit_request(
    tmp_path, monkeypatch
):
    source_path = study.previous.discover(study.ROOT / "examples/polybench", "2mm")
    source = source_path.read_text()
    facts = {
        "source_id": identity({"source": source}),
        "compilers": [{"compiler": "GCC", "remarks": ["missed loop 93"]}],
    }
    monkeypatch.setattr(study, "diagnostics", lambda *_: facts)
    calls = []

    def request(messages, _protocol, ledger, stage, _used, _deadline):
        packet = json.loads(messages[1]["content"])
        calls.append(packet)
        if len(calls) == 1:
            assert packet["phase"] == "initial_hypothesis"
            assert packet["compiler_facts"] == facts and packet["generator_results"] == []
            action = {
                "action": "hypothesis",
                "hypothesis": "Investigate reported loop dependence",
            }
        elif len(calls) == 2:
            assert packet["phase"] == "choose_next_action"
            assert "hypothesis" not in packet["eligible_actions"]
            assert "Do NOT emit hypothesis again" in messages[0]["content"]
            assert packet["generator_results"] == []
            action = {"action": "list_transformations"}
        elif len(calls) == 3:
            (item,) = packet["generator_results"]
            action = {"action": "check_generated", "proposal_id": item["proposal_id"]}
        else:
            assert packet["best_correct_candidate"] is not None
            action = {"action": "finish", "reason": "tested"}
        reply = {
            "choices": [
                {"finish_reason": "stop", "message": {"content": json.dumps(action)}}
            ],
            "usage": {"total_tokens": 10},
        }
        ticket = ledger.reserve(stage, {"messages": messages})
        ledger.finish(ticket, status="success", response=reply, seconds=0.01)
        return reply

    monkeypatch.setattr(study, "request", request)
    native_calls = []

    def native(*args):
        native_calls.append(args)
        return {
            "correctness_passed": True,
            "speed_confirmed": True,
            "useful_simd_present": True,
            "feedback": {"correctness_passed": True},
        }

    monkeypatch.setattr(study.previous, "native_check", native)
    row = study.run_case("2mm", tmp_path / "case")
    assert row["status"] == "finished" and row["model_calls"] == 4
    assert row["tool_calls"] == 2 and row["full_checks"] == len(native_calls) == 1
    assert row["best_correct_candidate"]["origin"] == "check_generated"
    assert row["tokens_known"] == 40
