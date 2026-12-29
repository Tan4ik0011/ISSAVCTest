import hashlib
import json
import time

import pytest

from Backend.atomic_json import write_json
from eval.tsvc151 import node_patch_tools
from eval.tsvc151 import node_repair_pilot as pilot
from eval.tsvc151.model_call_ledger import CallLedger


def test_compile_feedback_does_not_disappear_with_null_counterexample():
    result = {
        "status": "compile_failed",
        "counterexample": None,
        "reports": [
            {
                "compiler": "GCC",
                "stage": "compile",
                "error": (
                    "file.cpp:45:5: error: redeclaration of int j\n"
                    "45 | int j = -1;\n"
                    "file.cpp:43:5: note: previously declared here\n"
                    "43 | int j;\n"
                    "file.cpp:54:1: error: another issue\n"
                ),
            }
        ],
        "error_focus": [{"replacement_line": 1, "line_code": "int j = -1;"}],
    }
    focus = pilot.current_failure(result)
    text = json.dumps(focus)
    assert "redeclaration" in text and "previously declared" in text
    assert "another issue" not in text
    assert focus["replacement_line"] == 1


def test_new_trial_retains_history_and_has_finite_additional_allowance():
    prior = {
        "calls": 17,
        "tokens": 146823,
        "seconds": 2962.370842933655,
        "compilation_requests": 14,
        "experiments": 4,
        "candidates": 0,
        "lookups": 0,
    }
    left = pilot.trial_limits(prior)
    assert left["calls"] == 6 and left["tokens"] == 48000
    assert left["seconds"] == 1800
    assert left["compilation_requests"] == 6 and left["experiments"] == 6
    assert left["candidates"] == 2 and left["lookups"] == 0
    assert prior["calls"] == 17 and prior["tokens"] == 146823


def test_parent_witness_is_retained_without_modifying_input_objects():
    recipe = {"n": 40, "seed": 17}
    request = {"replacement": "x=1;", "inputs": []}
    revised = pilot.with_parent_input(request, {"counterexample": {"input_recipe": recipe}})
    assert revised["inputs"] == [recipe]
    assert request["inputs"] == []
    assert (
        pilot.with_parent_input(revised, {"counterexample": {"input_recipe": recipe}})
        == revised
    )


