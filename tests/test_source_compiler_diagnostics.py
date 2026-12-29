from pathlib import Path

from Backend.candidate_patch import function_contract
from eval.tsvc151.source_compiler_diagnostics import target_facts


def test_target_diagnostics_exclude_immutable_helper_lines_and_keep_unknown_dependencies():
    source = (
        Path(__file__).resolve().parents[1] / "eval/tsvc151/sources/s231.cpp"
    ).read_text()
    _, fn, _ = function_contract(source)
    result = target_facts(
        source,
        {
            "reports": [
                {
                    "compiler": "GCC",
                    "remarks": [
                        {"line": 1, "message": "helper"},
                        {"line": fn.extent.start.line + 1, "message": "target"},
                    ],
                }
            ]
        },
    )
    assert result["compiler_reports"][0]["remarks"] == [
        {"line": fn.extent.start.line + 1, "message": "target"}
    ]
    assert result["independence"].startswith("unknown")
