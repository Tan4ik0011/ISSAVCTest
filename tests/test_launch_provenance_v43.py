import copy
import hashlib
import json

import pytest

from Backend.execution_receipt import independent, native_origin, retain, sha
from Backend.policy_transition import canonical_sha
from Backend.session_store import SessionConflict
from tests.test_generation_sessions import SOURCE

pytest_plugins = ["tests.test_generation_sessions"]


def frozen_transition(service, monkeypatch, tmp_path):
    doc = service.create(SOURCE, 100, "transition-create")
    service.store.mutate(
        doc["id"], lambda d: d.update(active_job=None, mode="step"), "idle"
    )
    implementation = "a" * 64
    body = {
        "implementation_sha256": implementation,
        "sessions": {
            doc["id"]: {
                "source_sha256": doc["source_sha256"],
                "expected_attempts": 0,
                "numerical_contract_sha256": None,
            }
        },
    }
    manifest = {**body, "sha256": canonical_sha(body)}
    folder = tmp_path / "launch-v43"
    folder.mkdir()
    (folder / "transition.json").write_text(json.dumps(manifest), encoding="utf8")
    monkeypatch.setenv("TSVC_STUDY_DIR", str(tmp_path))
    monkeypatch.setattr(
        "Backend.policy_transition.implementation_hash", lambda: implementation
    )
    monkeypatch.setattr(
        "Backend.session_service.request_budget", lambda _d, _s: {"role": "primary"}
    )
    payload = {
        "search_policy": "contract_family_routes_v1",
        "family_scheduler": "public_cost_ucb",
        "implementation_sha256": implementation,
        "transition_sha256": manifest["sha256"],
        "source_sha256": doc["source_sha256"],
        "expected_attempts": 0,
    }
    return doc, payload


def test_transition_is_idempotent_preserves_history_and_does_not_generate(
    service, monkeypatch, tmp_path
):
    doc, payload = frozen_transition(service, monkeypatch, tmp_path)
    before = copy.deepcopy(service.store.get(doc["id"]))
    result = service.set_search_policy_transition(
        doc["id"], payload, "launch-policy-transition"
    )
    assert result["search_policy"] == payload["search_policy"]
    assert result["policy_transition"]["first_new_attempt"] == 1
    assert result["attempts"] == before["attempts"]
    assert result["max_attempts"] == before["max_attempts"]
    assert result["pause_requested"] == before["pause_requested"]
    assert service.client.calls == 0
    again = service.set_search_policy_transition(
        doc["id"], payload, "launch-policy-transition"
    )
    assert len(again["search_policy_history"]) == 1


@pytest.mark.parametrize(
    "change", ["source", "implementation", "attempts", "control", "active", "manifest"]
)
def test_transition_fails_closed_on_changed_bindings(
    service, monkeypatch, tmp_path, change
):
    doc, payload = frozen_transition(service, monkeypatch, tmp_path)
    if change == "source":
        payload["source_sha256"] = "b" * 64
    elif change == "implementation":
        payload["implementation_sha256"] = "b" * 64
    elif change == "attempts":
        payload["expected_attempts"] = 1
    elif change == "control":
        monkeypatch.setattr(
            "Backend.session_service.request_budget", lambda _d, _s: {"role": "control"}
        )
    elif change == "active":
        service.store.mutate(doc["id"], lambda d: d.update(active_job="running"), "fixture")
    else:
        payload["transition_sha256"] = "c" * 64
    with pytest.raises(SessionConflict):
        service.set_search_policy_transition(doc["id"], payload, "invalid-transition")
    assert "policy_transition" not in service.store.get(doc["id"])


def test_receipts_survive_cleanup_and_reject_copied_confirmation(tmp_path, monkeypatch):
    implementation = "a" * 64
    monkeypatch.setattr(
        "Backend.evidence_study.implementation_hash", lambda: implementation
    )
    original, candidate = "source", "candidate"
    protocol = {"benchmark_storage": "original_global_arrays"}
    reports = []
    for phase in [1, 0]:
        request = {
            "job_id": f"job-{phase}",
            "original_code": original,
            "optimized_code": candidate,
            "measurement_phase": phase,
        }
        reports.append(
            retain(
                tmp_path,
                request,
                {
                    "measurement_protocol": protocol,
                    "results": [],
                    "native_origin": native_origin(request, request["job_id"]),
                },
            )
        )
    doc = {
        "source_sha256": hashlib.sha256(original.encode()).hexdigest(),
        "policy_transition": {"implementation_sha256": implementation},
    }
    revision = {"sha256": hashlib.sha256(candidate.encode()).hexdigest()}
    assert independent(doc, revision, reports)
    assert not independent(doc, revision, [reports[0], copy.deepcopy(reports[0])])
    changed = copy.deepcopy(reports)
    changed[1]["results"] = [{"speedup": 20.0}]
    assert not independent(doc, revision, changed)
    with pytest.raises(ValueError, match="Native runner"):
        retain(tmp_path, request, {"native_origin": {"implementation_sha256": "old"}})
    reports[1]["execution_receipt"]["source_sha256"] = "wrong"
    assert not independent(doc, revision, reports)
    saved = json.loads((tmp_path / "receipts" / "job-0.json").read_text(encoding="utf8"))
    assert saved["receipt"]["native_result_sha256"] == sha(saved["native_result"])


