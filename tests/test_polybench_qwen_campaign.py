import json

import pytest

from eval import polybench_qwen_campaign as campaign

SOURCE = """static void kernel_x(){int i;\n#pragma scop
for(i=0;i<10;i++) a[i] += b[i];
#pragma endscop
}\nint main(){return 0;}\n"""


def reply(replacement="for(i=0;i<10;i++) a[i] += b[i];", finish="stop"):
    return {
        "choices": [
            {
                "finish_reason": finish,
                "message": {
                    "content": json.dumps(
                        {
                            "replacement": replacement,
                            "reason": "preserve ordered computation",
                        }
                    )
                },
            }
        ],
        "usage": {"total_tokens": 100},
    }


def test_unchanged_whitespace_and_comments_are_not_optimizations():
    assert campaign.unchanged_region(SOURCE, "for (i=0;i<10;i++) /*same*/ a[i] += b[i];")
    assert not campaign.unchanged_region(SOURCE, "for(i=0;i<9;i++) a[i] += b[i];")


def test_region_replacement_preserves_exact_reference_and_retained_code():
    candidate, action = campaign.materialize(SOURCE, reply())
    start, end = campaign.boundaries(SOURCE)
    assert candidate.startswith(SOURCE[:start])
    assert candidate.endswith(SOURCE[end:])
    assert action["replacement"] in candidate


@pytest.mark.parametrize(
    "text",
    [
        "return;",
        'system("x");',
        'asm("x");',
        "#include <stdio.h>",
        "#define x 1",
        "goto x;",
        'printf("x");',
        "float *restrict x;",
        "#pragma omp simd reduction(+:x)",
    ],
)
def test_forbidden_effects_or_contract_changes_rejected(text):
    with pytest.raises(ValueError):
        campaign.materialize(SOURCE, reply(text))


def test_plain_simd_and_original_scalar_macro_allowed():
    candidate, _ = campaign.materialize(
        SOURCE, reply("#pragma omp simd\nfor(i=0;i<10;i++) a[i] += SCALAR_VAL(1.0)*b[i];")
    )
    assert "#pragma omp simd" in candidate


def test_truncated_json_duplicate_keys_and_extra_fields_rejected():
    with pytest.raises(ValueError):
        campaign.materialize(SOURCE, reply(finish="length"))
    value = reply()
    value["choices"][0]["message"]["content"] = '{"reason":"a","reason":"b"}'
    with pytest.raises(ValueError):
        campaign.materialize(SOURCE, value)
    value["choices"][0]["message"]["content"] = json.dumps(
        {"replacement": "i++;", "reason": "a", "passed": True}
    )
    with pytest.raises(ValueError):
        campaign.materialize(SOURCE, value)


@pytest.fixture
def trial(tmp_path, monkeypatch):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "gemm.c").write_text(SOURCE)
    (corpus / "gemm.h").write_text("#define N 10")
    monkeypatch.setattr(campaign, "file_sha", lambda _path: "a" * 64)
    model = {"model": "qwen3.5-9b", "model_path": "p", "parameters": {}}
    return tmp_path / "case", corpus, model


def test_correct_candidate_stops_without_retrying_noisy_speed(trial, monkeypatch):
    folder, corpus, model = trial
    calls, checks = [], []

    def request(messages, _protocol, ledger, stage, _used_tokens, _deadline):
        payload = {"messages": messages}
        ticket = ledger.reserve(stage, payload)
        value = reply("{ for(i=0;i<10;i++) a[i] += b[i]; }")
        ledger.finish(ticket, status="success", response=value, seconds=0.1)
        calls.append(stage)
        return value

    def native(*args):
        checks.append(args)
        return {
            "correctness_passed": True,
            "speed_confirmed": False,
            "useful_simd_present": False,
            "feedback": {"timing": "unstable"},
        }

    monkeypatch.setattr(campaign, "request", request)
    monkeypatch.setattr(campaign, "native_check", native)
    monkeypatch.setattr(campaign.shutil, "copyfile", lambda *_args: None)
    result = campaign.run_case("gemm", folder, corpus, model)
    assert len(calls) == len(checks) == 1
    assert result["model_calls"] == 1 and result["full_checks"] == 1
    assert result["status"] == "correct_candidate_no_confirmed_simd_gain"
    with pytest.raises(ValueError):
        campaign.run_case("gemm", folder, corpus, model)


def test_malformed_answers_spend_all_three_calls_without_native(trial, monkeypatch):
    folder, corpus, model = trial

    def request(messages, _protocol, ledger, stage, _used_tokens, _deadline):
        ticket = ledger.reserve(stage, {"messages": messages})
        value = reply(finish="length")
        ledger.finish(ticket, status="success", response=value, seconds=0.1)
        return value

    monkeypatch.setattr(campaign, "request", request)
    monkeypatch.setattr(campaign.shutil, "copyfile", lambda *_args: None)
    monkeypatch.setattr(
        campaign, "native_check", lambda *_args: pytest.fail("unexpected check")
    )
    result = campaign.run_case("gemm", folder, corpus, model)
    assert result["model_calls"] == result["invalid_responses"] == 3
    assert result["full_checks"] == 0 and result["tokens_known"] == 300


def test_prompt_has_no_old_solutions_and_feedback_only_as_explicit_field():
    prompt = campaign.messages(SOURCE, "header", None, None, {"model_calls": 3})
    packet = json.loads(prompt[1]["content"])
    assert packet["previous_replacement"] is None and packet["feedback"] is None
    assert packet["source"] == SOURCE
