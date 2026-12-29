import json
import re

import pytest

from eval.tsvc151 import value_trace_native as native
from eval.tsvc151 import value_trace_tools as tools
from eval.tsvc151.value_trace_tools import validate_recipe


def test_host_adapter_does_not_need_host_intrinsic_ast(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "ROOT", tmp_path)
    monkeypatch.setattr(
        tools, "source_case", lambda _source: {"id": "s124", "minimum_n": 40}
    )

    def host_rejects(_source, _candidate):
        raise RuntimeError("Host libclang cannot resolve the compiler's intrinsic headers")

    monkeypatch.setattr(tools, "validate_candidate", host_rejects, raising=False)
    adapter = tools.ValueTraceTools(
        tmp_path / "trace", "original", "AVX2 candidate", "s124"
    )
    assert adapter.binding["candidate_sha256"] == tools.digest("AVX2 candidate")


def test_native_policy_validation_precedes_engine_or_instrumentation(tmp_path, monkeypatch):
    def reject(source, candidate):
        assert (source, candidate) == ("original", "untrusted candidate")
        raise ValueError("Native policy rejected candidate")

    monkeypatch.setattr(native, "validate_candidate", reject)
    monkeypatch.setattr(
        native, "_engine", lambda: pytest.fail("Engine called before policy")
    )
    with pytest.raises(ValueError, match="Native policy rejected"):
        native.run_trace("original", "untrusted candidate", {}, {}, tmp_path)


def test_condition_is_evaluated_once_and_only_initialized_locals_are_read():
    source = (
        "float f(int n,float*a){float not_ready;"
        "for(int i=0;i<n;++i){if(a[i++]>0){float value=a[i];a[i]=value;}}"
        "return 0;}"
    )
    code, sites = native.instrument_source(source, "SOURCE")
    executable = re.sub(r'"(?:\\.|[^"\\])*"', '""', code)
    assert executable.count("a[i++]>0") == 1
    assert any(s["kind"] == "condition" for s in sites)
    assert any(s.get("name") == "value" for s in sites)
    assert not any(s.get("name") == "not_ready" for s in sites)
    assert "not_ready);" not in code


def test_typedef_reference_is_not_a_loop_index_initializer():
    source = (
        "float f(int n,float*a){typedef int T;"
        "for(T unused,i=0;i<n;++i){if(a[i]>0)a[i]=0;}return 0;}"
    )
    code, _ = native.instrument_source(source, "SOURCE")
    assert ",unused,(" not in code
    assert ",i,(a[i]>0)" in code


def test_vector_declarations_are_logged_after_their_statement_inside_scope():
    source = (
        "float f(int n,float*a){typedef float V __attribute__((vector_size(32)));"
        "for(int i=0;i<n;++i){V x={1,2,3,4,5,6,7,8};a[i]=x[0];}return 0;}"
    )
    code, sites = native.instrument_source(source, "CANDIDATE")
    site = next(s for s in sites if s.get("name") == "x")
    assert site["lanes"] == 8
    assert code.index("V x={1,2,3,4,5,6,7,8};") < code.index("::isac_value_trace::values")
    assert code.index("::isac_value_trace::values") < code.index("a[i]=x[0]")


def test_native_mask_bits_are_not_python_floats_or_json_nan():
    event = {
        "kind": "variable",
        "side": "CANDIDATE",
        "line": 4,
        "name": "mask",
        "expression": "some_compare(a,b)",
        "index": 0,
        "values": ["-nan", "0"],
        "uint32_hex": ["ffffffff", "00000000"],
    }
    parsed = native.parse_events("__ISAC_VALUE_TRACE__ " + json.dumps(event) + "\n")
    assert parsed == [event]
    assert isinstance(parsed[0]["values"][0], str)
    assert parsed[0]["uint32_hex"][0] == "ffffffff"
    with pytest.raises(ValueError):
        native.parse_events("__ISAC_VALUE_TRACE__ " + json.dumps({**event, "values": []}))


def test_fidelity_failure_never_becomes_trusted_feedback():
    reports = [
        {
            "compiler": name,
            "pair": pair,
            "valid": pair != "source_fidelity",
            "compiled": True,
            "events": [],
        }
        for name in ("GCC", "Clang")
        for pair in ("baseline", "source_fidelity", "candidate_fidelity")
    ]
    result = native.summarize(reports, {"n": 40})
    assert result["status"] == "fidelity_failed"
    assert result["fidelity_passed"] is False
    assert result["feedback"] is None