def controller(
    tmp_path,
    monkeypatch,
    *,
    reject=False,
    unknown_full=False,
    full_failed=False,
    action_kinds=("revise",),
    unknown_catalog=False,
):
    folder = tmp_path / "run"
    folder.mkdir()
    source = "FIXED SOURCE"
    context = {"fixed_source": source, "instruction_reference": "unneeded for compile"}
    write_json(folder / "context.json", context)
    (folder / "source.cpp").write_text(source, encoding="utf-8")
    parent = {
        "patch_id": "a" * 64,
        "candidate_sha256": "b" * 64,
        "request": {"replacement": "x=0;\ny=1;", "claim": "unverified", "inputs": []},
    }
    p = {
        **pilot.ALLOWANCE,
        "calls": len(action_kinds),
        "ast_requests": 13,
        "tool_dispatch_limit": 20,
        "helpers": {},
        "implementation": "core",
        "parameters": {},
        "context_tokens": 24576,
        "source_sha256": pilot.base.previous.digest(source),
        "context_sha256": pilot.base.file_sha(folder / "context.json"),
        "parent_proposal": parent,
    }
    write_json(folder / "protocol.json", p)
    write_json(folder / "state.json", {"status": "prepared"})
    for name, limit in (("calls", len(action_kinds)), ("tools", 20)):
        CallLedger(
            folder / (name + ".sqlite3"), binding=pilot.base.identity(p), limit=limit
        )
    monkeypatch.setattr(pilot, "ROOT", tmp_path)
    (tmp_path / "work/value-trace-coordination").mkdir(parents=True)
    monkeypatch.setattr(pilot, "hashes", dict)
    monkeypatch.setattr(pilot, "implementation_hash", lambda: "core")
    monkeypatch.setattr(pilot, "history_guard", lambda *_: None)
    monkeypatch.setattr(pilot.base.old, "terminal_receipt", lambda *_a, **_k: None)
    work = {"model": 0, "describe": 0, "validate": 0, "early": 0, "full": 0}
    prompts = []
    patches = {parent["patch_id"]: parent}
    error = {
        "status": "compile_failed",
        "counterexample": None,
        "reports": [{"compiler": "GCC", "error": "file:1:1: error: original issue"}],
    }

    class Tools:
        def __init__(self, *_):
            self.timeout = 180

        def get_patch(self, key):
            return patches[key]

        def get_result(self, key):
            return error if key == parent["patch_id"] else {"status": "no_counterexample"}

        def describe_nodes(self, current):
            work["describe"] += 1
            if unknown_catalog:
                raise RuntimeError("unknown catalog outcome")
            code = current["request"]["replacement"].splitlines()[0]
            return {
                **pilot.node_edits.build_catalog(
                    current,
                    [
                        {
                            "kind": "statement",
                            "start_byte": 0,
                            "end_byte": len(code.encode()),
                            "code": code,
                            "selection_basis": "conservative_statement_tokens",
                        }
                    ],
                ),
                "ast_parse_invocations": 1,
            }

        def validate_nodes(self, current, catalog, action):
            work["validate"] += 1
            if reject:
                return {
                    "status": "node_rejected",
                    "structural_validated": False,
                    "reason": "replacement has two statements",
                    "ast_parse_invocations": 2,
                }
            request, revision = pilot.node_edits.apply_edit(current, catalog, action)
            return {
                "status": "node_validated",
                "structural_validated": True,
                "updated_request": request,
                "revision": revision,
                "candidate_sha256": hashlib.sha256(
                    request["replacement"].encode()
                ).hexdigest(),
                "ast_parse_invocations": 2,
            }

        def hypothesis(self, request):
            work["early"] += 1
            sha = hashlib.sha256(request["replacement"].encode()).hexdigest()
            child = {"patch_id": "c" * 64, "candidate_sha256": sha, "request": request}
            patches[child["patch_id"]] = child
            return {
                "patch_id": child["patch_id"],
                "candidate_sha256": sha,
                "status": "no_counterexample",
                "compiled": True,
                "executed": True,
                "compiler_work_performed": True,
                "experiments_executed": 1,
            }

        def promote(self, key, *_a, **_k):
            work["full"] += 1
            assert (
                key == "c" * 64 and patches[key]["request"]["replacement"] == "x=2;\ny=1;"
            )
            if unknown_full:
                raise RuntimeError("unknown native outcome")
            if full_failed:
                return {
                    "status": "public_correctness_failed",
                    "public_passed": False,
                    "failure": {"kind": "numerical", "detail": "full-only counterexample"},
                }
            return {
                "public_passed": True,
                "closed_passed": True,
                "substantive_simd": True,
                "speed": {"status": "confirmed"},
            }

    monkeypatch.setattr(node_patch_tools, "NodePatchTools", Tools)

    def generate(packet, protocol, ledger, stage, _tokens, _deadline):
        payload = {"messages": packet, "parameters": protocol["parameters"]}
        saved = ledger.success(stage, payload)
        if saved:
            return saved
        turn = int(stage.split("-")[-1])
        ticket = ledger.reserve(stage, payload)
        work["model"] += 1
        shown = json.loads(packet[-1]["content"])
        prompts.append(shown)
        kind = action_kinds[turn]
        if kind == "invalid":
            content = "{"
        elif kind == "finish":
            content = json.dumps({"action": "finish", "reason": "done"})
        else:
            content = json.dumps(
                {
                    "action": "revise",
                    "patch_id": "current",
                    "edits": [
                        {
                            "target_id": shown["editable_targets"][0]["target_id"],
                            "code": "x=2;",
                        }
                    ],
                    "reason": "current error",
                }
            )
        reply = {
            "usage": {"total_tokens": 7},
            "choices": [{"finish_reason": "stop", "message": {"content": content}}],
        }
        ledger.finish(ticket, status="success", response=reply)
        return reply

    monkeypatch.setattr(pilot.reference, "request", generate)
    return folder, work, prompts


def test_node_edit_promotes_identical_saved_bytes_and_finished_run_is_not_repeated(
    tmp_path, monkeypatch
):
    folder, work, prompts = controller(tmp_path, monkeypatch)
    state = pilot.run(folder)
    assert work == {"model": 1, "describe": 1, "validate": 1, "early": 1, "full": 1}
    assert state["counters"]["candidates"] == 1
    assert (
        prompts[0]["editable_targets"][0]["selection_basis"]
        == "conservative_statement_tokens"
    )
    assert "instruction_reference" not in prompts[0]
    assert pilot.run(folder) == state
    assert work["model"] == work["full"] == 1


