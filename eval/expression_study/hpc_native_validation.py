"""Native execution for the adapted compile context of upstream corpus v3.

The extracted functions remain unchanged.  A uniform six-array C adapter is
compiled separately for each revision and driven by deterministic exact-bit
boundary/alias tests.  No timing data is collected.
"""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from Backend.verification.experiment_matrix import (
    HPC_CORPUS_VERSION,
    load_corpus,
    run_matrix,
)
from Backend.verification.simd_mutation_testing import evaluate_simd_loss_mutations
from eval.expression_study.build_hpc_corpus import materialize_native_source
from eval.expression_study.native_validation import (
    OPTIMIZED_FLAGS,
    SANITIZER_COMMON,
    SIMD_MUTATION_SOURCE,
    _independent_metrics,
    _version,
)

DRIVER = r"""
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <limits>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

void kernel(double*, double*, double*, double*, double*, double*, int);

static uint64_t mix(uint64_t left, uint64_t right) {
  return (left ^ right) * UINT64_C(1099511628211);
}

static double input_value(int slot, int index) {
  const int raw = (index * 37 + slot * 61 + 19) % 257 - 128;
  return static_cast<double>(raw) / 7.0;
}

static std::string run_case(
    int n, int multiplier, int minimum_size, bool special, bool misaligned,
    const std::vector<std::pair<int, int>>& aliases, const std::string& name) {
  const int logical = std::max(minimum_size, n * multiplier);
  std::vector<std::vector<double>> storage(6);
  std::vector<double*> pointers(6, nullptr);
  for (int slot = 0; slot < 6; ++slot) {
    storage[slot].resize(static_cast<size_t>(logical) + 4, 0.0);
    double* data = storage[slot].data() + (misaligned ? 1 : 0);
    pointers[slot] = data;
    for (int index = 0; index < logical; ++index) {
      data[index] = input_value(slot, index);
    }
    if (special && logical > 0) data[0] = std::numeric_limits<double>::quiet_NaN();
    if (special && logical > 1) data[1] = std::numeric_limits<double>::infinity();
    if (special && logical > 2) data[2] = -0.0;
  }
  for (const auto& alias : aliases) pointers[alias.first] = pointers[alias.second];
  kernel(pointers[0], pointers[1], pointers[2], pointers[3], pointers[4], pointers[5], n);

  uint64_t hash = UINT64_C(1469598103934665603);
  for (int slot = 0; slot < 6; ++slot) {
    for (int index = 0; index < logical; ++index) {
      uint64_t bits = 0;
      std::memcpy(&bits, &pointers[slot][index], sizeof(bits));
      hash = mix(hash, bits);
    }
  }
  std::ostringstream output;
  output << name << " " << std::hex << std::setw(16) << std::setfill('0') << hash;
  return output.str();
}

int main() {
  const int sizes[] = {0, 1, 2, 3, 4, 7, 8, 31, 32, 33, 1024};
  for (int n : sizes) {
    std::cout << run_case(n, @MULTIPLIER@, @MINIMUM@, false, false, {},
                          "size_" + std::to_string(n)) << "\n";
  }
  for (int n : {8, 33}) {
    std::cout << run_case(n, @MULTIPLIER@, @MINIMUM@, true, false, {},
                          "special_" + std::to_string(n)) << "\n";
  }
  std::cout << run_case(32, @MULTIPLIER@, @MINIMUM@, false, true, {},
                        "misaligned_32") << "\n";
  @ALIASES@
  return 0;
}
"""

