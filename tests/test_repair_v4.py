import json
import time

import pytest

from Backend.atomic_json import write_json
from eval.tsvc151 import repair_dialogue_v4 as dialogue
from eval.tsvc151 import repair_pilot_v4 as pilot
from eval.tsvc151.model_call_ledger import CallLedger


def analysis():
    return {
        "action": "analyze",
        "reads": ["read a[i] at the current input index"],
        "writes": ["write b[j] at the current output index"],
        "index_updates": ["increase i by one each iteration"],
        "dependencies": ["unknown"],
        "region_id": "SOURCE",
    }


def test_fresh_analysis_explains_addresses_and_index_changes_in_words():
    assert dialogue.parse_action(json.dumps(analysis())) == analysis()
    algebraic = {
        **analysis(),
        "reads": ["a[i]"],
        "writes": ["b[k]"],
        "index_updates": ["i+=1", "k=j+1"],
    }
    assert dialogue.parse_action(json.dumps(algebraic)) == algebraic
    assert "Explain actual array element addresses" in pilot.SYSTEM
    assert "how indices change" in pilot.SYSTEM


def test_wire_replaces_old_seed_with_latest_proposal_without_changing_source():
    rid = "d" * 24
    seed = {
        "patch_id": "a" * 64,
        "request": {"region_id": rid, "replacement": "old seed text"},
    }
    latest = {
        "patch_id": "b" * 64,
        "request": {"region_id": rid, "replacement": "latest corrected text"},
    }
    context = {
        "source": "immutable SOURCE",
        "source_regions": {
            "regions": [{"region_id": rid, "kind": "FOR_STMT", "code": "loop"}]
        },
        "debug_failed_seed": {"proposal": seed, "result": {"status": "compile_failed"}},
    }
    row = {
        "turn": 0,
        "action": {"action": "revise", "patch_id": seed["patch_id"]},
        "proposal": latest,
        "result": {"status": "compile_failed"},
        "remaining": {
            "allowed_actions": ["revise", "finish"],
            "eligible_patch_ids": [],
            "current_patch_id": latest["patch_id"],
        },
    }
    wire = dialogue.build_messages("system", context, [row])
    assert "old seed text" not in json.dumps(wire)
    assert "latest corrected text" in json.dumps(wire)
    assert context["debug_failed_seed"]["proposal"] == seed
    assert context["source"] == "immutable SOURCE"


def test_seed_counterexample_survives_invalid_action_without_duplicating_old_code():
    rid = "d" * 24
    proposal = {
        "patch_id": "a" * 64,
        "request": {"region_id": rid, "replacement": "OLD_SEED_CODE"},
    }
    recipe = {
        "n": 40,
        "offset": 1,
        "seed": 17,
        "profile": 3,
        "index_pattern": 0,
        "arrays": {"a": "80000000"},
    }
    failure = {
        "status": "memory_error",
        "diagnostics": ["AddressSanitizer out of bounds"],
        "counterexample": {"input_recipe": recipe, "access_width": 16},
    }
    context = {
        "source": "immutable SOURCE",
        "source_regions": {
            "regions": [{"region_id": rid, "kind": "FOR_STMT", "code": "source loop"}]
        },
        "debug_failed_seed": {
            "proposal": proposal,
            "result": failure,
            "origin": "paid v3 continuation seed",
        },
    }
    row = {
        "turn": 0,
        "action": {"action": "invalid"},
        "proposal": proposal,
        "result": {"status": "invalid_action", "error": "malformed JSON"},
        "remaining": {
            "allowed_actions": ["revise", "finish"],
            "eligible_patch_ids": [],
            "current_patch_id": proposal["patch_id"],
        },
    }
    wire = dialogue.build_messages("system", context, [row])
    memory = json.loads(wire[2]["content"])
    retained = memory["initial_debug_seed_failure"]
    assert retained["result"]["counterexample"]["input_recipe"] == recipe
    assert "AddressSanitizer" in json.dumps(retained)
    assert retained["origin"] == "paid v3 continuation seed"
    assert retained["originating_proposal_still_current"] is True
    assert "OLD_SEED_CODE" not in wire[1]["content"]
    assert "OLD_SEED_CODE" not in wire[2]["content"]
    latest = json.loads(wire[-1]["content"])["current_saved_proposal"]
    assert latest["request"]["replacement"] == "OLD_SEED_CODE"
    assert context["debug_failed_seed"]["result"] == failure
    assert context["source"] == "immutable SOURCE"


