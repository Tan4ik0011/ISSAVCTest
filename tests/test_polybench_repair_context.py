import json
from pathlib import Path

from eval import polybench_qwen_campaign as old
from eval import polybench_qwen_campaign_v2 as new
from eval.polybench_repair_context import candidate_id, fingerprint

SOURCE = """void helper(){} static void kernel_x(int n, float a[n]) {
int i;
#pragma scop
for(i=0;i<n;i++) a[i] += 1;
#pragma endscop
}
int main(){return 0;}
"""


def test_compact_context_keeps_oracle_and_current_candidate_distinct():
    current = "for(i=0;i<n;i++) a[i] += 2;"
    feedback = {
        "compilers": [
            {
                "compiler": "clang",
                "correctness": [
                    {"passed": True},
                    {"passed": False, "index": 3, "reference_bits": "1"},
                ],
                "candidate_emission": {"assembly_examples": ["extra"] * 500},
            }
        ]
    }
    packet = json.loads(
        new.messages(SOURCE, "header", current, feedback, {"model_calls": 2})[1]["content"]
    )
    assert "a[i] += 1" in packet["reference"]["original_region"]
    assert packet["current_candidate"]["replacement"] == current
    assert packet["current_candidate"]["candidate_id"] == candidate_id(SOURCE, current)
    assert packet["latest_feedback"]["compilers"][0]["counterexample"]["index"] == 3
    assert "helper" not in packet["reference"]["kernel_declaration_and_existing_locals"]
    assert "int main(" not in str(packet)
    assert "assembly_examples" not in str(packet)


def test_token_fingerprint_ignores_comments_but_keeps_scope_and_directives():
    assert fingerprint("x += 1;") == fingerprint("x /*same*/ += 1 ;")
    assert fingerprint("if(x) {y++;} z++;") != fingerprint("if(x) {y++; z++;}")
    assert fingerprint("#pragma omp simd\nfor(i=0;i<n;i++) x++;") != fingerprint(
        "for(i=0;i<n;i++) x++;"
    )


def test_real_polybench_request_is_smaller_without_losing_previous_replacement():
    path = (
        Path(__file__).resolve().parents[1]
        / "examples/polybench/linear-algebra/kernels/2mm/2mm.c"
    )
    source = path.read_text()
    header = path.with_suffix(".h").read_text()
    before = old.messages(source, header, "previous", None, {})
    after = new.messages(source, header, "previous", None, {})
    assert len(after[1]["content"]) < len(before[1]["content"]) * 0.7
    assert json.loads(after[1]["content"])["current_candidate"]["replacement"] == "previous"


def test_repeated_source_answers_are_charged_without_native_dispatch(tmp_path, monkeypatch):
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "gemm.c").write_text(SOURCE)
    (root / "gemm.h").write_text("header")
    calls = []

    def request(messages, _protocol, ledger, stage, _used, _deadline):
        payload = {"messages": messages}
        ticket = ledger.reserve(stage, payload)
        response = {
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "content": json.dumps(
                            {"replacement": "for(i=0;i<n;i++) a[i] += 1;", "reason": "same"}
                        )
                    },
                }
            ],
            "usage": {"total_tokens": 10},
        }
        ledger.finish(ticket, status="success", response=response, seconds=0.01)
        calls.append(stage)
        return response

    monkeypatch.setattr(new, "request", request)
    monkeypatch.setattr(
        new,
        "native_check",
        lambda *_: (_ for _ in ()).throw(AssertionError("duplicate dispatch")),
    )
    row = new.run_case(
        "gemm",
        tmp_path / "case",
        root,
        {"model": "test", "model_path": "test", "parameters": {}},
    )
    assert len(calls) == row["model_calls"] == 6
    assert row["full_checks"] == 0 and row["tokens_known"] == 60


def test_best_correct_candidate_survives_a_later_failed_replacement(tmp_path, monkeypatch):
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "gemm.c").write_text(SOURCE)
    (root / "gemm.h").write_text("header")
    seen = []

    def request(messages, _protocol, ledger, stage, _used, _deadline):
        packet = json.loads(messages[1]["content"])
        seen.append(packet)
        ticket = ledger.reserve(stage, {"messages": messages})
        turn = len(seen)
        response = {
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "content": json.dumps(
                            {
                                "replacement": f"for(i=0;i<n;i++) a[i] += {turn + 1};",
                                "reason": "trial",
                            }
                        )
                    },
                }
            ],
            "usage": {"total_tokens": 10},
        }
        ledger.finish(ticket, status="success", response=response, seconds=0.01)
        return response

    checks = []

    def native(*args):
        checks.append(args)
        return {
            "correctness_passed": len(checks) <= 2,
            "speed_confirmed": False,
            "useful_simd_present": False,
            "feedback": {
                "compilers": [
                    {
                        "compiler": "gcc",
                        "timings": [{"speedup": 2.0 if len(checks) == 1 else 0.5}],
                    }
                ]
            },
        }

    monkeypatch.setattr(new, "request", request)
    monkeypatch.setattr(new, "native_check", native)
    row = new.run_case(
        "gemm",
        tmp_path / "case",
        root,
        {"model": "test", "model_path": "test", "parameters": {}},
    )
    assert row["selected_turn"] == 0 and row["full_checks"] == 4
    assert seen[2]["best_correct_candidate"]["turn"] == 0
    assert seen[1]["best_correct_candidate"]["candidate_id"] == candidate_id(
        SOURCE, "for(i=0;i<n;i++) a[i] += 2;"
    )
    assert seen[2]["current_candidate"]["replacement"] == "for(i=0;i<n;i++) a[i] += 3;"
