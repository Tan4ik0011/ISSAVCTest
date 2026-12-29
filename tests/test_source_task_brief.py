from Backend.tsvc_context import ROOT, catalog
from eval.tsvc151.source_task_brief import relevant_contract, relevant_declarations


def source_for(case_id):
    case = next(c for c in catalog()["cases"] if c["id"] == case_id)
    return (ROOT / case["source"]).read_text(encoding="utf-8")


def test_one_dimensional_globals_keep_real_types_without_unrelated_matrix():
    source = source_for("s124")
    facts = relevant_declarations(source, "a[0]=b[0]+c[0];")
    assert facts["types"]["b"] == "float *"
    assert any("real_t *a, *b, *c" in line for line in facts["declarations"])
    assert "using real_t = float;" in facts["declarations"]
    assert "bb" not in facts["types"]
    assert not facts["uses_matrix"]
    contract = {
        "size_domain": "n multiple of40; LEN_2D=256",
        "context_policy": (
            "Six 1D arrays; five matrix/flat arrays have 256*256 elements."
        ),
        "alias_policy": "pinned distinct base arrays",
        "floating_point_policy": "exact",
    }
    brief = relevant_contract(contract, facts)
    assert "256" not in str(brief)
    assert brief["floating_point_policy"] == "exact"
    assert brief["alias_policy"] == contract["alias_policy"]
    assert "context_policy" in contract


def test_used_matrix_keeps_extent_declaration_and_contract():
    source = source_for("s114")
    facts = relevant_declarations(source, "return bb[0][n];")
    assert facts["uses_matrix"]
    assert "constexpr int LEN_2D = 256;" in facts["declarations"]
    contract = {
        "size_domain": "n multiple of40; LEN_2D=256",
        "context_policy": "matrices256",
    }
    assert relevant_contract(contract, facts) == contract


def test_one_dimensional_brief_preserves_all_other_environment_constraints():
    policy = (
        "Immutable environment and helpers. Six 1D arrays are distinct allocations "
        "of exactly n elements; five matrix/flat arrays have 256*256 elements. "
        "indx and arg_info index arrays are distinct. xx/yy can alias arrays as "
        "set by SOURCE; preserve these aliases."
    )
    contract = {"context_policy": policy}
    result = relevant_contract(contract, {"uses_matrix": False})
    assert result["context_policy"] == policy.replace(
        "; five matrix/flat arrays have 256*256 elements.", "."
    )
    assert "exactly n elements" in result["context_policy"]
    assert "xx/yy can alias" in result["context_policy"]
    assert contract["context_policy"] == policy