def continued_debug(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "ROOT", tmp_path)
    monkeypatch.setattr(pilot.old, "terminal_receipt", lambda *_a, **_kw: None)
    source = "void f(){original();}"
    folder = tmp_path / "work/repair-interaction-20261112/run-v3-final/s124"
    folder.mkdir(parents=True)
    (folder / "source.cpp").write_text(source, encoding="utf-8")
    write_json(folder / "protocol.json", {"source_sha256": pilot.digest(source)})
    write_json(folder / "state.json", {"status": "finished"})
    proposal = {
        "patch_id": "b" * 64,
        "candidate_sha256": "c" * 64,
        "request": {
            "region_id": "d" * 24,
            "claim": "unverified change",
            "replacement": "current modified bytes",
            "headers": ["immintrin.h"],
        },
    }
    write_json(
        folder / "results.json",
        [
            {"turn": 0, "action": analysis(), "result": {"status": "analysis_recorded"}},
            {
                "turn": 1,
                "action": {"action": "revise"},
                "proposal": proposal,
                "result": {"status": "compile_failed"},
            },
            {
                "turn": 2,
                "action": {"action": "invalid"},
                "proposal": proposal,
                "result": {"status": "invalid_action"},
            },
        ],
    )

    class Tools:
        def get_patch(self, patch_id):
            assert patch_id == proposal["patch_id"]
            return proposal

    monkeypatch.setattr(pilot, "_tool", lambda *_a, **_kw: Tools())
    return folder, source, proposal


def test_latest_saved_v3_proposal_and_analysis_are_continued_exactly(tmp_path, monkeypatch):
    folder, source, proposal = continued_debug(tmp_path, monkeypatch)
    seed, prior = pilot.debug_continuation("s124", source)
    assert seed["request"] == proposal["request"]
    assert seed["patch_id"] == proposal["patch_id"]
    assert seed["candidate_sha256"] == proposal["candidate_sha256"]
    assert seed["request_sha256"] == pilot.identity(proposal["request"])
    assert seed["source_sha256"] == pilot.digest(source)
    assert (
        prior["action"] == analysis() and prior["status"] == "UNVERIFIED MODEL ASSUMPTIONS"
    )
    assert prior["origin_turn"] == 0
    assert (folder / "source.cpp").read_text() == source
    with pytest.raises(ValueError, match="SOURCE differs"):
        pilot.debug_continuation("s124", source + "changed")


