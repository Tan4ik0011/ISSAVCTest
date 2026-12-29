import json

import pytest

from Backend.candidate_patch import digest
from eval.tsvc151 import matrix33_campaign as campaign

REGION = "a" * 24


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign, "ROOT", tmp_path)
    monkeypatch.setattr(campaign, "hashes", lambda: {"test": "frozen"})
    monkeypatch.setattr(campaign, "implementation_hash", lambda: "implementation")
    source = "void example() { old(); }"
    (tmp_path / "input.cpp").write_text(source)
    monkeypatch.setattr(
        campaign,
        "cohort",
        lambda: [{"id": "s1", "source": "input.cpp", "source_sha256": digest(source)}],
    )

    def create(calls=6, quarantined=False):
        output = tmp_path / f"campaign-{calls}-{quarantined}"
        snapshot = {
            "audit": {"complete": True},
            "cases": {
                "s1": {"remaining_requests": calls, "quarantined": quarantined, "spent": 94}
            },
        }
        manifest = campaign.prepare(output, snapshot)
        return output / "s1", manifest

    return create


class Tools:
    case = {"minimum_n": 40}
    early_calls = []
    full_calls = []

    def __init__(self, _folder, source, _case):
        self.source = source

    def describe(self):
        return {
            "regions": [
                {
                    "region_id": REGION,
                    "start": 0,
                    "end": len(self.source.encode()),
                    "code": self.source,
                }
            ],
            "visible_declarations": ["old is provided by source"],
        }

    def hypothesis(self, patch):
        self.early_calls.append(patch)
        return {
            "status": "no_counterexample",
            "executed": True,
            "patch_id": "saved-exact-id",
        }

    def promote(self, patch_id, _output, _protocol, timeout):
        assert timeout > 0
        self.full_calls.append(patch_id)
        return {
            "public_passed": True,
            "closed_passed": True,
            "speed": {"status": "confirmed"},
        }


def model(actions):
    actions = iter(actions)

    def dispatch(messages, _protocol, ledger, stage, _used_tokens, _deadline):
        ticket = ledger.reserve(stage, {"messages": messages})
        reply = {
            "choices": [
                {"finish_reason": "stop", "message": {"content": json.dumps(next(actions))}}
            ],
            "usage": {"total_tokens": 10},
        }
        ledger.finish(ticket, status="success", response=reply)
        return reply

    return dispatch


def execute(folder, actions, **kwargs):
    Tools.early_calls = []
    Tools.full_calls = []
    protocol = campaign.read(folder / "protocol.json")

    def budget():
        ledger = campaign.CallLedger(
            folder / "calls.sqlite3",
            binding=campaign.identity(protocol),
            limit=protocol["calls"],
        )
        return {
            "audit": {"complete": True},
            "cases": {
                "s1": {
                    "remaining_requests": protocol["historical_budget"][
                        "remaining_requests"
                    ]
                    - len(ledger.rows()),
                    "quarantined": False,
                }
            },
        }

    return campaign.run_case(
        folder,
        tools_factory=Tools,
        model_request=model(actions),
        budget_provider=kwargs.pop("budget_provider", budget),
        diagnostic_provider=lambda _folder, source, _case: {
            "source_sha256": digest(source)
        },
        proposal_provider=lambda _source, _description: {
            "proposals": [
                {
                    "proposal_id": "known",
                    "request": {
                        "region_id": REGION,
                        "replacement": "void example() { changed(); }",
                        "claim": "test",
                    },
                }
            ]
        },
        **kwargs,
    )


HYPOTHESIS = {
    "action": "hypothesis",
    "hypothesis": "Read old state; preserve dependency and indices.",
}


def test_prepare_preserves_expenses_and_quarantine_without_dispatch(prepared):
    folder, manifest = prepared(105, True)
    protocol = campaign.read(folder / "protocol.json")
    assert manifest["total_call_cap"] == 0
    assert protocol["historical_budget"]["spent"] == 94
    assert not (folder / "calls.sqlite3").exists()
    assert manifest["large_run_launched"] is False


def test_generated_selection_checks_exact_saved_id(prepared):
    folder, _ = prepared(3)
    state = execute(
        folder,
        [
            HYPOTHESIS,
            {"action": "list_transformations"},
            {"action": "check_generated", "proposal_id": "known"},
        ],
    )
    assert state["status"] == "gain_pending_manual_review"
    assert state["model_calls"] == 3
    assert state["early_checks"] == state["checks"] == 1
    assert Tools.full_calls == ["saved-exact-id"]
    assert state["native_operations"] == 4


def test_repeated_original_spends_calls_without_native_checks(prepared):
    folder, _ = prepared()
    original = (folder / "source.cpp").read_text()
    duplicate = {
        "action": "generate",
        "region_id": REGION,
        "replacement": original,
        "claim": "unchanged",
    }
    state = execute(folder, [HYPOTHESIS] + [duplicate] * 5)
    assert state["status"] == "stalled_repeated_candidates"
    assert state["model_calls"] == 6
    assert state["early_checks"] == state["checks"] == 0
    assert Tools.early_calls == Tools.full_calls == []


def test_bad_request_is_charged_and_no_invented_id_executes(prepared):
    folder, _ = prepared(2)
    state = execute(
        folder, [HYPOTHESIS, {"action": "check_generated", "proposal_id": "invented"}]
    )
    assert state["status"] == "model_budget_exhausted"
    assert state["model_calls"] == 2
    assert state["checks"] == 0
    assert state["current_feedback"]["stage"] == "request_rejected"


def test_interrupted_case_never_implicitly_restarts(prepared):
    folder, _ = prepared()
    campaign.write_json(folder / "state.json", {"status": "running"})
    state = execute(folder, [])
    assert state["status"] == "audit_required"


def test_uncertain_native_failure_stops_instead_of_retrying(prepared, monkeypatch):
    folder, _ = prepared()

    def fail(_self, _patch):
        raise ValueError("runner interrupted")

    monkeypatch.setattr(Tools, "hypothesis", fail)
    state = execute(
        folder,
        [
            HYPOTHESIS,
            {
                "action": "generate",
                "region_id": REGION,
                "replacement": "void example() { changed(); }",
                "claim": "test",
            },
        ],
    )
    assert state["status"] == "audit_required"
    assert state["model_calls"] == 2
    assert state["native_operations"] == 3


def test_external_spending_stops_before_any_model_call(prepared):
    folder, _ = prepared()
    state = execute(
        folder,
        [],
        budget_provider=lambda: {
            "audit": {"complete": True},
            "cases": {"s1": {"remaining_requests": 5, "quarantined": False}},
        },
    )
    assert state["status"] == "audit_required"
    assert state["model_calls"] == 0


def test_indeterminate_fingerprint_stops_without_native_candidate_work(prepared):
    class Registry:
        def __init__(self, *_args, **_kwargs):
            pass

        def reserve(self, *_args, **_kwargs):
            return {"status": "indeterminate"}

    folder, _ = prepared()
    state = execute(
        folder,
        [
            HYPOTHESIS,
            {
                "action": "generate",
                "region_id": REGION,
                "replacement": "void example() { changed(); }",
                "claim": "test",
            },
        ],
        registry_factory=Registry,
    )
    assert state["status"] == "audit_required"
    assert state["model_calls"] == 2
    assert state["checks"] == 0
