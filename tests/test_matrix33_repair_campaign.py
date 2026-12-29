import json

import pytest

from Backend.candidate_patch import digest
from eval.tsvc151 import matrix33_repair_campaign as campaign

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
        manifest = campaign.prepare(output, snapshot, calls_per_case=min(calls, 100))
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
            {"action": "check_generated", "proposal_id": "known"},
        ],
    )
    assert state["status"] == "gain_pending_manual_review"
    assert state["model_calls"] == 2
    assert state["early_checks"] == state["checks"] == 1
    assert Tools.full_calls == ["saved-exact-id"]
    assert state["native_operations"] == 5


def test_repeated_original_spends_calls_without_native_checks(prepared):
    folder, _ = prepared()
    original = (folder / "source.cpp").read_text()
    duplicate = {
        "action": "generate",
        "region_id": REGION,
        "replacement": original,
        "claim": "unchanged",
        "headers": [],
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
                "headers": [],
            },
        ],
    )
    assert state["status"] == "audit_required"
    assert state["model_calls"] == 2
    assert state["native_operations"] == 4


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
                "headers": [],
            },
        ],
        registry_factory=Registry,
    )
    assert state["status"] == "audit_required"
    assert state["model_calls"] == 2
    assert state["checks"] == 0


def test_headers_are_exposed_and_forwarded(prepared):
    folder, _ = prepared(2)
    state = execute(
        folder,
        [
            HYPOTHESIS,
            {
                "action": "generate",
                "region_id": REGION,
                "replacement": "void example() { changed(); }",
                "claim": "test",
                "headers": ["immintrin.h"],
            },
        ],
    )
    assert state["status"] == "gain_pending_manual_review"
    assert Tools.early_calls[0]["headers"] == ["immintrin.h"]


def test_first_finish_is_reconsidered_and_repeat_is_charged(prepared):
    folder, _ = prepared(3)
    finish = {"action": "finish", "reason": "No next idea", "category": "no_next_action"}
    state = execute(folder, [HYPOTHESIS, finish, finish])
    assert state["status"] == "model_no_next_action"
    assert state["finish_reconsiderations"] == 1
    assert state["model_calls"] == 3
    assert state["current_feedback"]["stage"] == "finish_reconsideration"


def test_proposals_are_available_before_first_model_call(prepared):
    folder, _ = prepared(2)
    state = execute(
        folder, [HYPOTHESIS, {"action": "check_generated", "proposal_id": "known"}]
    )
    packet = campaign.read(folder / "turn-000/messages.json")["messages"][-1]["content"]
    packet = json.loads(packet)
    assert packet["generated_proposals"][0]["proposal_id"] == "known"
    assert "request" not in packet["generated_proposals"][0]
    assert state["listed"]
    assert state["status"] == "gain_pending_manual_review"


def test_policy_rejection_can_be_repaired_by_adding_header(prepared, monkeypatch):
    folder, _ = prepared(3)

    def early(self, patch):
        self.early_calls.append(patch)
        if not patch["headers"]:
            return {
                "status": "policy_rejected",
                "compiled": False,
                "executed": False,
                "error": "unknown call",
                "patch_id": "failed-id",
            }
        return {
            "status": "no_counterexample",
            "executed": True,
            "patch_id": "saved-exact-id",
        }

    monkeypatch.setattr(Tools, "hypothesis", early)
    code = "void example() { changed(); }"
    action = {
        "action": "generate",
        "region_id": REGION,
        "replacement": code,
        "claim": "test",
        "headers": [],
    }
    state = execute(folder, [HYPOTHESIS, action, {**action, "headers": ["immintrin.h"]}])
    packet = json.loads(
        campaign.read(folder / "turn-002/messages.json")["messages"][-1]["content"]
    )
    assert packet["current_request"]["replacement"] == code
    assert packet["feedback"]["error"] == "unknown call"
    assert packet["feedback"]["repair_guidance"]["current_headers"] == []
    assert "immintrin.h" in packet["feedback"]["repair_guidance"]["allowed_headers"]
    assert packet["repair_task"]
    assert state["model_calls"] == 3
    assert state["early_checks"] == 2
    assert state["checks"] == 1
    assert state["status"] == "gain_pending_manual_review"
    assert Tools.early_calls[0]["replacement"] == Tools.early_calls[1]["replacement"]
    assert Tools.full_calls == ["saved-exact-id"]


def test_counterexample_reaches_next_repair_and_unresolved_finish_is_reconsidered(
    prepared, monkeypatch
):
    folder, _ = prepared(4)
    found = {"n": 40, "arrays": {"a": {"0": "-0"}}}

    def early(self, patch):
        self.early_calls.append(patch)
        return {
            "status": "counterexample",
            "executed": True,
            "input_recipe": found,
            "error": "signed zero differs",
            "patch_id": "wrong-id",
        }

    monkeypatch.setattr(Tools, "hypothesis", early)
    finish = {"action": "finish", "category": "exhausted", "reason": "No idea"}
    state = execute(
        folder,
        [
            HYPOTHESIS,
            {
                "action": "generate",
                "region_id": REGION,
                "replacement": "void example() { changed(); }",
                "claim": "test",
                "headers": [],
            },
            finish,
            finish,
        ],
    )
    packet = json.loads(
        campaign.read(folder / "turn-002/messages.json")["messages"][-1]["content"]
    )
    assert packet["feedback"]["input_recipe"] == found
    assert packet["feedback"]["error"] == "signed zero differs"
    assert state["executed_probes"] == 1
    assert state["finish_reconsiderations"] == 1
    assert state["model_calls"] == 4
    assert state["status"] == "model_no_next_action"
    assert state["impossibility_proven"] is False


def test_unapproved_header_is_rejected_before_native_work(prepared):
    folder, _ = prepared(2)
    state = execute(
        folder,
        [
            HYPOTHESIS,
            {
                "action": "generate",
                "region_id": REGION,
                "replacement": "void example() { changed(); }",
                "claim": "test",
                "headers": ["unistd.h"],
            },
        ],
    )
    assert state["status"] == "model_budget_exhausted"
    assert state["model_calls"] == 2
    assert state["early_checks"] == 0
    assert "Unsupported candidate headers" in state["current_feedback"]["error"]


def test_generate_schema_uses_existing_header_allowlist():
    from Backend.candidate_patch import HEADERS

    schema = campaign.action_schema(
        {"hypothesis": "unverified", "listed": True},
        {"regions": [{"region_id": REGION}]},
        {},
        {"tools": 1, "checks": 1},
    )
    generate = next(
        o
        for o in schema["schema"]["anyOf"]
        if o["properties"]["action"]["const"] == "generate"
    )
    assert set(generate["properties"]["headers"]["items"]["enum"]) == HEADERS
    assert "headers" in generate["required"]