def test_new_protocol_json_object_budget_and_independent_transfer(tmp_path, monkeypatch):
    _folder, source, proposal = continued_debug(tmp_path, monkeypatch)
    monkeypatch.setattr(pilot, "DEBUG", ("s124",))
    monkeypatch.setattr(pilot, "TRANSFER", ("s1221",))
    monkeypatch.setattr(pilot, "CASES", ("s124", "s1221"))
    monkeypatch.setattr(pilot, "hashes", dict)
    monkeypatch.setattr(pilot, "implementation_hash", lambda: "implementation")
    monkeypatch.setattr(
        pilot,
        "historical_counts",
        lambda: {"counts": {"s124": 11, "s1221": 0}, "calls": []},
    )
    monkeypatch.setattr(
        pilot, "carried_usage", lambda _case: dict.fromkeys(pilot.LIMITS, 0)
    )
    receipt = tmp_path / "work/repair-interaction-20261112/runtime-v3-receipt.json"
    write_json(receipt, {"context": 24576, "gpu_layers": 26})
    corpus = []
    for case in pilot.CASES:
        file = tmp_path / (case + ".cpp")
        file.write_text(source, encoding="utf-8")
        corpus.append(
            {"id": case, "source": file.name, "source_sha256": pilot.digest(source)}
        )
    monkeypatch.setattr(pilot, "catalog", lambda: {"cases": corpus})
    output = tmp_path / "work/new-v4"
    pilot.prepare(
        output,
        budgets={
            "cases": [
                {"id": case, "budget_history_status": "available", "remaining_requests": 94}
                for case in pilot.CASES
            ]
        },
    )
    debug = pilot.read(output / "s124/protocol.json")
    transfer = pilot.read(output / "s1221/protocol.json")
    assert debug["parameters"]["response_format"] == {"type": "json_object"}
    assert debug["task_caps"]["calls"] == 16
    assert debug["task_caps"]["compilation_requests"] == 12
    assert debug["task_caps"]["experiments"] == 6
    assert debug["seed"]["request"] == proposal["request"]
    assert debug["prior_model_analysis"]["action"] == analysis()
    assert transfer["seed"] is None and transfer["prior_model_analysis"] is None
    assert (output / "s124/source.cpp").read_text() == source


def test_no_duplicate_paid_analysis_for_continued_source(tmp_path, monkeypatch):
    folder = tmp_path / "s124"
    folder.mkdir()
    source = "immutable source"
    key = "a" * 64
    proposal = {
        "patch_id": key,
        "candidate_sha256": "b" * 64,
        "request": {"claim": "c", "region_id": "d" * 24, "replacement": "current"},
    }
    protocol = {
        **pilot.LIMITS,
        "case": "s124",
        "phase": "debug",
        "seed": {},
        "prior_model_analysis": {
            "action": analysis(),
            "status": "UNVERIFIED MODEL ASSUMPTIONS",
        },
        "source_sha256": pilot.digest(source),
        "helpers": {},
        "implementation": "impl",
        "system": "system",
        "context_tokens": 24576,
        "tool_dispatch_limit": 17,
        "parameters": {"max_tokens": 6144, "response_format": {"type": "json_object"}},
    }
    (folder / "source.cpp").write_text(source, encoding="utf-8")
    write_json(folder / "protocol.json", protocol)
    write_json(folder / "state.json", {"status": "prepared"})
    write_json(
        folder / "seed-result.json",
        {
            "proposal": proposal,
            "result": {"status": "compile_failed", "experiments_executed": 0},
        },
    )
    for name, limit in (("calls", protocol["calls"]), ("tools", 17)):
        CallLedger(
            folder / (name + ".sqlite3"), binding=pilot.identity(protocol), limit=limit
        )
    monkeypatch.setattr(pilot, "hashes", dict)
    monkeypatch.setattr(pilot, "implementation_hash", lambda: "impl")
    monkeypatch.setattr(
        pilot,
        "initialize",
        lambda *_a: {
            "source": source,
            "source_regions": {"regions": []},
            "carried_model_analysis": protocol["prior_model_analysis"],
        },
    )
    sent = []

    def request(messages, _p, ledger, stage, _tokens, _deadline):
        sent.append(messages)
        ticket = ledger.reserve(stage, {"messages": messages})
        reply = {
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "content": json.dumps(
                            {"action": "finish", "reason": "no useful repair"}
                        )
                    },
                }
            ],
            "usage": {"total_tokens": 7},
        }
        ledger.finish(ticket, status="success", response=reply)
        return reply

    monkeypatch.setattr(pilot, "request", request)
    state = pilot.run_case(folder)
    assert state["model_calls"] == 1 and len(sent) == 1
    assert state["counters"]["compilation_requests"] == 1
    assert pilot.run_case(folder) == state and len(sent) == 1
    assert (folder / "source.cpp").read_text() == source


