"""Build corpus v3 from byte-exact, commit-pinned upstream HPC functions.

Originals are extracted from the offline snapshots without reformatting.  Each
candidate applies only the declared loop distribution, including explicitly
listed cloning of pure setup statements where lexical scope requires it.
Labels below are source-semantics judgments authored before the first v3
certificate/native run; they are not human annotations.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSION = "expression-fission-corpus-v3"
SOURCE_ROOT = Path("eval/hpc_corpus/sources")

ADAPTER_PARAMETERS = (
    "double* a0, double* a1, double* a2, double* a3, "
    "double* a4, double* a5, int n"
)
LULESH_PRELUDE = "using Real_t = double;\nusing Index_t = int;\n"
LULESH_ADAPTER = f"""
void kernel({ADAPTER_PARAMETERS}) {{
  (void)n;
  CalcElemNodeNormals(a0, a1, a2, a3, a4, a5);
}}
"""
MINIFE_PRELUDE = """
namespace miniFE {
struct Vector {
  using ScalarType = double;
  struct CoefView {
    double* data;
    int length;
    int size() const { return length; }
    double& operator[](int index) { return data[index]; }
    const double& operator[](int index) const { return data[index]; }
  };
  CoefView coefs;
  int local_size;
};
}
"""
MINIFE_ADAPTER = f"""
void kernel({ADAPTER_PARAMETERS}) {{
  using V = miniFE::Vector;
  V x{{{{a0, n}}, n}};
  V y{{{{a1, n}}, n}};
  V w{{{{a2, n}}, n}};
  V x2{{{{a3, n}}, n}};
  V y2{{{{a4, n}}, n}};
  V w2{{{{a5, n}}, n}};
  miniFE::fused_waxpby<V>(1.25, x, -0.75, y, w, 0.5, x2, 1.5, y2, w2);
}}
"""
CROSS_ADAPTER = """
void kernel(@PARAMS@) {{
  (void)a3; (void)a4; (void)a5;
  {function}<double{stride}>(n, a0, a1, a2{arguments});
}}
""".replace("@PARAMS@", ADAPTER_PARAMETERS)
RESIZE_PRELUDE = """#include <cstddef>
#include <cmath>
using std::size_t;
#define min(x, y) ((x) < (y) ? (x) : (y))
"""
RESIZE_ADAPTER = f"""
void kernel({ADAPTER_PARAMETERS}) {{
  (void)a2; (void)a3; (void)a4; (void)a5;
  resize<double, 4>(a0, static_cast<size_t>(n), 1, n / 4,
                    a1, 1, n / 4, 1.0f, 1.0f, false, false);
}}
"""
CROSS_DIRECTIVE = (
    "  #pragma omp target teams distribute parallel for num_threads(256)"
)


def _matching_brace(text: str, opening: int) -> int:
    depth = 0
    state = "code"
    index = opening
    while index < len(text):
        char = text[index]
        following = text[index + 1] if index + 1 < len(text) else ""
        if state == "line_comment":
            if char == "\n":
                state = "code"
        elif state == "block_comment":
            if char == "*" and following == "/":
                state = "code"
                index += 1
        elif state in {"string", "character"}:
            delimiter = '"' if state == "string" else "'"
            if char == "\\":
                index += 1
            elif char == delimiter:
                state = "code"
        elif char == "/" and following == "/":
            state = "line_comment"
            index += 1
        elif char == "/" and following == "*":
            state = "block_comment"
            index += 1
        elif char == '"':
            state = "string"
        elif char == "'":
            state = "character"
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    raise ValueError("Unclosed C++ brace")


def _extract(snapshot: str, marker: str) -> tuple[str, int, int]:
    if snapshot.count(marker) != 1:
        raise ValueError(f"Extraction marker is not unique: {marker!r}")
    start = snapshot.index(marker)
    opening = snapshot.index("{", start + len(marker))
    end = _matching_brace(snapshot, opening) + 1
    return snapshot[start:end], start, end


def _statements(body: str) -> list[str]:
    statements = []
    start = 0
    round_depth = square_depth = brace_depth = 0
    for index, char in enumerate(body):
        if char == "(":
            round_depth += 1
        elif char == ")":
            round_depth -= 1
        elif char == "[":
            square_depth += 1
        elif char == "]":
            square_depth -= 1
        elif char == "{":
            brace_depth += 1
        elif char == "}":
            brace_depth -= 1
        elif (
            char == ";"
            and round_depth == 0
            and square_depth == 0
            and brace_depth == 0
        ):
            statements.append(body[start : index + 1])
            start = index + 1
    if body[start:].strip():
        raise ValueError("Loop body has a non-statement suffix")
    return statements


def _distribute(
    original: str,
    header: str,
    groups: list[list[int]],
    *,
    prefix_count: int = 0,
    directive: str = "",
) -> tuple[str, dict]:
    if original.count(header) != 1:
        raise ValueError(f"Loop header is not unique: {header!r}")
    loop_start = original.index(header)
    opening = original.index("{", loop_start + len(header) - 1)
    closing = _matching_brace(original, opening)
    body = original[opening + 1 : closing]
    statements = _statements(body)
    covered = set(range(prefix_count))
    for group in groups:
        covered.update(group)
    if covered != set(range(len(statements))):
        raise ValueError("Fission does not account for every loop statement")
    indentation = re.match(r"\s*", original[loop_start:]).group(0)
    generated = []
    for group_index, group in enumerate(groups):
        selected = list(range(prefix_count)) + group
        lines = []
        if group_index and directive:
            lines.append(directive)
        lines.append(header)
        for statement_index in selected:
            statement = statements[statement_index].strip()
            lines.append("  " + statement.replace("\n", "\n  "))
        lines.append("}")
        generated.append("\n".join(lines))
    replacement = ("\n" + indentation).join(generated)
    candidate = original[:loop_start] + replacement + original[closing + 1 :]
    transformation = {
        "kind": "mechanical_loop_fission",
        "loop_header": header,
        "groups": groups,
        "cloned_pure_prefix_statements": list(range(prefix_count)),
        "candidate_loop_count": len(groups),
        "fp_expressions_changed": False,
        "iteration_domains_changed": False,
        "restrict_added": False,
    }
    return candidate, transformation


def _source_record(manifest: dict, project: str, upstream_path: str) -> dict:
    matches = [
        item
        for item in manifest["files"]
        if item["project"] == project and item["upstream_path"] == upstream_path
    ]
    if len(matches) != 1:
        raise ValueError("Missing or ambiguous source manifest entry")
    item = dict(matches[0])
    payload = (ROOT / SOURCE_ROOT / item["path"]).read_bytes()
    if hashlib.sha256(payload).hexdigest() != item["sha256"]:
        raise ValueError(f"Snapshot hash mismatch: {item['path']}")
    item["path"] = (SOURCE_ROOT / item["path"]).as_posix()
    return item


def _with_extraction(
    source: dict,
    snapshot: str,
    extracted: str,
    start: int,
    end: int,
    function: str,
) -> dict:
    return {
        **source,
        "function": function,
        "start_byte": len(snapshot[:start].encode("utf-8")),
        "end_byte": len(snapshot[:end].encode("utf-8")),
        "start_line": snapshot.count("\n", 0, start) + 1,
        "end_line": snapshot.count("\n", 0, end) + 1,
        "extraction_sha256": hashlib.sha256(extracted.encode("utf-8")).hexdigest(),
    }


def _case(
    *,
    case_id: str,
    family: str,
    original: str,
    candidate: str,
    label: str,
    rationale: str,
    source: dict,
    adaptation: str,
    transformation: dict,
    compile_prelude: str = "",
    compile_helpers: str = "",
    namespace: str = "",
    native_adapter: str,
    alias_profiles: list[list[int]] | None = None,
    size_multiplier: int = 1,
    minimum_logical_size: int = 0,
) -> dict:
    return {
        "case_id": case_id,
        "family": family,
        "original": original,
        "candidate": candidate,
        "ground_truth": {
            "label": label,
            "rationale": rationale,
            "method": "source_semantics_review_before_v3_certificate",
            "reviewer": "single_agent_source_review_not_human",
            "blinded": True,
        },
        "provenance": {
            "benchmark": source["project"],
            "repository": source["repository"],
            "commit": source["commit"],
            "license": source["license"],
            "sources": [source],
            "adaptation": adaptation,
            "transformation": transformation,
            "compile_prelude": compile_prelude,
            "compile_helpers": compile_helpers,
            "compile_namespace": namespace,
            "native_adapter": native_adapter,
            "native_function": "kernel",
            "analysis_function": source["function"],
            "input_contract": (
                "Ordinary pointers may alias unless restrict is present in the upstream "
                "function. Exact bitwise outputs are compared for all six logical arrays."
            ),
            "alias_profiles": alias_profiles or [],
            "size_multiplier": size_multiplier,
            "minimum_logical_size": minimum_logical_size,
        },
    }


def _lulesh_cases(manifest: dict) -> list[dict]:
    source = _source_record(manifest, "LULESH", "lulesh.cc")
    snapshot = (ROOT / source["path"]).read_text(encoding="utf-8")
    original, start, end = _extract(
        snapshot, "static inline\nvoid CalcElemNodeNormals"
    )
    helper, helper_start, helper_end = _extract(
        snapshot, "static inline\nvoid SumElemFaceNormal"
    )
    source["license_path"] = source["path"]
    source["license_notice_lines"] = [1, 146]
    source = _with_extraction(
        source, snapshot, original, start, end, "CalcElemNodeNormals"
    )
    helper_record = _with_extraction(
        dict(source), snapshot, helper, helper_start, helper_end, "SumElemFaceNormal"
    )
    helper_record["role"] = "byte_exact_compile_helper"
    cases = []
    header = "for (Index_t i = 0 ; i < 8 ; ++i) {"
    for suffix, groups in (
        ("pfx_then_pfy_pfz", [[0], [1, 2]]),
        ("pfx_pfy_then_pfz", [[0, 1], [2]]),
    ):
        candidate, transformation = _distribute(original, header, groups)
        case = _case(
            case_id=f"lulesh_calc_elem_node_normals_{suffix}",
            family="lulesh_calc_elem_node_normals_initialization",
            original=original,
            candidate=candidate,
            label="equivalent",
            rationale=(
                "The distributed loop only zeroes pfx/pfy/pfz and performs no reads. "
                "After all split passes, the complete array state before the unchanged "
                "six face updates is identical, including under pointer aliasing."
            ),
            source=source,
            adaptation=(
                "Only the first initialization loop is distributed; all six face calls "
                "and the original function bytes are otherwise retained. Real_t/Index_t "
                "and SumElemFaceNormal are explicit shared compile context."
            ),
            transformation=transformation,
            compile_prelude=LULESH_PRELUDE,
            compile_helpers=helper,
            native_adapter=LULESH_ADAPTER,
            minimum_logical_size=8,
        )
        case["provenance"]["sources"].append(helper_record)
        cases.append(case)
    return cases


def _minife_case(manifest: dict) -> dict:
    source = _source_record(manifest, "miniFE", "ref/src/Vector_functions.hpp")
    snapshot = (ROOT / source["path"]).read_text(encoding="utf-8")
    marker = "template<typename VectorType>\nvoid\n  fused_waxpby"
    original, start, end = _extract(snapshot, marker)
    candidate, transformation = _distribute(
        original, "for(int i=0; i<n; ++i) {", [[1], [0]]
    )
    license_record = _source_record(manifest, "miniFE", "LICENSE")
    source["license_path"] = license_record["path"]
    source["license_sha256"] = license_record["sha256"]
    source["license"] = "LGPL-2.1-or-later (upstream source notice)"
    source = _with_extraction(source, snapshot, original, start, end, "fused_waxpby")
    return _case(
        case_id="minife_fused_waxpby_split_reversed",
        family="minife_fused_waxpby",
        original=original,
        candidate=candidate,
        label="non_equivalent",
        rationale=(
            "The upstream signature has no restrict or non-aliasing contract. The "
            "candidate runs the w2 pass before the w pass. If w aliases x2/y2, the "
            "original w2 expression observes the same-iteration w update, while the "
            "reversed candidate reads the old x2/y2 values."
        ),
        source=source,
        adaptation=(
            "The real upstream fused loop is split into its two existing updates with "
            "the pass order reversed. A non-owning Vector/CoefView compile shim and one "
            "instantiate the template; they are identical for original and candidate."
        ),
        transformation=transformation,
        compile_prelude=MINIFE_PRELUDE,
        namespace="miniFE",
        native_adapter=MINIFE_ADAPTER,
        alias_profiles=[[2, 3], [2, 4]],
    )


def _cross_cases(manifest: dict) -> list[dict]:
    source = _source_record(manifest, "HeCBench", "src/cross-omp/main.cpp")
    snapshot = (ROOT / source["path"]).read_text(encoding="utf-8")
    license_record = _source_record(manifest, "HeCBench", "LICENSE")
    source["license"] = "BSD-3-Clause (HeCBench root LICENSE)"
    source["license_path"] = license_record["path"]
    source["license_sha256"] = license_record["sha256"]
    specifications = (
        (
            "cross_kernel",
            "template <typename T, typename StrideType>\nvoid cross_kernel(",
            3,
            ", int",
            ", 1, 1, 1",
        ),
        (
            "cross2_kernel",
            "template <typename T, typename StrideType>\nvoid cross2_kernel(",
            9,
            ", int",
            ", 1, 1, 1",
        ),
        ("cross3_kernel", "template <typename T>\nvoid cross3_kernel(", 9, "", ""),
    )
    cases = []
    for function, marker, prefix_count, stride, arguments in specifications:
        original, start, end = _extract(snapshot, marker)
        body_start = original.index("for (int i = 0; i < numel; i++) {")
        body_open = original.index("{", body_start)
        body_close = _matching_brace(original, body_open)
        count = len(_statements(original[body_open + 1 : body_close]))
        groups = [[index, index + 3] for index in range(prefix_count, prefix_count + 3)]
        if count != prefix_count + 6:
            raise ValueError(f"Unexpected {function} statement layout")
        candidate, transformation = _distribute(
            original,
            "for (int i = 0; i < numel; i++) {",
            groups,
            prefix_count=prefix_count,
            directive=CROSS_DIRECTIVE,
        )
        extracted_source = _with_extraction(
            dict(source), snapshot, original, start, end, function
        )
        adapter = CROSS_ADAPTER.format(
            function=function, stride=stride, arguments=arguments
        )
        cases.append(
            _case(
                case_id=f"hecbench_{function}_output_fission",
                family=f"hecbench_{function}",
                original=original,
                candidate=candidate,
                label="non_equivalent",
                rationale=(
                    "out may alias x1/x2. The original computes all three components "
                    "before any component store. Separate passes re-read source values "
                    "after earlier component stores, so an out==x1 input distinguishes "
                    "them."
                ),
                source=extracted_source,
                adaptation=(
                    "Each candidate pass retains one component calculation/store pair. "
                    "Only the read-only pointer/input setup is cloned to satisfy lexical "
                    "scope; arithmetic, strides, domains and the OpenMP directive are "
                    "unchanged."
                ),
                transformation=transformation,
                native_adapter=adapter,
                alias_profiles=[[0, 1], [0, 2]],
                size_multiplier=3,
            )
        )
    return cases


def _resize_case(manifest: dict) -> dict:
    source = _source_record(manifest, "HeCBench", "src/resize-omp/main.cpp")
    snapshot = (ROOT / source["path"]).read_text(encoding="utf-8")
    license_record = _source_record(manifest, "HeCBench", "src/resize-omp/LICENSE")
    source["license"] = "Apache-2.0 (resize-omp directory LICENSE)"
    source["license_path"] = license_record["path"]
    source["license_sha256"] = license_record["sha256"]
    marker = "template <class T, std::size_t CHANNELS_PER_ITER>\nvoid resize ("
    original, start, end = _extract(snapshot, marker)
    candidate, transformation = _distribute(
        original,
        "for (int i = 0; i < CHANNELS_PER_ITER; i++) {",
        [[0], [1], [2]],
    )
    source = _with_extraction(source, snapshot, original, start, end, "resize")
    return _case(
        case_id="hecbench_resize_inner_index_fission",
        family="hecbench_resize_inner_indices",
        original=original,
        candidate=candidate,
        label="non_equivalent",
        rationale=(
            "For CHANNELS_PER_ITER=4, output uses in_idx/out_idx before their updates "
            "in the original iteration. In the candidate all output stores occur before "
            "either index-update pass, so they repeatedly use the initial indices."
        ),
        source=source,
        adaptation=(
            "The existing inner channel loop is distributed into output, in_idx and "
            "out_idx passes. The upstream min macro, cstddef/cmath context and a fixed "
            "four-channel adapter are shared by both revisions."
        ),
        transformation=transformation,
        compile_prelude=RESIZE_PRELUDE,
        native_adapter=RESIZE_ADAPTER,
    )


def materialize_native_source(case: dict, revision: str) -> str:
    if revision not in {"original", "candidate"}:
        raise ValueError("Unknown source revision")
    provenance = case["provenance"]
    namespace = provenance.get("compile_namespace", "")
    source = case[revision]
    if namespace:
        source = f"namespace {namespace} {{\n{source}\n}}\n"
    return (
        provenance.get("compile_prelude", "")
        + provenance.get("compile_helpers", "")
        + "\n"
        + source
        + "\n"
        + provenance["native_adapter"]
    )


def build_corpus(root=ROOT) -> dict:
    global ROOT
    ROOT = Path(root)
    manifest = json.loads(
        (ROOT / SOURCE_ROOT / "manifest.json").read_text(encoding="utf-8")
    )
    cases = [
        *_lulesh_cases(manifest),
        _minife_case(manifest),
        *_cross_cases(manifest),
        _resize_case(manifest),
    ]
    for case in cases:
        source = case["provenance"]["sources"][0]
        payload = (ROOT / source["path"]).read_bytes()
        extracted = payload[source["start_byte"] : source["end_byte"]].decode("utf-8")
        if extracted != case["original"] or payload.count(extracted.encode()) != 1:
            raise ValueError(f"Original is not a unique byte extraction: {case['case_id']}")
    return {
        "version": VERSION,
        "description": (
            "Seven fission pairs from unmodified upstream LULESH, miniFE and "
            "HeCBench functions, with commit-pinned snapshots and alias-aware labels."
        ),
        "ground_truth_contract": (
            "Exact output equality for all defined inputs, including permitted aliasing. "
            "Native differential evidence is bounded and does not replace source labels."
        ),
        "labeling": {
            "reviewers": 1,
            "human_annotation": False,
            "new_cases": (
                "All labels authored before running the v3 certificate/native matrix."
            ),
            "blinded_cases": len(cases),
        },
        "cases": cases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "eval/expression_study/hpc_corpus.json",
    )
    arguments = parser.parse_args()
    corpus = build_corpus()
    arguments.output.write_text(
        json.dumps(corpus, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps({"output": str(arguments.output), "cases": len(corpus["cases"])}))


if __name__ == "__main__":
    main()