CONFIGS = (
    ("Clang -O3 exact-FP", "clang++", OPTIMIZED_FLAGS),
    ("GCC -O3 exact-FP", "g++", OPTIMIZED_FLAGS),
    (
        "ASan",
        "clang++",
        (
            *SANITIZER_COMMON,
            "-fsanitize=address",
            "-fno-omit-frame-pointer",
            "-fno-pie",
            "-no-pie",
        ),
    ),
    (
        "UBSan",
        "clang++",
        (*SANITIZER_COMMON, "-fsanitize=undefined", "-fno-sanitize-recover=all"),
    ),
)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _driver(case: dict) -> str:
    provenance = case["provenance"]
    aliases = []
    for profile_index, profile in enumerate(provenance.get("alias_profiles", [])):
        left, right = profile
        pairs = "{" + f"{{{left}, {right}}}" + "}"
        for n in (8, 32):
            aliases.append(
                "std::cout << run_case("
                f"{n}, @MULTIPLIER@, @MINIMUM@, false, false, {pairs}, "
                f'"alias_{profile_index}_{n}") << "\\n";'
            )
    driver = DRIVER.replace("@ALIASES@", "\n  ".join(aliases))
    return driver.replace(
        "@MULTIPLIER@", str(provenance.get("size_multiplier", 1))
    ).replace("@MINIMUM@", str(provenance.get("minimum_logical_size", 0)))


def _parse_output(output: str) -> dict[str, str]:
    records = {}
    for line in output.splitlines():
        name, separator, value = line.strip().partition(" ")
        if separator and name and value:
            records[name] = value
    return records


