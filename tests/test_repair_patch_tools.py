import pytest

from eval.tsvc151 import repair_patch_native as native


def test_scope_keeps_outer_declarations_and_excludes_other_block_locals():
    source = (
        "void f(int n){int j,k;{int hidden=0;} for(int i=0;i<n;++i){int inner=i;j=inner;} }"
    )
    value = native.describe_source(source)
    loop = next(r for r in value["regions"] if r["kind"] == "FOR_STMT")
    visible = {name for r in loop["visible_declarations"] for name in r["names"]}
    assert {"j", "k", "n"} <= visible
    assert not {"hidden", "inner", "i"} & visible
    assert "int j,k;" in loop["preserved_before"]
    assert loop["range"]["end_byte_exclusive"] > loop["range"]["start_byte"]
    assert loop["code"] == source.encode()[loop["start"] : loop["end"]].decode()


def test_body_interior_keeps_outer_braces_without_model_rewriting_them():
    source = "void f(int n){int j=0;for(int i=0;i<n;++i)j+=i;}"
    desc = native.describe_source(source)
    region = next(r for r in desc["regions"] if r["kind"] == "BODY_INTERIOR")
    assert region["preserved_before"].endswith("{")
    assert region["preserved_after"].startswith("}")
    assert not region["code"].startswith("{")
    assert (
        native.materialize(
            source,
            desc,
            {"region_id": region["region_id"], "replacement": "int v=n;", "headers": []},
        )
        == "void f(int n){int v=n;}"
    )


def test_compilation_metrics_do_not_charge_failed_compile_as_experiment():
    assert native.stage_metrics([{"compiled": False, "runtime_invocations": 0}]) == {
        "compiled": False,
        "compilation_attempted": True,
        "experiments_executed": 0,
        "compiler_invocations": 0,
        "runtime_invocations": 0,
    }
    result = native.stage_metrics(
        [
            {"compiled": True, "compiler_invocations": 4, "runtime_invocations": 1},
            {"compiled": True, "compiler_invocations": 4, "runtime_invocations": 1},
        ]
    )
    assert result["compiled"] is True
    assert result["experiments_executed"] == 1
    assert result["compiler_invocations"] == 8


def test_actual_error_details_match_exact_replay_recipe():
    cases = [
        {
            "input_id": "x",
            "arguments": ["40", "3", "17", "1000", "0"],
            "recipe": {
                "n": 40,
                "offset": 3,
                "seed": 17,
                "profile": 0,
                "index_pattern": 0,
                "arrays": {"a": "80000000"},
            },
        }
    ]
    packet = native.runtime_witness(
        {
            "arguments": cases[0]["arguments"],
            "case_id": "x",
            "tool": "ASan",
            "memory_action": "read",
            "access_bytes": 32,
        },
        cases,
    )
    assert packet["input_recipe"] == cases[0]["recipe"]
    assert packet["failure"]["access_bytes"] == 32
    assert native.runtime_witness({"arguments": ["unknown"]}, cases)["input_recipe"] is None


def test_compiler_locations_map_to_current_replacement_not_guessed_source():
    text = "namespace candidate {\nint j;\nfor(int i=0;i<n;++i){\nint j=1;\n}\n}"
    replacement = "for(int i=0;i<n;++i){\nint j=1;\n}"
    focus = native.diagnostic_focus(
        "unit-2.cpp:4:5: error: redefinition", text, replacement
    )
    assert focus["replacement_line"] == 2
    assert focus["line_code"] == "int j=1;"
    assert (
        native.diagnostic_focus("unknown.cpp:9: bad", text, replacement)["replacement_line"]
        is None
    )


def test_model_cannot_replace_source_or_use_probe_only_array():
    from eval.tsvc151.repair_patch_tools import validate_request

    with pytest.raises(ValueError):
        validate_request(
            {
                "claim": "x",
                "region_id": "a" * 24,
                "replacement": "a[0]=0;",
                "original": "fake",
            },
            40,
        )


def test_compile_identifier_does_not_masquerade_as_runtime_sanitizer():
    reports = [
        {
            "compiler": "GCC",
            "stage": "compile",
            "error": "unknown AddressSanitizer variable",
        }
    ]
    assert native.classify_reports(reports) == "compile_failed"


def test_mixed_compiler_failures_report_the_dominant_runtime_witness():
    recipe = {"n": 40, "arrays": {}}
    cases = [{"input_id": "s", "arguments": ["40", "0", "17", "0", "0"], "recipe": recipe}]
    reports = [
        {
            "compiler": "GCC",
            "valid": False,
            "cases": [
                {
                    "case_id": "n",
                    "valid": False,
                    "source_input_recipe": {"n": 80},
                    "counterexample": {"first_index": "4"},
                }
            ],
        },
        {
            "compiler": "Clang",
            "stage": "sanitizer",
            "error": "ERROR: AddressSanitizer: overflow",
            "runtime_error_origin": "candidate",
            "failure_details": {
                "tool": "ASan",
                "arguments": cases[0]["arguments"],
                "case_id": "s",
            },
        },
    ]
    status = native.classify_reports(reports)
    assert status == "memory_error"
    witness = native.choose_witness(reports, cases, status)
    assert witness["compiler"] == "Clang"
    assert witness["input_recipe"] == recipe
    reports.insert(
        0,
        {
            "compiler": "GCC-timeout",
            "stage": "sanitizer",
            "error": "process timeout",
            "failure_details": {"arguments": ["80"], "kind": "execution_failure"},
        },
    )
    witness = native.choose_witness(reports, cases, status)
    assert witness["compiler"] == "Clang" and witness["input_recipe"] == recipe