def test_new_primary_gets_receipt_boundary_before_any_generation(
    service, monkeypatch, tmp_path
):
    from Backend.candidate_patch import digest
    from Backend.numerical_contract import contract

    _, _payload = frozen_transition(service, monkeypatch, tmp_path)
    path = tmp_path / "launch-v43" / "transition.json"
    body = json.loads(path.read_text(encoding="utf8"))
    body.pop("sha256")
    body["new_sessions"] = {
        digest(SOURCE): {"numerical_contract_sha256": contract("tolerance")["sha256"]}
    }
    manifest = {**body, "sha256": canonical_sha(body)}
    path.write_text(json.dumps(manifest), encoding="utf8")
    doc = service.create(
        SOURCE,
        100,
        "new-primary-create",
        verification_profile="tsvc151_v1",
        numerical_mode="tolerance",
        generation_strategy="adaptive_hybrid",
        search_policy="contract_family_routes_v1",
        family_scheduler="public_cost_ucb",
    )
    assert doc["policy_transition"]["first_new_attempt"] == 1
    assert doc["policy_transition"]["creation_boundary"] is True
    assert doc["policy_transition"]["transition_sha256"] == manifest["sha256"]
    assert not doc["attempts"] and service.client.calls == 0


def test_llama_preflight_uses_rendered_template_and_counts_no_extra_bos():
    from Backend.config import Settings
    from Backend.generation_client import GenerationClient, GenerationError

    client = GenerationClient(
        Settings(
            llm_enabled=True,
            llm_provider="llama_cpp",
            llm_api_url="http://local/v1/chat/completions",
        )
    )
    calls = []

    def post(url, payload):
        calls.append((url, payload))
        return (
            {"prompt": "ACTUAL TEMPLATE"}
            if url.endswith("/apply-template")
            else {"tokens": [1] * 123}
        )

    client._json = post
    assert client.check_context("Return only code") == 123
    assert calls[1][1] == {"content": "ACTUAL TEMPLATE", "add_special": False}
    client._json = lambda _u, _p: {}
    with pytest.raises(GenerationError, match="chat template"):
        client.check_context("Return only code")


def test_advisory_compaction_preserves_facts_and_discloses_omissions():
    from Backend.prompt_budget import coverage, metrics

    original = {
        "unknowns": {"value": None, "trusted": False},
        "observations": list(range(12)),
        "remarks": "x" * 500,
    }
    compact = metrics(original)
    assert compact["unknowns"] == original["unknowns"]
    assert compact["observations"][-1] == {"advisory_items_omitted": 8}
    assert "advisory text omitted" in compact["remarks"]
    assert len(original["observations"]) == 12
    actions = [
        {
            "family": "f",
            "route": "direct_simd",
            "requests": 3,
            "duplicates": 2,
            "mean_public_reward": 0.1,
        }
    ]
    packed = coverage({"version": "v", "actions": actions})
    assert dict(zip(packed["fields"], packed["actions"][0], strict=True))["requests"] == 3


def test_historical_speed_endpoint_survives_new_policy_without_new_claims():
    import importlib

    from Backend.optimization_search import refresh_optimization
    from tests.test_optimization_search import evidence

    doc, row = evidence(True)
    refresh_optimization(row, doc)
    transition = importlib.import_module('work.tsvc151-20261011.launch_transition')
    migrated = transition.row_boundary(row, doc, primary=True, implementation='new')
    doc['policy_transition'] = {'implementation_sha256': 'new'}
    previous = copy.deepcopy(migrated['optimized_candidate'])
    refresh_optimization(migrated, doc)
    assert migrated['finished'] and migrated['historical_optimization_confirmed']
    assert migrated['optimized_candidate'] == previous
    assert migrated['qualification']['historical_only'] is True
    assert migrated['terminal_reason'] == 'historical_original_storage_confirmed'


def test_old_acceptance_cannot_skip_new_qualification_after_fresh_verify():
    import importlib

    from Backend.optimization_search import selection_already_checked
    from tests.test_optimization_search import evidence

    doc, row = evidence()
    row['accepted_candidates'] = [copy.deepcopy(row['qualification'])]
    transition = importlib.import_module('work.tsvc151-20261011.launch_transition')
    migrated = transition.row_boundary(row, doc, primary=True, implementation='new')
    doc['policy_transition'] = {'implementation_sha256': 'new'}
    doc['attempts'][0]['status'] = 'needs_confirmation'
    assert not selection_already_checked(migrated, doc)
    migrated['qualification'] = {**row['qualification'], 'implementation_sha256': 'new'}
    assert selection_already_checked(migrated, doc)