def test_rejected_edit_feedback_retains_rejection_and_current_compiler_error(
    tmp_path, monkeypatch
):
    folder, work, prompts = controller(
        tmp_path, monkeypatch, reject=True, action_kinds=("revise", "finish")
    )
    state = pilot.run(folder)
    focus = prompts[1]["current_failure"]
    assert focus["reason"] == "replacement has two statements"
    assert "original issue" in focus["underlying_current_failure"]["diagnostic"]
    assert work["early"] == work["full"] == 0
    assert state["model_calls"] == 2 and state["tokens"] == 14


def test_bad_json_after_full_failure_does_not_erase_full_check_evidence(
    tmp_path, monkeypatch
):
    folder, work, prompts = controller(
        tmp_path,
        monkeypatch,
        full_failed=True,
        action_kinds=("revise", "invalid", "finish"),
    )
    state = pilot.run(folder)
    focus = prompts[2]["current_failure"]
    assert focus["status"] == "invalid_action"
    assert (
        focus["underlying_current_failure"]["failure"]["detail"]
        == "full-only counterexample"
    )
    assert work["full"] == 1 and state["model_calls"] == 3


@pytest.mark.parametrize("elapsed", [1790, 4000])
def test_unknown_full_outcome_is_not_dispatched_again_on_expired_resume(
    tmp_path, monkeypatch, elapsed
):
    folder, work, _ = controller(tmp_path, monkeypatch, unknown_full=True)
    with pytest.raises(RuntimeError, match="unknown native"):
        pilot.run(folder)
    state = pilot.base.read(folder / "state.json")
    assert state["counters"]["candidates"] == 1
    assert state["unresolved_tool_stages"] == ["full-0"]
    state["started_at"] = time.time() - elapsed
    write_json(folder / "state.json", state)
    with pytest.raises(ValueError, match="reserved or failed"):
        pilot.run(folder)
    assert work["model"] == work["early"] == work["full"] == 1


def test_partial_compile_progress_is_distinct_from_a_compiling_candidate():
    parent = {
        "status": "compile_failed",
        "reports": [{"error": "a.cpp:1:1: error: first issue"}],
    }
    child = {
        "status": "compile_failed",
        "compiled": False,
        "reports": [{"error": "a.cpp:2:1: error: different issue"}],
    }
    progress = pilot.compile_progress(parent, child)
    assert progress["previous_first_error_not_repeated"] is True
    assert progress["candidate_compiles"] is False


def test_uncertain_catalog_stays_spent_and_requires_audit_after_expiry(
    tmp_path, monkeypatch
):
    folder, work, _ = controller(tmp_path, monkeypatch, unknown_catalog=True)
    with pytest.raises(RuntimeError, match="unknown catalog"):
        pilot.run(folder)
    state = pilot.base.read(folder / "state.json")
    assert state["counters"]["ast_requests"] == 1
    state["started_at"] = time.time() - 4000
    write_json(folder / "state.json", state)
    with pytest.raises(ValueError, match="reserved or failed"):
        pilot.run(folder)
    state = pilot.base.read(folder / "state.json")
    assert state["status"] == "needs_attention"
    assert state["counters"]["ast_requests"] == 1 and work["describe"] == 1
    assert work["model"] == 0


def test_success_reply_with_missing_usage_is_not_claimed_to_have_known_tokens(tmp_path):
    model = CallLedger(tmp_path / "model.sqlite3", binding="x", limit=1)
    native = CallLedger(tmp_path / "native.sqlite3", binding="x", limit=1)
    ticket = model.reserve("turn-0", {})
    model.finish(ticket, status="success", response={"choices": []})
    costs = pilot.recorded_costs(model, native)
    assert costs["model_calls"] == 1
    assert costs["tokens_known"] is False and costs["unresolved_model_stages"] == ["turn-0"]


@pytest.mark.parametrize("name", ["calls.sqlite3", "tools.sqlite3"])
def test_missing_prepared_ledger_never_creates_a_fresh_budget(tmp_path, monkeypatch, name):
    folder, work, _ = controller(tmp_path, monkeypatch)
    (folder / name).unlink()
    with pytest.raises(ValueError, match="ledger missing"):
        pilot.run(folder)
    assert not (folder / name).exists()
    assert not any(work.values())