def test_recipe_keeps_existing_tsvc_size_and_float_bit_contract():
    row = validate_recipe({"n": 40, "arrays": {"b": "80000000"}}, 40)
    assert row["arrays"]["b"] == "80000000"
    with pytest.raises(ValueError):
        validate_recipe({"n": 41}, 40)
    with pytest.raises(ValueError):
        validate_recipe({"n": 40, "arrays": {"b": "notbits"}}, 40)


def test_missing_runtime_values_fail_even_when_all_fidelity_checks_pass():
    reports = [
        {
            "compiler": name,
            "pair": pair,
            "valid": True,
            "compiled": True,
            "events": [{"kind": "final", "side": "reference", "name": "a"}]
            if pair == "baseline"
            else [],
            "replay": {"version": "input_snapshot_v1"},
            "trace_sites": [{"kind": "condition", "line": 3, "expression": "x>0"}]
            if pair == "source_fidelity"
            else [
                {
                    "kind": "variable",
                    "line": 4,
                    "name": "vector",
                    "expression": "V vector=x",
                    "lanes": 8,
                }
            ],
        }
        for name in ("GCC", "Clang")
        for pair in ("baseline", "source_fidelity", "candidate_fidelity")
    ]
    result = native.summarize(reports, {"n": 40})
    assert result["fidelity_passed"] is True
    assert result["status"] == "trace_failed"
    assert result["trace_complete"] is False
    assert result["feedback"] is None


def test_feedback_keeps_compiler_and_distinct_bit_representations():
    condition = {"kind": "condition", "line": 3, "expression": "x>0"}
    variable = {
        "kind": "variable",
        "line": 4,
        "name": "v",
        "expression": "V v=x",
        "lanes": 8,
    }
    replay = {
        "version": "input_snapshot_v1",
        "byte_order": "little",
        "buffers": {"b": {"values": ["-0"], "object_bytes_hex": ["00000080"]}},
    }
    reports = []
    for compiler in ("GCC", "Clang"):
        reports.extend(
            [
                {
                    "compiler": compiler,
                    "pair": "baseline",
                    "valid": False,
                    "compiled": True,
                    "replay": replay,
                    "events": [{"kind": "final", "name": "a"}],
                },
                {
                    "compiler": compiler,
                    "pair": "source_fidelity",
                    "valid": True,
                    "trace_sites": [condition],
                    "events": [condition | {"side": "SOURCE", "value": True}],
                },
                {
                    "compiler": compiler,
                    "pair": "candidate_fidelity",
                    "valid": True,
                    "trace_sites": [variable],
                    "events": [
                        variable
                        | {
                            "side": "CANDIDATE",
                            "index": 0,
                            "values": ["-0"] * 8,
                            "uint32_hex": ["80000000"] * 8,
                        }
                    ],
                },
            ]
        )
    result = native.summarize(reports, {"n": 40})
    assert result["status"] == "traced"
    feedback = result["feedback"]
    assert feedback["compiler"] == "GCC" and feedback["byte_order"] == "little"
    assert feedback["initial_buffers"]["b"]["object_bytes_hex"] == ["00000080"]
    assert feedback["candidate_values"][0]["lane0"]["uint32_hex"] == "80000000"


@pytest.mark.parametrize(
    "mutation", ["missing", "wrong_line", "wrong_lanes", "other_block"]
)
def test_candidate_coverage_requires_all_selected_vectors_from_same_block(mutation):
    sites = [
        {
            "kind": "variable",
            "line": i + 4,
            "name": f"v{i}",
            "expression": f"V v{i}=x",
            "lanes": 8,
        }
        for i in range(8)
    ]
    events = [
        {
            **site,
            "side": "CANDIDATE",
            "index": 0,
            "values": ["0"] * 8,
            "uint32_hex": ["00000000"] * 8,
        }
        for site in sites
    ]
    assert native.trace_coverage({"trace_sites": sites, "events": events}, "CANDIDATE")[
        "complete"
    ]
    if mutation == "missing":
        events.pop()
    elif mutation == "wrong_line":
        events[-1]["line"] = 99
    elif mutation == "wrong_lanes":
        events[-1]["values"] = ["0"] * 4
        events[-1]["uint32_hex"] = ["00000000"] * 4
    else:
        events[-1]["index"] = 8
    coverage = native.trace_coverage({"trace_sites": sites, "events": events}, "CANDIDATE")
    assert not coverage["complete"] and coverage["missing"]
