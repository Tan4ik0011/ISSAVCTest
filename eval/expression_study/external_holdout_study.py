# ruff: noqa: E501 -- embedded upstream C++ and Markdown tables
"""Post-freeze external NPB-CPP fission hold-out with native ground-truth checks.

Case selection, mechanical groups and universal source-semantics labels are fixed
in this file before any certificate or native execution.  No rule changes are
made by this runner.  Native reports separate ordinary non-alias inputs from
explicit alias inputs; differential evidence remains bounded, not a formal proof.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import tempfile
from collections import Counter
from pathlib import Path

from Backend.verification.certificate_verifier import verify_certificate
from Backend.verification.experiment_matrix import _wilson
from Backend.verification.fission_certificate import certify_fission
from eval.expression_study.build_hpc_corpus import (
    _distribute,
    _matching_brace,
    _source_record,
    _statements,
)
from eval.expression_study.hpc_native_validation import CONFIGS, _execute, _version

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "eval/hpc_corpus/sources/manifest.json"
PROTOCOL = "npb-external-post-freeze-holdout-v1"
VERSION = "npb-external-fission-holdout-v1"

PRELUDE = """// Identical minimal NPB loop compile shim; no restrict or pragma is added.
double *q, *z, *r, *p, *x;
int lastcol, firstcol, naa;
double alpha;
double observed[4];
"""

DRIVER = r"""
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <initializer_list>
#include <iostream>
#include <limits>
#include <sstream>
#include <string>
#include <utility>
#include <vector>
void kernel(int);
static uint64_t mix(uint64_t left, uint64_t right) {
  return (left ^ right) * UINT64_C(1099511628211);
}
static double input_value(int slot, int index) {
  return static_cast<double>((index * 37 + slot * 61 + 19) % 257 - 128) / 7.0;
}
static std::string run_case(int n, bool special, bool misaligned,
    const std::vector<std::pair<int, int>>& aliases, const std::string& name) {
  const int logical = std::max(8, n + 2);
  std::vector<std::vector<double>> storage(5);
  std::vector<double*> pointers(5, nullptr);
  for (int slot = 0; slot < 5; ++slot) {
    storage[slot].resize(static_cast<size_t>(logical) + 2, 0.0);
    double* data = storage[slot].data() + (misaligned ? 1 : 0);
    pointers[slot] = data;
    for (int index = 0; index < logical; ++index) data[index] = input_value(slot, index);
    if (special) {
      data[0] = std::numeric_limits<double>::quiet_NaN();
      data[1] = std::numeric_limits<double>::infinity();
      data[2] = -0.0;
    }
  }
  for (const auto& alias : aliases) pointers[alias.first] = pointers[alias.second];
  q = pointers[0]; z = pointers[1]; r = pointers[2]; p = pointers[3]; x = pointers[4];
  for (int index = 0; index < 4; ++index) observed[index] = 0.0;
  kernel(n);
  uint64_t hash = UINT64_C(1469598103934665603);
  for (double* array : pointers) for (int index = 0; index < logical; ++index) {
    uint64_t bits; std::memcpy(&bits, &array[index], sizeof(bits)); hash = mix(hash, bits);
  }
  for (int index = 0; index < 4; ++index) {
    uint64_t bits; std::memcpy(&bits, &observed[index], sizeof(bits)); hash = mix(hash, bits);
  }
  std::ostringstream output;
  output << name << " " << std::hex << std::setw(16) << std::setfill('0') << hash;
  return output.str();
}
int main() {
  for (int n : {1, 2, 3, 7, 8, 31, 32, 33})
    std::cout << run_case(n, false, false, {}, "size_" + std::to_string(n)) << "\n";
  for (int n : {8, 33}) {
    std::cout << run_case(n, true, false, {}, "special_" + std::to_string(n)) << "\n";
    std::cout << run_case(n, false, true, {}, "misaligned_" + std::to_string(n)) << "\n";
  }
  @ALIASES@
  return 0;
}
"""

CASE_SPECS = [
    {
        "case_id": "npb_cg_main_zero_q_z_r_p",
        "family": "npb_cg_main_initialization",
        "function": "main",
        "header": "for(j = 0; j<lastcol-firstcol+1; j++){",
        "statements": ["q[j] = 0.0;", "z[j] = 0.0;", "r[j] = 0.0;", "p[j] = 0.0;"],
        "groups": [[0, 1], [2, 3]],
        "setup": "  lastcol = n - 1; firstcol = 0;\n",
        "post": "",
        "label": "equivalent",
        "rationale": "Every statement is a zero store to the current cell; all split passes preserve the same final zero state even under pointer aliasing.",
        "alias_profiles": [[0, 1], [2, 3], [0, 4]],
        "native_contract": "all_tested_inputs_equivalent",
    },
    {
        "case_id": "npb_cg_conj_grad_initialize",
        "family": "npb_cg_conj_grad_initialization",
        "function": "conj_grad",
        "header": "for(j = 0; j < naa+1; j++){",
        "statements": ["q[j] = 0.0;", "z[j] = 0.0;", "r[j] = x[j];", "p[j] = r[j];"],
        "groups": [[0, 1], [2, 3]],
        "setup": "  naa = n - 1;\n",
        "post": "",
        "label": "equivalent",
        "rationale": "The pass boundary is after pure q/z stores; r=x then p=r retains per-index order, and no same-index read/write dependence crosses the boundary.",
        "alias_profiles": [[0, 4], [3, 2], [0, 1]],
        "native_contract": "all_tested_inputs_equivalent",
    },
    {
        "case_id": "npb_cg_conj_grad_update_reversed",
        "family": "npb_cg_conj_grad_update",
        "function": "conj_grad",
        "header": "for(j = 0; j < lastcol - firstcol + 1; j++){",
        "statements": ["z[j] = z[j] + alpha*p[j];", "r[j] = r[j] - alpha*q[j];"],
        "groups": [[1], [0]],
        "setup": "  lastcol = n - 1; firstcol = 0; alpha = 0.375;\n",
        "post": "",
        "label": "non_equivalent",
        "rationale": "Reversing passes changes r's read of q when q aliases z: the original reads the updated z/q cell, while the candidate reads it before the z update.",
        "alias_profiles": [[0, 1], [3, 2]],
        "native_contract": "non_alias_equivalent_alias_counterexample",
    },
    {
        "case_id": "npb_cg_main_independent_norms",
        "family": "npb_cg_main_norm_reductions",
        "function": "main",
        "header": "for(j = 0; j < lastcol - firstcol + 1; j++){",
        "statements": [
            "norm_temp1 = norm_temp1 + x[j] * z[j];",
            "norm_temp2 = norm_temp2 + z[j] * z[j];",
        ],
        "groups": [[0], [1]],
        "setup": "  lastcol = n - 1; firstcol = 0;\n  double norm_temp1 = 0.0, norm_temp2 = 0.0;\n",
        "post": "  observed[0] = norm_temp1; observed[1] = norm_temp2;\n",
        "label": "equivalent",
        "rationale": "The two scalar reductions are independent and each retains its original iteration order; x and z are read-only, including under aliasing.",
        "alias_profiles": [[4, 1]],
        "native_contract": "all_tested_inputs_equivalent",
    },
    {
        "case_id": "npb_cg_conj_grad_residual_scalar_chain",
        "family": "npb_cg_conj_grad_residual",
        "function": "conj_grad",
        "header": "for(j = 0; j < lastcol-firstcol+1; j++){",
        "statements": ["d   = x[j] - r[j];", "sum = sum + d*d;"],
        "groups": [[0], [1]],
        "setup": "  lastcol = n - 1; firstcol = 0;\n  double d = 0.0, sum = 0.0;\n",
        "post": "  observed[0] = sum; observed[1] = d;\n",
        "label": "non_equivalent",
        "rationale": "The second pass reuses only the final d for every iteration instead of consuming each iteration's d; the scalar recurrence changes the reduction and final sum.",
        "alias_profiles": [],
        "native_contract": "non_alias_counterexample",
    },
]


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _function(snapshot: str, name: str) -> tuple[str, int, int]:
    marker = "int main(int argc, char **argv){" if name == "main" else "static void conj_grad(int colidx[],"
    start = snapshot.index(marker) if name == "main" else snapshot.rindex(marker)
    opening = snapshot.index("{", start)
    end = _matching_brace(snapshot, opening) + 1
    return snapshot[start:end], start, end


def _loop(function: str, header: str, expected: list[str]) -> str:
    matches = []
    cursor = 0
    while True:
        start = function.find(header, cursor)
        if start < 0:
            break
        opening = function.index("{", start + len(header) - 1)
        closing = _matching_brace(function, opening)
        statements = _statements(function[opening + 1 : closing])
        if [item.strip() for item in statements] == [item.strip() for item in expected]:
            matches.append(function[start : closing + 1])
        cursor = closing + 1
    if len(matches) != 1:
        raise ValueError(f"Expected one loop for {header!r}, got {len(matches)}")
    return matches[0]


def build_cases() -> tuple[list[dict], dict]:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    source = _source_record(manifest, "NPB-CPP", "NPB-SER/CG/cg.cpp")
    snapshot = (ROOT / source["path"]).read_text(encoding="utf-8")
    functions = {name: _function(snapshot, name) for name in ("main", "conj_grad")}
    cases = []
    for spec in CASE_SPECS:
        upstream, start, end = functions[spec["function"]]
        loop = _loop(upstream, spec["header"], spec["statements"])
        original = PRELUDE + "void kernel(int n) {\n  int j;\n" + spec["setup"] + loop + "\n" + spec["post"] + "}\n"
        candidate, transformation = _distribute(original, spec["header"], spec["groups"])
        cases.append({
            "case_id": spec["case_id"],
            "family": spec["family"],
            "original": original,
            "candidate": candidate,
            "ground_truth": {
                "label": spec["label"],
                "rationale": spec["rationale"],
                "method": "fixed_before_post_freeze_certificate_and_native_run",
                "human_annotation": False,
            },
            "native_contract": spec["native_contract"],
            "real_program_contract": "NPB arrays are disjoint objects in the original program",
            "adapter_alias_contract": "only identical-base aliases declared in alias_profiles are tested; shifted overlaps are forbidden and untested",
            "alias_profiles": spec["alias_profiles"],
            "provenance": {
                **source,
                "function": spec["function"],
                "function_start_line": snapshot.count("\n", 0, start) + 1,
                "function_end_line": snapshot.count("\n", 0, end) + 1,
                "loop_sha256": _digest(loop),
                "upstream_loop_byte_exact": loop in upstream,
                "transformation": transformation,
            },
        })
    corpus = {
        "version": VERSION,
        "protocol": PROTOCOL,
        "source_snapshot_sha256": source["sha256"],
        "selection_frozen_before_execution": True,
        "human_annotation": False,
        "cases": cases,
    }
    return cases, corpus


def _driver(case: dict) -> str:
    lines = []
    for profile_index, (left, right) in enumerate(case["alias_profiles"]):
        for n in (8, 33):
            lines.append(
                f'  std::cout << run_case({n}, false, false, {{{{{left}, {right}}}}}, '
                f'"alias_{profile_index}_" + std::to_string({n})) << "\\n";'
            )
    return DRIVER.replace("@ALIASES@", "\n".join(lines))


def run_native(case: dict) -> dict:
    record = {
        "case_id": case["case_id"],
        "ground_truth": case["ground_truth"]["label"],
        "native_contract": case["native_contract"],
        "executions": [],
    }
    with tempfile.TemporaryDirectory(prefix="isac-npb-holdout-") as temporary:
        directory = Path(temporary)
        for config, compiler, flags in CONFIGS:
            revisions = {
                revision: _execute(case[revision], _driver(case), compiler, flags, directory, revision)
                for revision in ("original", "candidate")
            }
            errors = [result for result in revisions.values() if "error" in result]
            if errors:
                record["status"] = "infrastructure_error"
                record["errors"] = errors
                return record
            old, new = revisions["original"]["records"], revisions["candidate"]["records"]
            failed = sorted(name for name, value in old.items() if new.get(name) != value)
            failed.extend(f"missing_{name}" for name in sorted(set(old) ^ set(new)))
            record["executions"].append({
                "config": config,
                "compiler": compiler,
                "valid_input_cases": sum(not name.startswith("alias_") for name in old),
                "alias_input_cases": sum(name.startswith("alias_") for name in old),
                "valid_input_mismatches": sum(not name.startswith("alias_") for name in failed),
                "alias_input_mismatches": sum(name.startswith("alias_") for name in failed),
                "failed_case_ids": failed,
            })
    record["status"] = "completed"
    return record


def _markdown(report: dict) -> str:
    summary = report["summary"]
    lines = [
        "# Post-freeze external NPB-CPP hold-out",
        "",
        f"Protocol: `{report['protocol']}`",
        f"Cases: **{summary['cases']}**; equivalent: **{summary['equivalent']}**; non-equivalent: **{summary['non_equivalent']}**.",
        f"Certificate outcomes: verified **{summary['statuses'].get('verified', 0)}**, rejected **{summary['statuses'].get('rejected', 0)}**, unknown **{summary['statuses'].get('unknown', 0)}**.",
        f"False verified: **{summary['false_verified']}**; false rejected: **{summary['false_rejected']}**.",
        f"Decisive coverage: **{summary['decisive_coverage']:.3f}**; decisive accuracy: **{summary['decisive_accuracy'] if summary['decisive_accuracy'] is not None else 'n/a'}**; Wilson 95 %: **{summary['decisive_accuracy_wilson_95'] if summary['decisive_accuracy'] is not None else 'n/a'}**.",
        f"Native: **{summary['native_valid_input_executions']}** non-alias and **{summary['native_alias_input_executions']}** alias executions; infrastructure errors **{summary['native_infrastructure_errors']}**.",
        "",
        "| Case | Ground truth | Certificate | Replay | Non-alias mismatches | Alias mismatches |",
        "|---|---|---|---|---:|---:|",
    ]
    native = {item["case_id"]: item for item in report["native"]}
    replay = {item["case_id"]: item for item in report["independent_replay"]}
    for item in report["certificates"]:
        case_id = item["case_id"]
        native_record = native[case_id]
        lines.append(
            f"| `{case_id}` | {item['ground_truth']} | **{item['certificate']['status']}** | "
            f"{replay[case_id]['status']} | "
            f"{native_record.get('valid_input_mismatches', 'n/a')} | "
            f"{native_record.get('alias_input_mismatches', 'n/a')} |"
        )
    lines.extend([
        "",
        "## Scope",
        "",
        "- NPB-CPP was not used to develop the frozen v3 rules; cases and labels are fixed in the runner before execution.",
        "- This is a five-case function/loop-level external hold-out, not broad benchmark generalization and not human-annotated ground truth.",
            "- Native differential evidence compares 64-bit checksums of bit state and remains bounded.",
            "- The real NPB program uses disjoint arrays; the adapter tests only declared identical-base aliases. Shifted overlaps are forbidden and untested.",
            "- Alias executions are counted separately from ordinary non-alias inputs.",
        "- No speedup or runtime-path claim is made.",
        "",
    ])
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    output = arguments.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    cases, corpus = build_cases()
    (output / "corpus.json").write_text(json.dumps(corpus, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    certificates = []
    replay = []
    native = []
    for case in cases:
        certificate = certify_fission(case["original"], case["candidate"], function="kernel")
        certificates.append({"case_id": case["case_id"], "ground_truth": case["ground_truth"]["label"], "certificate": certificate})
        replay.append({"case_id": case["case_id"], **verify_certificate(certificate, case["original"], case["candidate"])})
        native_record = run_native(case)
        executions = native_record.get("executions", [])
        native_record["valid_input_mismatches"] = sum(item["valid_input_mismatches"] for item in executions)
        native_record["alias_input_mismatches"] = sum(item["alias_input_mismatches"] for item in executions)
        native.append(native_record)
    decisive = [item for item in certificates if item["certificate"]["status"] in {"verified", "rejected"}]
    correct = [
        item for item in decisive
        if (item["certificate"]["status"] == "verified") == (item["ground_truth"] == "equivalent")
    ]
    false_verified = sum(item["certificate"]["status"] == "verified" and item["ground_truth"] != "equivalent" for item in certificates)
    false_rejected = sum(item["certificate"]["status"] == "rejected" and item["ground_truth"] == "equivalent" for item in certificates)
    report = {
        "protocol": PROTOCOL,
        "corpus_version": VERSION,
        "runner_sha256": _digest(Path(__file__).read_text(encoding="utf-8")),
        "environment": {
            "platform": platform.platform(), "python": platform.python_version(),
            "clang": _version("clang++"), "gcc": _version("g++"), "network": "none",
        },
        "certificates": certificates,
        "independent_replay": replay,
        "native": native,
        "summary": {
            "cases": len(cases),
            "equivalent": sum(case["ground_truth"]["label"] == "equivalent" for case in cases),
            "non_equivalent": sum(case["ground_truth"]["label"] == "non_equivalent" for case in cases),
            "statuses": dict(Counter(item["certificate"]["status"] for item in certificates)),
            "false_verified": false_verified,
            "false_rejected": false_rejected,
            "decisive_coverage": len(decisive) / len(cases),
            "decisive_accuracy": len(correct) / len(decisive) if decisive else None,
            "decisive_accuracy_wilson_95": _wilson(len(correct), len(decisive)) if decisive else [None, None],
            "independent_replay_valid": sum(item.get("valid") for item in replay),
            "independent_replay_invalid": sum(not item.get("valid") for item in replay),
            "native_valid_input_executions": sum(execution["valid_input_cases"] for item in native for execution in item.get("executions", [])),
            "native_alias_input_executions": sum(execution["alias_input_cases"] for item in native for execution in item.get("executions", [])),
            "native_valid_input_mismatches": sum(item.get("valid_input_mismatches", 0) for item in native),
            "native_alias_input_mismatches": sum(item.get("alias_input_mismatches", 0) for item in native),
            "native_infrastructure_errors": sum(item["status"] == "infrastructure_error" for item in native),
            "speedup_measured": False,
        },
        "limitations": [
            "Five loops from one newly pinned NPB-CPP source file; no broad generalization claim.",
            "Source labels are single-agent review fixed before execution, not independent human annotation.",
            "Native differential tests compare 64-bit bit-state checksums on bounded inputs, not cell-by-cell equality or formal proofs.",
            "Real-program disjoint arrays and adapter identical-base aliases are separate contracts; shifted overlaps are excluded.",
            "Correctness, emitted SIMD and speedup are separate; this hold-out does not measure SIMD or speedup.",
        ],
    }
    (output / "study.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    (output / "study.md").write_text(_markdown(report), encoding="utf-8", newline="\n")
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