def _execute(
    source: str,
    driver: str,
    compiler: str,
    flags: tuple[str, ...],
    directory: Path,
    revision: str,
) -> dict:
    source_path = directory / f"{revision}.cpp"
    source_path.write_text(source + "\n#undef min\n" + driver, encoding="utf-8")
    executable = directory / revision
    completed = subprocess.run(
        [
            compiler,
            *flags,
            "-Wno-unknown-pragmas",
            str(source_path),
            "-o",
            str(executable),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=90,
    )
    if completed.returncode:
        return {
            "revision": revision,
            "error": "compilation_failed",
            "diagnostics": (completed.stderr or completed.stdout)[-8000:],
        }
    completed = subprocess.run(
        [str(executable)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if completed.returncode:
        return {
            "revision": revision,
            "error": "execution_failed",
            "returncode": completed.returncode,
            "diagnostics": (completed.stderr or completed.stdout)[-8000:],
        }
    return {"revision": revision, "records": _parse_output(completed.stdout)}


def run_hpc_differential_case(case: dict) -> dict:
    record = {
        "case_id": case["case_id"],
        "family": case["family"],
        "ground_truth": case["ground_truth"],
        "native_source_sha256": {
            revision: _digest(materialize_native_source(case, revision))
            for revision in ("original", "candidate")
        },
        "adapter_sha256": _digest(case["provenance"]["native_adapter"]),
        "alias_profiles": case["provenance"].get("alias_profiles", []),
        "executions": [],
    }
    driver = _driver(case)
    with tempfile.TemporaryDirectory(prefix="isac-hpc-v3-") as temporary:
        directory = Path(temporary)
        for config, compiler, flags in CONFIGS:
            revisions = {
                revision: _execute(
                    materialize_native_source(case, revision),
                    driver,
                    compiler,
                    flags,
                    directory,
                    revision,
                )
                for revision in ("original", "candidate")
            }
            errors = [result for result in revisions.values() if "error" in result]
            if errors:
                record["status"] = "infrastructure_error"
                record["error"] = errors
                return record
            original = revisions["original"]["records"]
            candidate = revisions["candidate"]["records"]
            failed = sorted(
                name
                for name, value in original.items()
                if candidate.get(name) != value
            )
            missing = sorted(set(candidate) ^ set(original))
            failed.extend(f"missing_{name}" for name in missing)
            record["executions"].append(
                {
                    "config": config,
                    "valid": not failed,
                    "executed_cases": len(original),
                    "mismatches": len(failed),
                    "failed_case_ids": failed,
                    "first_counterexample": (
                        {
                            "case_id": failed[0],
                            "original_output_hash": original.get(failed[0]),
                            "candidate_output_hash": candidate.get(failed[0]),
                        }
                        if failed and failed[0] in original
                        else None
                    ),
                }
            )
    record["status"] = (
        "mismatch"
        if any(item["mismatches"] for item in record["executions"])
        else "verified"
    )
    record["boundary_case_count"] = max(
        (item["executed_cases"] for item in record["executions"]), default=0
    )
    return record


def run_hpc_native_validation(
    corpus_path: str | Path,
    *,
    matrix_runner=run_matrix,
    mutation_runner=evaluate_simd_loss_mutations,
    differential_runner=run_hpc_differential_case,
) -> tuple[dict, dict]:
    corpus_path = Path(corpus_path)
    corpus = load_corpus(corpus_path)
    if corpus["version"] != HPC_CORPUS_VERSION:
        raise ValueError("The adapted native runner requires corpus v3")
    matrix = matrix_runner(corpus_path, native=True)
    differential = [differential_runner(case) for case in corpus["cases"]]
    mutation = mutation_runner(SIMD_MUTATION_SOURCE, "kernel", timeout=60)
    certificates = {record["case_id"]: record for record in matrix["records"]}
    for record in differential:
        certificate = certificates[record["case_id"]]["certificate"]
        record["certificate_status"] = certificate["status"]
        record["simd_evidence_status"] = certificate["simd_evidence"]["status"]
    statuses = Counter(record["status"] for record in differential)
    transitions = Counter(
        item["transition"]
        for record in matrix["records"]
        for item in record["certificate"]["simd_evidence"].get("transitions", {}).values()
    )
    native_scripts = [
        Path(__file__).read_bytes(),
        Path(__file__).with_name("native_validation.py").read_bytes(),
    ]
    report = {
        "protocol": "fission-expression-native-validation-v1",
        "corpus_version": corpus["version"],
        "corpus_sha256": matrix["corpus_sha256"],
        "matrix_report_sha256": matrix["report_sha256"],
        "native_validation_sha256": hashlib.sha256(b"".join(native_scripts)).hexdigest(),
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "clang": _version("clang++"),
            "objdump": _version("objdump"),
            "isolated_container_required": True,
            "network": "none",
        },
        "numerical_contract": {
            "policy": (
                "equality of 64-bit checksums over exact six-array bit patterns "
                "through the common v3 adapter"
            ),
            "optimized_flags": list(OPTIMIZED_FLAGS),
            "sanitizer_common_flags": list(SANITIZER_COMMON),
            "scope": (
                "Boundary sizes, misalignment, special values and declared alias profiles; "
                "bounded differential evidence, not a formal proof"
            ),
        },
        "differential": differential,
        "simd_mutation": mutation,
        "summary": {
            "cases": len(differential),
            "differential_statuses": dict(statuses),
            "infrastructure_errors": statuses["infrastructure_error"],
            "certificate_verified_differential_mismatch": sum(
                record["certificate_status"] == "verified"
                and record["status"] == "mismatch"
                for record in differential
            ),
            "matrix_simd_transitions": dict(transitions),
            "resolved_fixed_simd_expressions": sum(
                item.get("status") == "resolved" and item.get("vectorized") is True
                for item in mutation["baseline"].get("attributions", [])
            ),
            "confirmed_simd_loss_mutations": mutation["summary"]["confirmed"],
        },
        "limitations": [
            "Seven upstream pairs from three projects are a targeted case study, not a "
            "statistically representative HPC corpus.",
            "Source labels are single-agent semantics review, not human annotation.",
            "Certificate decisions are narrow source-schedule proofs or counterexamples, "
            "not a general C++ equivalence procedure.",
            "Differential testing covers bounded inputs and declared aliases, not a "
            "formal proof.",
            "Compile shims and adapters are explicit shared execution context; originals "
            "remain byte-exact upstream extractions.",
            "Mixed vector-body/scalar-epilogue provenance remains unknown by design.",
            "Timing and speedup are not collected; no performance claim is made.",
        ],
    }
    report["ground_truth_evaluation"] = {}
    for scope, records in (("all", differential), ("blinded", differential)):
        report["ground_truth_evaluation"][scope] = {
            "certificate": _independent_metrics(
                records, status_key="certificate_status", rejection_status="rejected"
            ),
            "differential": _independent_metrics(
                records, status_key="status", rejection_status="mismatch"
            ),
        }
    canonical = json.dumps(report, sort_keys=True, separators=(",", ":"))
    report["report_sha256"] = hashlib.sha256(canonical.encode()).hexdigest()
    return report, matrix
