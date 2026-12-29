import importlib

import pytest

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest
from eval.tsvc151 import matrix_model_pilot as pilot
from eval.tsvc151.source_patch_tools import identity, read

native_digest = importlib.import_module(
    "work.proof-before-code-20261110.verify_candidate"
).json_digest


@pytest.fixture
def cached(tmp_path, monkeypatch):
    folder = tmp_path / "case"
    full = folder / "full"
    (full / "native").mkdir(parents=True)
    source, candidate = "source", "candidate"
    (folder / "source.cpp").write_text(source)
    (full / "source.cpp").write_text(source)
    (full / "candidate.cpp").write_text(candidate)
    binding = {
        "source_sha256": digest(source),
        "candidate_sha256": digest(candidate),
        "implementation_sha256": pilot.implementation_hash(),
    }
    summary = {
        **binding,
        "mode": "strict",
        "public_passed": True,
        "closed_passed": True,
        "speed": {"status": "confirmed"},
    }
    native = {
        "binding": binding,
        "mode": "strict",
        "public_passed": True,
        "closed_passed": True,
        "speed": {"status": "confirmed"},
    }
    write_json(full / "native/summary.json", summary)
    write_json(
        full / "native/summary.receipt.json",
        {"binding": binding, "result_sha256": native_digest(summary)},
    )
    write_json(full / "native-result.json", native)
    write_json(
        full / "native-result.receipt.json",
        {"binding": binding, "result_sha256": native_digest(native)},
    )
    request = {"request": "saved exact request"}
    proposal_id = identity(request)
    patch_id = "e" * 64
    write_json(
        folder / "result.json",
        {
            "proposal_id": proposal_id,
            "early": {"compiled": True, "patch_id": patch_id},
            "full": {**native, "patch_id": patch_id, "exact_probe_candidate_reused": True},
        },
    )
    write_json(
        folder / "review.json",
        {
            "source_sha256": binding["source_sha256"],
            "candidate_sha256": binding["candidate_sha256"],
            "source_semantics": "accepted_under_existing_strict_TSVC_contract",
            "useful_simd": {"GCC": True},
            "assembly_sha256": {},
        },
    )
    context = {
        "case": "s256",
        "source_sha256": binding["source_sha256"],
        "proposals": [
            {"proposal_id": proposal_id, "candidate_sha256": binding["candidate_sha256"]}
        ],
    }

    class Tools:
        def __init__(self, *args, **kwargs):
            pass

        def get_patch(self, value):
            assert value == patch_id
            return {"request": request, "candidate_sha256": binding["candidate_sha256"]}

    monkeypatch.setattr(pilot, "RepairPatchTools", Tools)
    return folder, context, proposal_id


def test_reuses_native_summary_top_level_layout_after_exact_receipt_check(cached):
    row = pilot.evidence(*cached)
    assert row["receipt_validated"] and row["requested_in_this_run"]
    assert row["candidate_sha256"] == cached[1]["proposals"][0]["candidate_sha256"]
    assert row["public_passed"] and row["closed_passed"]


@pytest.mark.parametrize(
    "name",
    [
        "full/native/summary.json",
        "full/native-result.json",
        "full/candidate.cpp",
        "full/source.cpp",
    ],
)
def test_changed_cached_native_artifacts_are_rejected(cached, name):
    folder, context, proposal_id = cached
    if name.endswith(".json"):
        value = read(folder / name)
        value["public_passed"] = False
        write_json(folder / name, value)
    else:
        with (folder / name).open("a") as stream:
            stream.write(" ")
    with pytest.raises(ValueError):
        pilot.evidence(folder, context, proposal_id)


def test_rejects_other_proposal_review_or_changed_promotion(cached):
    folder, context, proposal_id = cached
    review = read(folder / "review.json")
    review["candidate_sha256"] = "f" * 64
    write_json(folder / "review.json", review)
    with pytest.raises(ValueError, match="Manual review"):
        pilot.evidence(folder, context, proposal_id)


def test_rejects_rehashed_summary_for_other_source(cached):
    folder, context, proposal_id = cached
    full = folder / "full"
    summary = read(full / "native/summary.json")
    summary["source_sha256"] = "f" * 64
    write_json(full / "native/summary.json", summary)
    receipt = read(full / "native/summary.receipt.json")
    receipt["binding"]["source_sha256"] = "f" * 64
    receipt["result_sha256"] = native_digest(summary)
    write_json(full / "native/summary.receipt.json", receipt)
    with pytest.raises(ValueError, match="binding changed"):
        pilot.evidence(folder, context, proposal_id)


def test_canonical_native_receipt_accepts_formatting_but_not_content_changes(cached):
    folder, context, proposal_id = cached
    for name in ("full/native-result.json", "full/native/summary.json"):
        with (folder / name).open("a") as stream:
            stream.write("\n ")
    assert pilot.evidence(folder, context, proposal_id)["receipt_validated"]
