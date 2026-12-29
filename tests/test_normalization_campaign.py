import json

import pytest

from Backend.candidate_patch import digest
from eval.tsvc151 import normalization_campaign as campaign

ORIGINAL = "void example(){ original(); }"
TASK = "void example(){ synthetic(); }"
NORMAL = "void example(){ normalized(); }"
FINAL = "void example(){ generated(); }"
REGION = "a" * 24
HYPOTHESIS = {
    "action": "hypothesis",
    "hypothesis": "Preserve reads, writes and dependencies.",
}


def patch(text):
    return {"region_id": REGION, "replacement": text, "claim": "Unverified", "headers": []}


def action(text):
    return {"action": "normalize", **patch(text)}


def describe(source):
    return {
        "source_sha256": digest(source),
        "regions": [
            {
                "region_id": REGION,
                "kind": "BODY_INTERIOR",
                "start": 0,
                "end": len(source.encode()),
                "code": source,
            }
        ],
        "function": source,
    }


def rebase(original, candidate):
    assert original == ORIGINAL
    return patch(candidate)


def analysis(original, normalized):
    assert original == ORIGINAL
    proposals = (
        []
        if normalized == TASK
        else [
            {
                "proposal_id": "supplied-generator-id",
                "original_request": patch(FINAL),
                "final_source": FINAL,
                "final_sha256": digest(FINAL),
            }
        ]
    )
    return {
        "source_sha256": digest(original),
        "normalized_sha256": digest(normalized),
        "supported": bool(proposals),
        "proposals": proposals,
        "unsupported_reason": None if proposals else "loop increment shape unsupported",
    }


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign, "ROOT", tmp_path)
    monkeypatch.setattr(campaign, "hashes", lambda: {"frozen": "yes"})
    monkeypatch.setattr(campaign, "implementation_hash", lambda: "implementation")
    monkeypatch.setattr(campaign, "source_contract", lambda _source: {"strict": True})
    (tmp_path / "original.cpp").write_text(ORIGINAL)
    monkeypatch.setattr(
        campaign.base,
        "cohort",
        lambda: [{"id": "s1", "source": "original.cpp", "source_sha256": digest(ORIGINAL)}],
    )

    def create(calls=4, task=TASK, generator_version="v2"):
        folder = tmp_path / "campaign"
        budget = {
            "audit": {"complete": True},
            "cases": {"s1": {"remaining_requests": 75, "quarantined": False}},
        }
        manifest = campaign.prepare(
            folder,
            budget,
            cases=["s1"],
            calls_per_case=calls,
            task_sources={"s1": task},
            generator_version=generator_version,
        )
        return folder / "s1", manifest

    return create


class Tools:
    case = {"minimum_n": 40}
    early = []
    full = []
    fail_source = None

    def __init__(self, _folder, source, _case):
        assert source == ORIGINAL
        self.source = source
        self.saved = {}

    def describe(self):
        return describe(self.source)

    def hypothesis(self, request):
        candidate = request["replacement"]
        self.early.append((self.source, candidate))
        patch_id = digest(candidate)
        self.saved[patch_id] = candidate
        passed = candidate != self.fail_source
        return {
            "status": "no_counterexample" if passed else "counterexample",
            "executed": True,
            "patch_id": patch_id,
            "candidate_sha256": digest(candidate),
            "input_recipe": {"seed": 17},
        }

    def promote(self, patch_id, output, _protocol, timeout):
        assert timeout > 0
        candidate = self.saved[patch_id]
        self.full.append((self.source, candidate, str(output)))
        return {
            "public_passed": True,
            "closed_passed": True,
            "binding": {"candidate_sha256": digest(candidate)},
            "speed": {"status": "not_confirmed"},
        }


def execute(folder, actions, **kwargs):
    Tools.early, Tools.full = [], []
    actions = iter(actions)
    protocol = campaign.read(folder / "protocol.json")

    def model(messages, _protocol, ledger, stage, _used, _deadline):
        ticket = ledger.reserve(stage, {"messages": messages})
        response = {
            "choices": [
                {"finish_reason": "stop", "message": {"content": json.dumps(next(actions))}}
            ],
            "usage": {"total_tokens": 10},
        }
        ledger.finish(ticket, status="success", response=response)
        return response

    def budget():
        ledger = campaign.CallLedger(
            folder / "calls.sqlite3",
            binding=campaign.identity(protocol),
            limit=protocol["calls"],
        )
        return {
            "audit": {"complete": True},
            "cases": {
                "s1": {"remaining_requests": 75 - len(ledger.rows()), "quarantined": False}
            },
        }

    return campaign.run_case(
        folder,
        tools_factory=Tools,
        model_request=model,
        bridge_analyze=kwargs.pop("bridge_analyze", analysis),
        rebase_candidate=rebase,
        describe=describe,
        budget_provider=kwargs.pop("budget_provider", budget),
        **kwargs,
    )


