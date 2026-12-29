"""TSVC2 preparation keeps source identity, one task and evidence boundaries."""

import json
from pathlib import Path

import pytest

from Backend.generation_client import GenerationClient
from Backend.tsvc_context import catalog
from eval.tsvc151.plan import build_inventory, main, prompt_preview

ROOT = Path(__file__).resolve().parents[1]


def test_inventory_keeps_every_function_and_labels_historical_screening():
    report = build_inventory()
    assert len(report["cases"]) == 151
    assert {row["case_id"] for row in report["cases"]} == {
        case["id"] for case in catalog()["cases"]
    }
    assert report["summary"]["harness_supported"] == 151
    for row in report["cases"]:
        assert row["harness_status"] == "supported"
        assert row["compiler_screening"]["scope"] == "historical upstream C99"
        assert row["checks"]["correctness"] == "not_run"
        assert row["checks"]["speedup"] == "not_measured"


def test_unknown_case_is_an_error_instead_of_an_empty_success():
    with pytest.raises(ValueError, match="unknown"):
        build_inventory(["not-a-tsvc-case"])


def test_prompt_has_one_goal_and_the_complete_exact_source():
    row = build_inventory(["s1113"])["cases"][0]
    preview = prompt_preview(row)
    payload = GenerationClient.prompt_data(preview["prompt"])
    assert payload["GENERATION_PLAN"]["family"] == row["next_goal"]["id"]
    assert "family_catalog" not in payload["GENERATION_PLAN"]
    assert payload["GENERATION_PLAN"]["route"] == "source_refactor"
    assert "No reassociation, FMA or fast-math" in payload["CONTRACT"]["order_policy"]
    original = (ROOT / row["source"]).read_text(encoding="utf-8")
    assert payload["IMMUTABLE_ENVIRONMENT"] + payload["SOURCE"] == original
    assert preview["messages"] == GenerationClient.messages(preview["prompt"])
    assert row["next_goal"]["instruction"] in preview["messages"][1]["content"]
    assert "PRIVATE" not in json.dumps(preview)


def test_cli_writes_reviewable_table_and_prompt_previews(tmp_path):
    output = tmp_path / "preparation"
    assert main(["--cases", "va", "s1113", "--output", str(output), "--prompts"]) == 0
    report = json.loads((output / "plan.json").read_text(encoding="utf-8"))
    assert len(report["cases"]) == 2
    assert (output / "plan.csv").read_text(encoding="utf-8").count("\n") == 3
    assert "s1113" in (output / "README.md").read_text(encoding="utf-8")
    previews = list((output / "prompts").glob("*.json"))
    assert len(previews) == 2
    assert len(report["prompt_previews"]) == 2
    assert all(json.loads(path.read_text())["model_requests"] == 0 for path in previews)


def test_preview_rejects_changed_plan_source_identity():
    row = build_inventory(["va"])["cases"][0]
    row["source_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="identity"):
        prompt_preview(row)


def test_helper_review_does_not_create_a_generation_request(tmp_path):
    row = build_inventory(["s151"])["cases"][0]
    with pytest.raises(ValueError, match="Review"):
        prompt_preview(row)
    assert main(["--cases", "s151", "--output", str(tmp_path), "--prompts"]) == 0
    report = json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))
    assert report["cases"][0]["case_id"] == "s151"
    assert not (tmp_path / "prompts").exists()


def test_reused_output_manifest_excludes_stale_and_review_only_prompts(tmp_path):
    main(["--cases", "va", "s1113", "--output", str(tmp_path), "--prompts"])
    main(["--cases", "s1113", "s151", "--output", str(tmp_path), "--prompts"])
    report = json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))
    assert [row["case_id"] for row in report["prompt_previews"]] == ["s1113"]
    assert (tmp_path / report["prompt_previews"][0]["path"]).is_file()
    # Old artifacts are retained, but never included in the current request manifest.
    assert (tmp_path / "prompts" / "va.json").is_file()
    main(["--cases", "s151", "--output", str(tmp_path), "--prompts"])
    report = json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))
    assert report["prompt_previews"] == []