def test_task_budget_carries_v2_v3_and_v4_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "ROOT", tmp_path)
    for index, version in enumerate(
        ("tsvc-minimal-repair-v2", "tsvc-minimal-repair-v3", pilot.VERSION)
    ):
        folder = tmp_path / f"work/prior{index}/s124"
        folder.mkdir(parents=True)
        write_json(
            folder.parent / "repair-pilot.json",
            {"version": version, "tasks": [{"case": "s124", "directory": "s124"}]},
        )
        write_json(
            folder / "state.json",
            {"status": "finished", "seconds": 7, "counters": {"compilation_requests": 1}},
        )
        ledger = CallLedger(folder / "calls.sqlite3", binding="b", limit=3)
        ticket = ledger.reserve("turn0", {})
        ledger.finish(ticket, status="success", response={"usage": {"total_tokens": 17}})
        tools = CallLedger(folder / "tools.sqlite3", binding="b", limit=3)
        ticket = tools.reserve("probe", {})
        tools.finish(ticket, status="success", response={"status": "compile_error"})
    usage = pilot.carried_usage("s124")
    assert usage["calls"] == 3 and usage["tokens"] == 51 and usage["seconds"] == 21
    assert usage["compilation_requests"] == 3


@pytest.mark.parametrize("identity_matches", [True, False])
def test_seed_replay_charged_and_exact_identity_checked(
    tmp_path, monkeypatch, identity_matches
):
    source = "immutable original"
    proposal = {
        "patch_id": "a" * 64,
        "candidate_sha256": "b" * 64,
        "request": {"region_id": "d" * 24, "claim": "c", "replacement": "model bytes"},
    }
    write_json(tmp_path / "source-measurement.json", {})
    write_json(tmp_path / "baseline/cases/s124.json", {})
    monkeypatch.setattr(
        pilot.old,
        "native",
        lambda *_a, **_kw: {"passed": True, "source_sha256": pilot.digest(source)},
    )
    monkeypatch.setattr(
        pilot, "build_brief", lambda *_a, **_kw: {"base": {"source": source}, "facts": {}}
    )

    class Tools:
        def describe(self):
            return {"regions": []}

        def hypothesis(self, value):
            assert value == proposal["request"]
            return {
                "patch_id": proposal["patch_id"] if identity_matches else "c" * 64,
                "candidate_sha256": proposal["candidate_sha256"],
                "experiments_executed": 1,
                "status": "counterexample",
            }

        def get_patch(self, patch_id):
            assert patch_id == proposal["patch_id"]
            return proposal

    monkeypatch.setattr(pilot, "_tool", lambda *_a, **_kw: Tools())
    protocol = {
        **pilot.LIMITS,
        "case": "s124",
        "context_tokens": 24576,
        "edit_limits": pilot.EDIT_LIMITS,
        "seed": proposal,
        "prior_model_analysis": {
            "action": analysis(),
            "status": "UNVERIFIED MODEL ASSUMPTIONS",
        },
    }
    ledger = CallLedger(tmp_path / "tools.sqlite3", binding="b", limit=17)
    if identity_matches:
        context = pilot.initialize(
            tmp_path, source, protocol, {"started_at": time.time()}, ledger
        )
        assert context["remaining"]["compilation_requests"] == 11
        assert context["remaining"]["experiments"] == 5
        assert "analyze" not in context["remaining"]["allowed_actions"]
        assert context["carried_model_analysis"] == protocol["prior_model_analysis"]
        assert context["source"] == source
        assert ledger.rows()[0]["status"] == "success"
    else:
        with pytest.raises(ValueError, match="changed exact"):
            pilot.initialize(
                tmp_path, source, protocol, {"started_at": time.time()}, ledger
            )
        assert ledger.rows()[0]["status"] == "uncertain"
