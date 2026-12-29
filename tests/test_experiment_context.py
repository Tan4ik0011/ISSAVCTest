from pathlib import Path

from Backend.experiment_context import build_brief

ROOT = Path(__file__).resolve().parents[1]


def pinned(name="s271"):
    return (ROOT / f"eval/tsvc151/sources/{name}.cpp").read_text(encoding="utf-8")


def test_compact_source_retains_target_and_required_globals_without_unused_helpers():
    brief = build_brief(pinned())
    assert "float s271(" in brief["source"]
    assert "using real_t = float;" in brief["source"]
    assert "tsvc_observed_scalar" in brief["source"]
    assert "void s151s(" not in brief["source"]
    assert "int s471s(" not in brief["source"]
    assert brief["selection"]["original_bytes"] > brief["selection"]["selected_bytes"]
    assert brief["facts"]["iteration_independence"]["status"] == "unknown"
    assert brief["facts"]["memory_accesses"]["value"]
    assert brief["base"]["contract"]["alias_policy"].startswith("Only the named")


def test_compiler_reports_are_filtered_by_target_before_bounding():
    source = pinned()
    target_line = source.splitlines().index("float s271(int n, void* arg_info) {") + 1
    reports = {
        "source_sha256": __import__("hashlib").sha256(source.encode()).hexdigest(),
        "reports": [
            {
                "compiler": "GCC",
                "compile_ok": True,
                "remarks": [
                    *[{"line": 1, "message": "helper"} for _ in range(20)],
                    {"line": target_line + 1, "message": "target"},
                ],
            }
        ],
    }
    fact = build_brief(source, compiler_reports=reports)["facts"]["compiler_diagnostics"]
    assert fact["status"] == "observed"
    assert fact["value"][0]["remarks"] == [{"line": target_line + 1, "message": "target"}]


def test_unbound_measurements_and_compiler_reports_are_not_promoted_to_evidence():
    brief = build_brief(
        pinned(),
        baseline={"timings": {"GCC": 1.0}},
        compiler_reports={"reports": [{"remarks": [{"line": 45}]}]},
    )
    assert brief["facts"]["measurements"]["status"] == "unknown"
    assert brief["facts"]["compiler_diagnostics"]["status"] == "unknown"


def test_missing_evidence_stays_unknown_and_facts_have_provenance():
    brief = build_brief(
        "void kernel(float* a, int n) { for(int i=1;i<n;++i) a[i]=a[i-1]; }"
    )
    assert brief["facts"]["iteration_independence"]["status"] == "unknown"
    assert "overlapping" in brief["base"]["contract"]["alias_policy"]
    assert all(fact["basis"] for fact in brief["facts"].values())
    assert brief["facts"]["measurements"]["status"] == "unknown"


def test_baseline_not_measured_is_not_a_timing_observation():
    source = pinned()
    baseline = {
        "source_sha256": __import__("hashlib").sha256(source.encode()).hexdigest(),
        "speedup": {"status": "not_measured"},
        "correctness": {"status": "passed"},
    }
    facts = build_brief(source, baseline=baseline)["facts"]
    assert facts["measurements"]["status"] == "unknown"
    assert facts["baseline_validation"]["value"] == {"status": "passed"}


def test_selected_declarations_parse_for_all_thirty_prespecified_cases():
    import clang.cindex as clang

    names = (
        "s271 s2711 s2712 vif s273 s274 s278 s279 s253 s443 "
        "s1113 s116 s211 s212 s1213 s241 s242 s2251 s114 s115 s2233 s235 "
        "s314 s315 s3111 s352 s353 s4113 s251 s3251"
    ).split()
    for name in names:
        brief = build_brief(pinned(name))
        unit = clang.Index.create().parse(
            "brief.cpp",
            args=["-std=c++17"],
            unsaved_files=[("brief.cpp", brief["source"])],
        )
        errors = [str(d) for d in unit.diagnostics if d.severity >= 3]
        assert not errors, (name, errors, brief["source"])
