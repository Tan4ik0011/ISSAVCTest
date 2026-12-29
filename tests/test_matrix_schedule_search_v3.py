from Backend.tsvc_context import ROOT, catalog
from eval.tsvc151 import matrix_schedule_search_v2 as legacy
from eval.tsvc151.matrix_schedule_search_v3 import propose
from eval.tsvc151.repair_patch_native import describe_source


def load(case_id):
    case = next(case for case in catalog()["cases"] if case["id"] == case_id)
    return (ROOT / case["source"]).read_text(encoding="utf-8")


def test_retains_legacy_proposals_and_adds_flat_buffer_families():
    for case_id in ("s1232", "s2275"):
        source = load(case_id)
        description = describe_source(source)
        old = legacy.propose(source, description)
        new = propose(source, description)
        assert old["supported"]
        assert {p["proposal_id"] for p in old["proposals"]} <= {
            p["proposal_id"] for p in new["proposals"]
        }
    for case_id in ("s125", "s421", "s422", "s423", "s424"):
        source = load(case_id)
        description = describe_source(source)
        assert not legacy.propose(source, description)["supported"]
        result = propose(source, description)
        assert result["supported"], result
        assert result["verification_required"] is True
        assert len({p["proposal_id"] for p in result["proposals"]}) == len(
            result["proposals"]
        )


def test_rejects_stale_source_before_dispatch():
    source = load("s421")
    assert not propose(source + "\n", describe_source(source))["supported"]
