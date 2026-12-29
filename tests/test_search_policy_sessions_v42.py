import pytest
from pydantic import ValidationError

from Backend.session_api import SessionInput
from Backend.session_store import SessionConflict, SessionStore

POLICY = "contract_family_routes_v1"
SOURCE = "void f(float* a, float* b, int n) { for(int i=0;i<n;++i) a[i]+=b[i]; }"


def test_api_accepts_explicit_family_policy():
    payload = SessionInput(
        code=SOURCE, generation_strategy="adaptive_hybrid", search_policy=POLICY
    )
    assert payload.search_policy == POLICY
    with pytest.raises(ValidationError):
        SessionInput(code=SOURCE, search_policy="unreviewed")


def test_policy_is_persisted_and_part_of_creation_identity(tmp_path):
    store = SessionStore(tmp_path / "sessions.sqlite3")
    doc = store.create(
        SOURCE,
        request_key="creation-v42",
        generation_strategy="adaptive_hybrid",
        search_policy=POLICY,
    )
    assert doc["search_policy"] == POLICY
    assert (
        store.create(
            SOURCE,
            request_key="creation-v42",
            generation_strategy="adaptive_hybrid",
            search_policy=POLICY,
        )["id"]
        == doc["id"]
    )
    with pytest.raises(SessionConflict):
        store.create(
            SOURCE, request_key="creation-v42", generation_strategy="adaptive_hybrid"
        )


def test_legacy_documents_and_fixed_controls_do_not_switch_policy(tmp_path):
    store = SessionStore(tmp_path / "sessions.sqlite3")
    legacy = store.create(SOURCE, generation_strategy="adaptive_hybrid")
    assert "search_policy" not in legacy
    with pytest.raises(SessionConflict):
        store.create(SOURCE, generation_strategy="hybrid", search_policy=POLICY)
    with pytest.raises(SessionConflict):
        store.create(
            SOURCE, generation_strategy="adaptive_hybrid", search_policy="unreviewed"
        )
    with store.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1


def test_scheduler_ablation_is_validated_persisted_and_idempotent(tmp_path):
    store = SessionStore(tmp_path / "sessions.sqlite3")
    args = {"request_key": "scheduler-v42", "generation_strategy": "adaptive_hybrid",
            "search_policy": POLICY, "family_scheduler": "balanced"}
    doc = store.create(SOURCE, **args)
    assert doc["family_scheduler"] == "balanced"
    assert store.create(SOURCE, **args)["id"] == doc["id"]
    with pytest.raises(SessionConflict):
        store.create(SOURCE, **{**args, "family_scheduler": "public_ucb"})
    with pytest.raises(SessionConflict):
        store.create(SOURCE, family_scheduler="balanced")
    with pytest.raises(ValidationError):
        SessionInput(code=SOURCE, family_scheduler="unsafe")
