import pytest

from eval.tsvc151 import experiment_agent as agent
from eval.tsvc151 import experiment_campaign as campaign


def test_all_arms_equal_budget_and_balanced_order(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "ROOT", tmp_path)
    monkeypatch.setattr(agent, "hashes", lambda: {})
    monkeypatch.setattr(agent, "implementation_hash", lambda: "impl")
    source = tmp_path / "input.cpp"
    source.write_text("source")
    catalog = {
        "cases": [
            {"id": name, "source": "input.cpp", "source_sha256": agent.digest("source")}
            for name in agent.COHORT
        ]
    }
    monkeypatch.setattr(agent, "catalog", lambda: catalog)
    budgets = {
        "cases": [
            {"id": name, "budget_history_status": "available", "remaining_requests": 40}
            for name in agent.COHORT
        ]
    }
    protocol = campaign.prepare(tmp_path / "study", budgets)
    assert len(protocol["tasks"]) == 90
    assert [t["mode"] for t in protocol["tasks"][:9]] == list("ABCB CACAB".replace(" ", ""))
    frozen = [
        agent.read(tmp_path / "study" / t["case"] / t["mode"] / "protocol.json")
        for t in protocol["tasks"]
    ]
    assert {p["calls"] for p in frozen} == {6}
    assert {p["tokens"] for p in frozen} == {60000}
    assert {p["seconds"] for p in frozen} == {1800}
    assert campaign.aggregate(tmp_path / "study")["modes"]["C"]["model_calls"] == 0


def test_budget_carry_cannot_be_ignored(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "ROOT", tmp_path)
    budgets = {
        "cases": [
            {"id": name, "budget_history_status": "available", "remaining_requests": 18}
            for name in agent.COHORT
        ]
    }
    with pytest.raises(ValueError, match="s271"):
        campaign.prepare(tmp_path / "study", budgets)