def test_original_is_reference_for_seed_normalization_and_final(prepared):
    folder, _ = prepared(3)
    state = execute(
        folder,
        [HYPOTHESIS, action(NORMAL), {"action": "finish", "reason": "No next action"}],
    )
    assert state["status"] == "model_finished"
    assert [candidate for _, candidate in Tools.early] == [TASK, NORMAL, FINAL]
    assert all(reference == ORIGINAL for reference, *_ in Tools.early + Tools.full)
    assert (
        state["seed_full_checks"]
        == state["normalization_full_checks"]
        == state["final_full_checks"]
        == 1
    )
    packet = campaign.read(folder / "turn-000/messages.json")["messages"][-1]["content"]
    assert TASK in packet
    assert ORIGINAL not in packet  # Synthetic task never exposes ready original code.
    assert state["model_calls"] == 3
    assert state["known_tokens"] == 30


def test_failed_normalization_never_reaches_final(prepared, monkeypatch):
    monkeypatch.setattr(Tools, "fail_source", NORMAL)
    folder, _ = prepared(2)
    state = execute(folder, [HYPOTHESIS, action(NORMAL)])
    assert [candidate for _, candidate in Tools.early] == [TASK, NORMAL]
    assert state["normalization_full_checks"] == state["final_early_checks"] == 0
    assert state["feedback"]["stage"] == "normalization_failed"


def test_unverified_synthetic_seed_stops_before_any_model_request(prepared, monkeypatch):
    monkeypatch.setattr(Tools, "fail_source", TASK)
    folder, _ = prepared()
    state = execute(folder, [])
    assert state["status"] == "seed_failed_validation"
    assert state["model_calls"] == 0
    assert state["seed_early_checks"] == 1
    assert state["seed_full_checks"] == 0


def test_unsupported_normalization_returns_reasons_without_native_dispatch(prepared):
    folder, _ = prepared(2)
    state = execute(folder, [HYPOTHESIS, action(TASK)])
    assert state["feedback"]["stage"] == "generator_unsupported"
    assert state["feedback"]["correctness_checked"] is False
    assert state["normalization_early_checks"] == state["final_early_checks"] == 0
    assert [candidate for _, candidate in Tools.early] == [TASK]


def test_repeated_normalization_spends_call_without_rechecking_native(prepared):
    folder, _ = prepared(3)
    state = execute(folder, [HYPOTHESIS, action(NORMAL), action(NORMAL)])
    assert state["model_calls"] == 3
    assert state["normalization_early_checks"] == state["final_early_checks"] == 1
    assert state["feedback"]["stage"] == "duplicate_normalization"


def test_reference_identity_is_valid_normalization_not_optimization(prepared):
    folder, _ = prepared(2)
    state = execute(folder, [HYPOTHESIS, action(ORIGINAL)])
    assert state["reference_identity_normalizations"] == 1
    assert state["normalization_early_checks"] == 0
    assert state["final_full_checks"] == 1


def test_stale_final_hash_cannot_dispatch_native(prepared):
    def stale(original, normalized):
        result = analysis(original, normalized)
        if result["proposals"]:
            result["proposals"][0]["final_sha256"] = "wrong"
        return result

    folder, _ = prepared(2)
    state = execute(folder, [HYPOTHESIS, action(NORMAL)], bridge_analyze=stale)
    assert state["status"] == "audit_required"
    assert state["final_early_checks"] == 0


def test_historical_budget_is_not_reset_and_external_spending_stops(prepared):
    folder, manifest = prepared()
    assert manifest["total_call_cap"] == 4
    protocol = campaign.read(folder / "protocol.json")
    assert protocol["historical_budget"]["remaining_requests"] == 75
    state = execute(
        folder,
        [],
        budget_provider=lambda: {
            "audit": {"complete": True},
            "cases": {"s1": {"remaining_requests": 74}},
        },
    )
    assert state["status"] == "audit_required"
    assert state["model_calls"] == 0


def test_interrupted_task_never_implicitly_restarts(prepared):
    folder, _ = prepared()
    campaign.write_json(folder / "state.json", {"status": "running"})
    state = execute(folder, [])
    assert state["status"] == "audit_required"
    assert Tools.early == []


def test_selected_flat_generator_is_used_for_task_and_normalization(prepared, monkeypatch):
    from eval.tsvc151 import flat_generator_analysis

    providers = []

    def bridge(folder, original, normalized, *, timeout):
        assert timeout > 0
        providers.append(folder)
        return analysis(original, normalized)

    monkeypatch.setattr(flat_generator_analysis, "collect", bridge)
    folder, _ = prepared(2, task=ORIGINAL, generator_version="v3")
    result = execute(folder, [HYPOTHESIS, action(NORMAL)], bridge_analyze=None)
    assert [p.name for p in providers] == [digest(ORIGINAL), digest(NORMAL)]
    assert all(p.parent == folder / "flat-analysis" for p in providers)
    assert result["normalization_full_checks"] == result["final_full_checks"] == 1
    packet = campaign.read(folder / "turn-000/messages.json")["messages"][-1]["content"]
    assert json.loads(packet)["generator_version"] == "v3"


def test_unknown_generator_version_is_rejected_before_preparation(prepared):
    with pytest.raises(ValueError, match="generator version"):
        prepared(generator_version="invented")
