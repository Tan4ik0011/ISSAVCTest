import json
from pathlib import Path

import pytest

from eval.checked_dataset.validate_dataset import validate


MANIFEST = Path(__file__).resolve().parents[1] / "eval" / "checked_dataset" / "manifest.json"


def test_pinned_dataset_sources_and_template_contracts_match():
    assert validate(MANIFEST) == {
        "TSVC2": 16, "PolyBench/C": 15, "ISAC synthetic": 10,
    }


def test_validator_rejects_program_split_leakage(tmp_path):
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    case = next(item for item in data["cases"] if item["case_id"] == "alias_mvt_region")
    other = next(item for item in data["cases"] if item["case_id"] == "stride_mvt_transposed")
    assert case["split"] == other["split"]
    case["split"] = "test" if other["split"] != "test" else "train"
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="crosses dataset splits"):
        validate(path)
