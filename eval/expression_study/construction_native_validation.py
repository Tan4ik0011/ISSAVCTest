# ruff: noqa: E501 -- embedded C++ source strings and Markdown tables
"""Networkless native validation for construction corpus v4 and SIMD families.

All 88 pairs run under independent GCC/Clang exact-bit differential tests.
One predeclared variant per family additionally runs ASan/UBSan.  Separate Clang
controls test SIMD loss, induction renaming, line shifts and duplicate IDs.
No timing or speedup is collected.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import tempfile
from collections import Counter
from pathlib import Path

from Backend.verification.experiment_matrix import (
    CONSTRUCTION_CORPUS_VERSIONS,
    load_corpus,
)
from Backend.verification.expression_provenance import build_clang_provenance
from Backend.verification.simd_mutation_testing import evaluate_simd_loss_mutations
from eval.expression_study.hpc_native_validation import CONFIGS, _execute, _version
from eval.expression_study.native_validation import _independent_metrics

DRIVER = r"""
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <limits>
#include <sstream>
#include <string>
#include <vector>
void kernel(double*, double*, double*, double*, double*, double*, int);
static uint64_t mix(uint64_t a, uint64_t b) { return (a ^ b) * UINT64_C(1099511628211); }
static double value(int slot, int i) { return ((i * 37 + slot * 61 + 19) % 257 - 128) / 7.0; }
static std::string run_case(int n, bool special, bool misaligned, bool alias, const char* name) {
  const int logical = std::max(8, n * 4 + 4);
  std::vector<std::vector<double>> storage(6);
  std::vector<double*> p(6);
  for (int s = 0; s < 6; ++s) {
    storage[s].resize(static_cast<size_t>(logical) + 2, 0.0);
    p[s] = storage[s].data() + (misaligned ? 1 : 0);
    for (int i = 0; i < logical; ++i) p[s][i] = value(s, i);
    if (special) {
      p[s][0] = std::numeric_limits<double>::quiet_NaN();
      p[s][1] = std::numeric_limits<double>::infinity();
      p[s][2] = -0.0;
    }
  }
  if (alias) p[1] = p[0];
  kernel(p[0], p[1], p[2], p[3], p[4], p[5], n);
  uint64_t hash = UINT64_C(1469598103934665603);
  for (int s = 0; s < 6; ++s) for (int i = 0; i < logical; ++i) {
    uint64_t bits; std::memcpy(&bits, &p[s][i], sizeof(bits)); hash = mix(hash, bits);
  }
  std::ostringstream out; out << name << " " << std::hex << std::setw(16) << std::setfill('0') << hash;
  return out.str();
}
int main() {
  for (int n : {0, 1, 2, 3, 4, 7, 8, 31, 32, 33})
    std::cout << run_case(n, false, false, false, ("size_" + std::to_string(n)).c_str()) << "\n";
  for (int n : {8, 33}) {
    std::cout << run_case(n, true, false, false, ("special_" + std::to_string(n)).c_str()) << "\n";
    std::cout << run_case(n, false, true, false, ("misaligned_" + std::to_string(n)).c_str()) << "\n";
    std::cout << run_case(n, false, false, true, ("alias_" + std::to_string(n)).c_str()) << "\n";
  }
}
"""

SIMD_FAMILY_SOURCES = {
    "float_add_mul": """void kernel(float *__restrict a, float *__restrict b, float *__restrict c, float *__restrict d) {
  const int n = 32;
  for (int i = 0; i < n; ++i) { a[i] += b[i] * c[i]; }
  for (int j = 0; j < n; ++j) { d[j] = b[j] + c[j]; }
}
""",
    "float_sub_div": """void kernel(float *__restrict a, float *__restrict b, float *__restrict c, float *__restrict d) {
  const int n = 32;
  for (int i = 0; i < n; ++i) { a[i] -= b[i] * c[i]; }
  for (int j = 0; j < n; ++j) { d[j] = b[j] / c[j]; }
}
""",
    "double_add_sub": """void kernel(double *__restrict a, double *__restrict b, double *__restrict c, double *__restrict d) {
  const int n = 32;
  for (int i = 0; i < n; ++i) { a[i] = b[i] + c[i]; }
  for (int j = 0; j < n; ++j) { d[j] = b[j] - c[j]; }
}
""",
    "integer_add_mul": """void kernel(int *__restrict a, int *__restrict b, int *__restrict c, int *__restrict d) {
  const int n = 32;
  for (int i = 0; i < n; ++i) { a[i] += b[i] * c[i]; }
  for (int j = 0; j < n; ++j) { d[j] = b[j] + c[j]; }
}
""",
}


def _parse(output: str) -> dict[str, str]:
    return dict(line.split(" ", 1) for line in output.splitlines() if " " in line)


def _driver(case: dict) -> str:
    """Keep the driver's declaration identical to the corpus signature.

    A volatile-qualified first parameter is a different C++ function type.  The
    generic non-volatile declaration therefore creates an unresolved overload;
    selecting the declaration from construction metadata fixes the test harness
    without modifying either source revision.
    """
    volatile = "volatile double *a" in case["original"]
    if not volatile and "volatile double *a" in case["candidate"]:
        raise ValueError("Original and candidate kernel qualifications differ")
    declaration = (
        "void kernel(volatile double*, double*, double*, double*, double*, double*, int);"
        if volatile
        else "void kernel(double*, double*, double*, double*, double*, double*, int);"
    )
    driver = DRIVER.replace(
        "void kernel(double*, double*, double*, double*, double*, double*, int);",
        declaration,
    )
    if "__restrict" in case["original"].split("{", 1)[0]:
        driver = driver.replace(
            '    std::cout << run_case(n, false, false, true, '
            '("alias_" + std::to_string(n)).c_str()) << "\\n";\n',
            "",
        )
    if case.get("provenance", {}).get("native_input") == "unit_initial_a":
        driver = driver.replace(
            "  if (alias) p[1] = p[0];",
            "  for (int i = 0; i < logical; ++i) p[0][i] = 1.0 + (i & 1);\n"
            "  if (alias) p[1] = p[0];",
        )
    return driver


def run_case(case: dict, configs) -> dict:
    record = {
        "case_id": case["case_id"],
        "family": case["family"],
        "ground_truth": case["ground_truth"],
        "restrict_contract": "__restrict" in case["original"].split("{", 1)[0],
        "executions": [],
    }
    driver = _driver(case)
    with tempfile.TemporaryDirectory(prefix="isac-v5-native-") as temporary:
        directory = Path(temporary)
        for name, compiler, flags in configs:
            revisions = {
                revision: _execute(
                    case[revision], driver, compiler, flags, directory, revision
                )
                for revision in ("original", "candidate")
            }
            errors = [result for result in revisions.values() if "error" in result]
            if errors:
                return {**record, "status": "infrastructure_error", "errors": errors}
            old = _parse_case_result(revisions["original"])
            new = _parse_case_result(revisions["candidate"])
            failed = sorted(name for name, value in old.items() if new.get(name) != value)
            failed.extend(f"missing_{name}" for name in sorted(set(old) ^ set(new)))
            record["executions"].append(
                {
                    "config": name,
                    "compiler": compiler,
                    "executed_cases": len(old),
                    "valid_input_cases": len(old) - sum(
                        name.startswith("alias_") for name in old
                    ),
                    "alias_input_cases": sum(
                        name.startswith("alias_") for name in old
                    ),
                    "mismatches": len(failed),
                    "failed_case_ids": failed,
                    "first_counterexample": {
                        "case_id": failed[0],
                        "original_output_hash": old.get(failed[0]),
                        "candidate_output_hash": new.get(failed[0]),
                    }
                    if failed and failed[0] in old
                    else None,
                }
            )
    record["status"] = (
        "mismatch"
        if any(item["mismatches"] for item in record["executions"])
        else "verified"
    )
    return record


def _parse_case_result(result: dict) -> dict[str, str]:
    # _execute intentionally returns only parsed records; keeping this helper
    # separate makes malformed/missing output an infrastructure error.
    if "records" not in result or not result["records"]:
        raise ValueError(f"Empty native execution result: {result}")
    return result["records"]


def _identity_control(source: str) -> dict:
    baseline = build_clang_provenance(source, "kernel")
    renamed_source = "\n\n" + re.sub(r"\bi\b", "k", re.sub(r"\bj\b", "m", source))
    renamed = build_clang_provenance(renamed_source, "kernel")
    before = {item["expression_id"]: item["semantic_key"] for item in baseline["effects"]}
    after = {item["expression_id"]: item["semantic_key"] for item in renamed["effects"]}
    return {
        "expression_ids_preserved": before == after,
        "baseline_expression_ids": sorted(before),
        "renamed_expression_ids": sorted(after),
        "line_shift_lines": 2,
        "induction_renaming": {"i": "k", "j": "m"},
    }


def run_simd_families() -> dict:
    families = {}
    for name, source in SIMD_FAMILY_SOURCES.items():
        families[name] = {
            "mutation": evaluate_simd_loss_mutations(source, "kernel", timeout=60),
            "identity": _identity_control(source),
        }
    duplicate_source = """void kernel(float *__restrict a, float *__restrict b, float *__restrict c) {
  const int n = 32;
  for (int i = 0; i < n; ++i) { a[i] = b[i] + c[i]; }
  for (int j = 0; j < n; ++j) { a[j] = b[j] + c[j]; }
}
"""
    duplicate = build_clang_provenance(duplicate_source, "kernel")
    duplicate_control = {
        "effects_after_ambiguity_removal": len(duplicate["effects"]),
        "unsupported": duplicate["unsupported_loops"],
        "fail_closed": not duplicate["effects"]
        and len(duplicate["unsupported_loops"]) == 2,
    }
    return {"families": families, "duplicate_control": duplicate_control}


def run_native(corpus_path: Path) -> dict:
    corpus = load_corpus(corpus_path)
    if corpus["version"] not in CONSTRUCTION_CORPUS_VERSIONS:
        raise ValueError("Native construction validation requires corpus v4 or v5")
    optimized = CONFIGS[:2]
    differential = [run_case(case, optimized) for case in corpus["cases"]]
    representatives = [
        next(case for case in corpus["cases"] if case["family"] == family)
        for family in sorted({case["family"] for case in corpus["cases"]})
    ]
    sanitizers = [run_case(case, CONFIGS[2:]) for case in representatives]
    simd = run_simd_families()
    scripts = [
        Path(__file__).read_bytes(),
        Path(__file__).with_name("hpc_native_validation.py").read_bytes(),
    ]
    report = {
        "protocol": "construction-native-gcc-clang-simd-v2-restrict-safe",
        "corpus_version": corpus["version"],
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "clang": _version("clang++"),
            "gcc": _version("g++"),
            "objdump": _version("objdump"),
            "network": "none",
        },
        "numerical_contract": "Equality of 64-bit checksums over exact array bit patterns; -ffp-contract=off; no fast-math",
        "differential": differential,
        "sanitizers": sanitizers,
        "simd_families": simd,
        "summary": {
            "cases": len(differential),
            "valid_input_executions": sum(
                execution["valid_input_cases"]
                for record in differential
                for execution in record["executions"]
            ),
            "alias_input_executions": sum(
                execution["alias_input_cases"]
                for record in differential
                for execution in record["executions"]
            ),
            "restrict_pairs": sum(record["restrict_contract"] for record in differential),
            "restrict_alias_input_executions": sum(
                execution["alias_input_cases"]
                for record in differential
                if record["restrict_contract"]
                for execution in record["executions"]
            ),
            "differential_statuses": dict(
                Counter(record["status"] for record in differential)
            ),
            "infrastructure_errors": sum(
                record["status"] == "infrastructure_error" for record in differential
            ),
            "sanitizer_cases": len(sanitizers),
            "sanitizer_infrastructure_errors": sum(
                record["status"] == "infrastructure_error" for record in sanitizers
            ),
            "simd_mutations_generated": sum(
                item["mutation"]["summary"]["generated"]
                for item in simd["families"].values()
            ),
            "simd_mutations_confirmed": sum(
                item["mutation"]["summary"]["confirmed"]
                for item in simd["families"].values()
            ),
            "simd_mutations_unknown": sum(
                item["mutation"]["summary"]["unknown"] for item in simd["families"].values()
            ),
            "identity_controls_preserved": sum(
                item["identity"]["expression_ids_preserved"]
                for item in simd["families"].values()
            ),
            "duplicate_control_fail_closed": simd["duplicate_control"]["fail_closed"],
        },
        "ground_truth_evaluation": {
            "differential": _independent_metrics(
                differential, status_key="status", rejection_status="mismatch"
            ),
        },
        "limitations": [
            "Restrict pairs never receive alias inputs; executed valid inputs are counted explicitly.",
            "Differential tests are bounded behavioral evidence, not a formal proof.",
            "Sanitizers run on one predeclared variant per family, not every variant.",
            "SIMD mutations concern emitted instructions, not speedup or runtime coverage.",
            "No timing or speedup is collected.",
        ],
    }
    report["native_validation_sha256"] = hashlib.sha256(b"".join(scripts)).hexdigest()
    report["report_sha256"] = hashlib.sha256(
        json.dumps(report, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return report


def render_markdown(report: dict) -> str:
    summary = report["summary"]
    evaluation = report["ground_truth_evaluation"]["differential"]
    lines = [
        f"# {report['corpus_version']}: native GCC/Clang and SIMD validation",
        "",
        f"Report SHA-256: `{report['report_sha256']}`",
        "",
        "| Evidence | Result |",
        "|---|---|",
        f"| 64-bit bit-state checksum differential cases | {summary['cases']} |",
        f"| Valid native input executions | {summary['valid_input_executions']} |",
        f"| Alias input executions | {summary['alias_input_executions']} |",
        f"| Restrict pairs / forbidden alias executions | {summary['restrict_pairs']} / {summary['restrict_alias_input_executions']} |",
        f"| Differential statuses | {summary['differential_statuses']} |",
        f"| Differential false verified | {evaluation['false_verified']} |",
        f"| Differential decisive accuracy | {evaluation['decisive_accuracy']:.3f} |",
        f"| Sanitizer representatives | {summary['sanitizer_cases']} |",
        f"| Sanitizer infrastructure errors | {summary['sanitizer_infrastructure_errors']} |",
        f"| SIMD loss mutations confirmed/generated | {summary['simd_mutations_confirmed']}/{summary['simd_mutations_generated']} |",
        f"| Identity controls preserved | {summary['identity_controls_preserved']}/4 |",
        f"| Duplicate ExpressionID fail-closed | {summary['duplicate_control_fail_closed']} |",
        "",
        "Correctness, emitted SIMD and speedup are separate. No timing or speedup is collected.",
        "",
        "## SIMD families",
        "",
        "| Family | Confirmed | Generated | Unknown | IDs preserved |",
        "|---|---:|---:|---:|---|",
    ]
    for name, item in report["simd_families"]["families"].items():
        mutation = item["mutation"]["summary"]
        lines.append(
            f"| `{name}` | {mutation['confirmed']} | {mutation['generated']} | {mutation['unknown']} | {item['identity']['expression_ids_preserved']} |"
        )
    lines.extend(["", "## Limitations", ""])
    lines.extend(f"- {item}" for item in report["limitations"])
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--corpus",
        type=Path,
        default=Path("eval/expression_study/construction_corpus.json"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("eval/expression_study/results_construction/native.json"),
    )
    arguments = parser.parse_args()
    report = run_native(arguments.corpus)
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    arguments.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    arguments.output.with_suffix(".md").write_text(
        render_markdown(report), encoding="utf-8"
    )
    print(json.dumps({"output": str(arguments.output), "summary": report["summary"]}))


if __name__ == "__main__":
    main()
