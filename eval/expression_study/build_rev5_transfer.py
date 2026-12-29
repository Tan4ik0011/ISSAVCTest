# ruff: noqa: E501 -- embedded upstream C++ and native differential drivers
"""Freeze adapters and labels for the already selected rev5 transfer loops.

This module performs no compilation, certificate verification, native execution
or SIMD attribution. It checks byte-exact pinned extractions, applies only the
selected mechanical fission and serializes all inputs needed by the later run.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from eval.expression_study.build_hpc_corpus import _distribute

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "eval/expression_study/results_rev5_transfer"
SELECTION = RESULTS / "selection.json"
SOURCE_ROOT = ROOT / "eval/hpc_corpus/sources_rev5"
FREEZE_COMMIT = "703c07b2412f1e95cfe84e7de92ec35cc6b8c475"
PROTOCOL = "isac-rev5-fresh-transfer-corpus-v1"
VERSION = "isac-rev5-fresh-transfer-v1"
TARGET_PAIRS = 8

DRIVER_COMMON = r"""
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>
static uint64_t mix(uint64_t left, uint64_t right) {
  return (left ^ right) * UINT64_C(1099511628211);
}
template <typename T> static uint64_t exact_bits(const T& value) {
  uint64_t bits = 0;
  static_assert(sizeof(T) <= sizeof(bits), "unexpected scalar size");
  std::memcpy(&bits, &value, sizeof(T));
  return bits;
}
template <typename T>
static void hash_cells(uint64_t& hash, const T* values, std::size_t count) {
  for (std::size_t index = 0; index < count; ++index)
    hash = mix(hash, exact_bits(values[index]));
}
static int input_value(int slot, int index) {
  return (index * 37 + slot * 61 + 19) % 257 - 128;
}
"""

MINIMD_DRIVER = DRIVER_COMMON + r"""
void kernel(int, int*, int*, int*, int*, int*);
static std::string run_case(int n, bool alias_flags_any, const std::string& name) {
  const std::size_t allocated = static_cast<std::size_t>(4 * n + 4);
  std::vector<int> any(allocated), flagx(allocated), flagy(allocated);
  std::vector<int> flagz(allocated), flags(allocated);
  std::vector<int*> slots{any.data(), flagx.data(), flagy.data(), flagz.data(), flags.data()};
  for (int slot = 0; slot < 5; ++slot)
    for (std::size_t index = 0; index < allocated; ++index)
      slots[slot][index] = input_value(slot, static_cast<int>(index));
  if (n == 2) {
    any[1] = 11;
    flagx[0] = 99;
  }
  int* flags_pointer = alias_flags_any ? any.data() : flags.data();
  kernel(n, any.data(), flagx.data(), flagy.data(), flagz.data(), flags_pointer);
  uint64_t hash = UINT64_C(1469598103934665603);
  hash_cells(hash, any.data(), static_cast<std::size_t>(n));
  hash_cells(hash, flagx.data(), static_cast<std::size_t>(n));
  hash_cells(hash, flagy.data(), static_cast<std::size_t>(n));
  hash_cells(hash, flagz.data(), static_cast<std::size_t>(n));
  hash_cells(hash, flags_pointer, static_cast<std::size_t>(4 * n));
  const int observable = n > 1 ? flags_pointer[4] : -1;
  std::ostringstream output;
  output << name << " " << std::hex << std::setw(16) << std::setfill('0') << hash
         << ";obs=" << std::dec << observable;
  return output.str();
}
int main() {
  for (int n : {0, 1, 2, 3, 7, 8, 31, 32, 33, 1024})
    std::cout << run_case(n, false, "size_" + std::to_string(n)) << "\n";
  std::cout << run_case(2, true, "alias_flags_any_2") << "\n";
  return 0;
}
"""

MINITRI_DRIVER = DRIVER_COMMON + r"""
void kernel(int, int*, int*, int*, int*, int*, int*);
static std::string run_case(int n, int alias_mode, const std::string& name) {
  const std::size_t allocated = static_cast<std::size_t>(n + 4);
  std::vector<int> nnz(allocated), cols(allocated), vals(allocated);
  std::vector<int> tmp_nnz(allocated), tmp_cols(allocated), tmp_vals(allocated);
  std::vector<int> overlap(static_cast<std::size_t>(2 * n + 4));
  std::vector<int*> slots{nnz.data(), cols.data(), vals.data(),
                          tmp_nnz.data(), tmp_cols.data(), tmp_vals.data(), overlap.data()};
  for (int slot = 0; slot < 7; ++slot)
    for (std::size_t index = 0; index < (slot == 6 ? overlap.size() : allocated); ++index)
      slots[slot][index] = input_value(slot, static_cast<int>(index));
  int* nnz_pointer = nnz.data();
  int* cols_pointer = cols.data();
  int* vals_pointer = vals.data();
  int* tmp_nnz_pointer = tmp_nnz.data();
  int* tmp_cols_pointer = tmp_cols.data();
  int* tmp_vals_pointer = tmp_vals.data();
  if (alias_mode == 1) tmp_nnz_pointer = nnz_pointer;
  if (alias_mode == 2) tmp_cols_pointer = cols_pointer;
  if (alias_mode == 3) tmp_vals_pointer = vals_pointer;
  if (alias_mode == 4) tmp_nnz_pointer = tmp_cols_pointer;
  if (alias_mode == 5) tmp_nnz_pointer = cols_pointer;
  if (alias_mode == 6) tmp_cols_pointer = nnz_pointer;
  if (alias_mode == 7) {
    tmp_nnz_pointer = overlap.data();
    cols_pointer = overlap.data() + 1;
    if (n == 2) {
      overlap[1] = 11;
      nnz[1] = 77;
    }
  }
  kernel(n, nnz_pointer, cols_pointer, vals_pointer,
         tmp_nnz_pointer, tmp_cols_pointer, tmp_vals_pointer);
  uint64_t hash = UINT64_C(1469598103934665603);
  hash_cells(hash, nnz_pointer, static_cast<std::size_t>(n));
  hash_cells(hash, cols_pointer, static_cast<std::size_t>(n));
  hash_cells(hash, vals_pointer, static_cast<std::size_t>(n));
  hash_cells(hash, tmp_nnz_pointer, static_cast<std::size_t>(n));
  hash_cells(hash, tmp_cols_pointer, static_cast<std::size_t>(n));
  hash_cells(hash, tmp_vals_pointer, static_cast<std::size_t>(n));
  const int observable = n > 0 ? tmp_cols_pointer[0] : -1;
  std::ostringstream output;
  output << name << " " << std::hex << std::setw(16) << std::setfill('0') << hash
         << ";obs=" << std::dec << observable;
  return output.str();
}
int main() {
  for (int n : {0, 1, 2, 3, 7, 8, 31, 32, 33, 1024})
    std::cout << run_case(n, 0, "size_" + std::to_string(n)) << "\n";
  for (int mode = 1; mode <= 6; ++mode)
    for (int n : {2, 8, 33})
      std::cout << run_case(n, mode, "alias_" + std::to_string(mode) + "_" + std::to_string(n)) << "\n";
  std::cout << run_case(2, 7, "shifted_tmpNNZ1_cols0_2") << "\n";
  return 0;
}
"""

BABEL_DRIVER = DRIVER_COMMON + r"""
using Scalar = @SCALAR@;
void kernel(@INDEX_TYPE@, Scalar*, Scalar*, Scalar*, Scalar, Scalar, Scalar);
static std::string run_case(std::size_t n, bool alias_b_c, const std::string& name) {
  std::vector<Scalar> a(n + 1), b(n + 1), c(n + 1);
  for (std::size_t index = 0; index < n + 1; ++index) {
    a[index] = static_cast<Scalar>(input_value(0, static_cast<int>(index))) / 7;
    b[index] = static_cast<Scalar>(input_value(1, static_cast<int>(index))) / 7;
    c[index] = static_cast<Scalar>(input_value(2, static_cast<int>(index))) / 7;
  }
  Scalar* c_pointer = alias_b_c ? b.data() : c.data();
  kernel(@CALL_SIZE@, a.data(), b.data(), c_pointer,
         static_cast<Scalar>(1.25), static_cast<Scalar>(-2.5), static_cast<Scalar>(3.75));
  uint64_t hash = UINT64_C(1469598103934665603);
  hash_cells(hash, a.data(), n);
  hash_cells(hash, b.data(), n);
  hash_cells(hash, c_pointer, n);
  const uint64_t observed_b = n ? exact_bits(b[0]) : 0;
  const uint64_t observed_c = n ? exact_bits(c_pointer[0]) : 0;
  std::ostringstream output;
  output << name << " " << std::hex << std::setw(16) << std::setfill('0') << hash
         << ";b=" << observed_b << ";c=" << observed_c;
  return output.str();
}
int main() {
  for (std::size_t n : {0, 1, 2, 3, 7, 8, 31, 32, 33, 1024})
    std::cout << run_case(n, false, "size_" + std::to_string(n)) << "\n";
  for (std::size_t n : {1, 8, 33})
    std::cout << run_case(n, true, "alias_b_c_" + std::to_string(n)) << "\n";
  return 0;
}
"""

SPECS = {
    ("miniMD", "target/comm.cpp", 340): {
        "case_id": "miniMD_setup_pbc_flags_even_odd_fission",
        "prelude": "",
        "signature": "int nswap, int* pbc_any, int* pbc_flagx, int* pbc_flagy, int* pbc_flagz, int* pbc_flags",
        "header": "for(int iswap = 0; iswap < nswap; iswap++)",
        "label": "non_equivalent",
        "rationale": "With pbc_flags==pbc_any, n=2, pbc_any[1]=11 and pbc_flagx[0]=99, the original writes 99 through pbc_flags[1] before reading pbc_any[1], so pbc_flags[4]=99. The even/odd candidate reads the old value 11 in its first pass, so pbc_flags[4]=11.",
        "adaptation": "The byte-exact selected loop is wrapped in a free kernel with the five upstream int pointer types and nswap. No restrict, different index arithmetic or changed statement order is introduced.",
        "real_contract": "Upstream separately allocates pbc_flags and the four source arrays, but the isolated function signature carries no non-alias contract.",
        "input_contract": "0<=n; all source arrays expose n int cells and pbc_flags exposes 4*n writable int cells; 4*n and all byte offsets are representable. Ordinary C++ aliasing, including pbc_flags==pbc_any, remains allowed.",
        "aliases": [{"kind": "exact", "relation": "pbc_flags==pbc_any", "sizes": [2]}],
        "driver": MINIMD_DRIVER,
        "license": "LGPL-3.0-or-later (upstream source notice and target/LICENSE)",
        "license_path": "target/LICENSE",
        "element_types": "int* for all five arrays",
    },
    ("miniTri", "miniTri/linearAlgebra/HPX3/CSRMatrix.cc", 878): {
        "case_id": "miniTri_permute_three_copies_even_odd_fission",
        "prelude": "",
        "signature": "int m, int* nnzInRow, int* cols, int* vals, int* tmpNNZ, int* tmpCols, int* tmpVals",
        "header": "for(int rownum=0; rownum<m; rownum++)",
        "label": "non_equivalent",
        "rationale": "All six adapted arrays have their upstream int element type and no restrict contract. For n=2 let tmpNNZ=overlap and cols=overlap+1, so tmpNNZ[1] aliases cols[0]. With initial cols[0]=11 and nnzInRow[1]=77, the original stores 11 into tmpCols[0] before tmpNNZ[1] changes cols[0]; the candidate performs the latter write in its first pass and stores 77 into tmpCols[0] in the second.",
        "adaptation": "The selected loop remains byte-exact. boost::shared_array<int> and std::vector<int> element accesses are represented by their common int* access semantics; all six upstream element types are int, not double.",
        "real_contract": "The upstream temporary vectors and matrix arrays are ordinarily distinct objects. The isolated raw-pointer signature does not prove disjointness or exclude shifted overlaps.",
        "input_contract": "0<=m; every logical array exposes m readable/writable int cells as appropriate. Exact and shifted same-type aliases within valid allocated int objects are allowed; no cross-type aliasing is required for the counterexample.",
        "aliases": [
            {"kind": "exact", "relation": "tmpNNZ==nnzInRow", "sizes": [2, 8, 33]},
            {"kind": "exact", "relation": "tmpCols==cols", "sizes": [2, 8, 33]},
            {"kind": "exact", "relation": "tmpVals==vals", "sizes": [2, 8, 33]},
            {"kind": "exact", "relation": "tmpNNZ==tmpCols", "sizes": [2, 8, 33]},
            {"kind": "exact", "relation": "tmpNNZ==cols", "sizes": [2, 8, 33]},
            {"kind": "exact", "relation": "tmpCols==nnzInRow", "sizes": [2, 8, 33]},
            {"kind": "shifted", "relation": "tmpNNZ+1==cols", "sizes": [2]},
        ],
        "driver": MINITRI_DRIVER,
        "license": "BSD-3-Clause-like Sandia notice in LICENSE",
        "license_path": "LICENSE",
        "element_types": "int* for all six arrays (upstream boost/shared vector elements are int)",
    },
    ("BabelStream", "src/futhark/FutharkStream.cpp", 68): {
        "case_id": "BabelStream_Futhark_float_init_arrays_even_odd_fission",
        "prelude": "",
        "signature": "int array_size, float* a, float* b, float* c, float initA, float initB, float initC",
        "header": "for (int i = 0; i < array_size; i++)",
        "label": "non_equivalent",
        "rationale": "With b==c, n=1 and initB!=initC, each original iteration ends with initC, whereas the candidate executes the complete c pass before the b pass and ends with initB. The selected occurrence is the float specialization, so the adapter preserves float rather than silently substituting double.",
        "adaptation": "Only the selected float-specialized loop is extracted byte-exactly into a free kernel with the same scalar and pointer types. No SYCL/Futhark runtime is needed to test this host loop.",
        "real_contract": "The upstream float specialization allocates three separate arrays. The free-function interface itself does not encode that allocation fact as restrict.",
        "input_contract": "0<=array_size; a, b and c each expose array_size float cells; initializers are finite native test values but the source label covers all defined float values and permitted aliases.",
        "aliases": [{"kind": "exact", "relation": "b==c", "sizes": [1, 8, 33]}],
        "driver": BABEL_DRIVER.replace("@SCALAR@", "float").replace("@INDEX_TYPE@", "int").replace("@CALL_SIZE@", "static_cast<int>(n)"),
        "license": "BabelStream custom redistribution/publication license in LICENSE",
        "license_path": "LICENSE",
        "element_types": "float (selected lines 68-72 are FutharkStream<float>::init_arrays)",
    },
    ("BabelStream", "src/sycl2020-usm/SYCLStream2020.cpp", 196): {
        "case_id": "BabelStream_SYCL2020_double_init_arrays_even_odd_fission",
        "prelude": "#include <cstddef>\nusing std::size_t;\n",
        "signature": "std::size_t array_size, double* a, double* b, double* c, double initA, double initB, double initC",
        "header": "for (size_t i = 0; i < array_size; i++)",
        "label": "non_equivalent",
        "rationale": "With b==c, n=1 and initB!=initC, each original iteration ends with initC, whereas the candidate executes the complete c pass before the b pass and ends with initB. The adapter concretizes the upstream template as double and retains size_t.",
        "adaptation": "The byte-exact PAGEFAULT host loop is wrapped in a free kernel with T=double and std::size_t. No device queue or SYCL runtime is part of this isolated correctness experiment.",
        "real_contract": "The upstream PAGEFAULT branch uses separate allocations for a, b and c. The adapted function does not add that fact as restrict.",
        "input_contract": "array_size is a nonnegative std::size_t; a, b and c each expose array_size double cells; initializers are finite native test values but the source label covers all defined double values and permitted aliases.",
        "aliases": [{"kind": "exact", "relation": "b==c", "sizes": [1, 8, 33]}],
        "driver": BABEL_DRIVER.replace("@SCALAR@", "double").replace("@INDEX_TYPE@", "std::size_t").replace("@CALL_SIZE@", "n"),
        "license": "BabelStream custom redistribution/publication license in LICENSE",
        "license_path": "LICENSE",
        "element_types": "double in the adapter; upstream loop is templated and retains size_t induction",
    },
}


def digest(payload: str | bytes) -> str:
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def build_corpus() -> dict:
    selection = json.loads(SELECTION.read_text(encoding="utf-8"))
    if selection["protocol"] != "isac-rev5-fresh-source-selection-v1":
        raise ValueError("Unexpected rev5 selection protocol")
    if selection["selection_payload_sha256"] != "284e9dfcd5e518078a8239c3a3f80df09045f0707cf1cecf61d7e3d2b66f7202":
        raise ValueError("Selection payload differs from the frozen rev5 inventory")
    cases = []
    for selected in selection["selected"]:
        key = (selected["project"], selected["path"], selected["start_line"])
        if key not in SPECS:
            raise ValueError(f"No frozen adapter/label for selected loop: {key}")
        spec = SPECS[key]
        metadata = selection["projects"][selected["project"]]
        snapshot = SOURCE_ROOT / selected["project"] / metadata["commit"]
        source_path = snapshot / selected["path"]
        payload = source_path.read_bytes()
        extracted = payload[selected["start_byte"] : selected["end_byte"]].decode("utf-8")
        if extracted != selected["loop"] or digest(extracted) != selected["loop_sha256"]:
            raise ValueError(f"Selected loop is not a byte-exact pinned extraction: {key}")
        original = (
            spec["prelude"]
            + "void kernel("
            + spec["signature"]
            + ") {\n"
            + extracted
            + "\n}\n"
        )
        candidate, transformation = _distribute(
            original, spec["header"], selected["mechanical_groups"]
        )
        license_path = snapshot / spec["license_path"]
        cases.append(
            {
                "case_id": spec["case_id"],
                "project": selected["project"],
                "role": "fresh_transfer",
                "original": original,
                "candidate": candidate,
                "ground_truth": {
                    "label": spec["label"],
                    "rationale": spec["rationale"],
                    "method": "source_semantics_review_after_selection_before_any_execution",
                    "human_annotation": False,
                    "selection_frozen_before_review": True,
                },
                "valid_input_contract": spec["input_contract"],
                "real_program_alias_contract": spec["real_contract"],
                "provenance": {
                    "repository": metadata["repository"],
                    "commit": metadata["commit"],
                    "project": selected["project"],
                    "path": selected["path"],
                    "snapshot_path": source_path.relative_to(ROOT).as_posix(),
                    "snapshot_sha256": digest(payload),
                    "license": spec["license"],
                    "license_path": license_path.relative_to(ROOT).as_posix(),
                    "license_sha256": digest(license_path.read_bytes()),
                    "function": selected["function"],
                    "start_line": selected["start_line"],
                    "end_line": selected["end_line"],
                    "start_byte": selected["start_byte"],
                    "end_byte": selected["end_byte"],
                    "loop_sha256": selected["loop_sha256"],
                    "selection_rank_sha256": selected["selection_rank_sha256"],
                    "upstream_loop_byte_exact": True,
                    "upstream_element_types": spec["element_types"],
                    "adaptation": spec["adaptation"],
                    "transformation": transformation,
                    "adapter_prelude": spec["prelude"],
                    "adapter_signature": spec["signature"],
                    "adapter_sha256": digest(spec["prelude"] + spec["signature"]),
                    "native_driver": spec["driver"],
                    "native_driver_sha256": digest(spec["driver"]),
                    "alias_profiles": spec["aliases"],
                    "native_sizes": [0, 1, 2, 3, 7, 8, 31, 32, 33, 1024],
                    "native_comparison": "Exact bitwise array hashes plus explicit observable values; no timing.",
                    "compile_contract": "C++17; no fast-math, FMA contraction or restrict added.",
                },
            }
        )
    projects = {
        name: {key: value for key, value in item.items() if key != "all_eligible"}
        for name, item in selection["projects"].items()
    }
    corpus = {
        "version": VERSION,
        "protocol": PROTOCOL,
        "role": "fresh_transfer",
        "freeze_commit": FREEZE_COMMIT,
        "target_pairs": TARGET_PAIRS,
        "selection_sha256": digest(SELECTION.read_bytes()),
        "selection_payload_sha256": selection["selection_payload_sha256"],
        "selection_runner_sha256": selection["runner_sha256"],
        "projects": projects,
        "selected_case_count": len(cases),
        "selection_shortfall": TARGET_PAIRS - len(cases),
        "labels_and_adapters_frozen_before_execution": True,
        "certificate_or_native_executed_during_build": False,
        "labeling": {
            "human_annotation": False,
            "method": "source_semantics_review_after_selection_before_any_execution",
            "selection_frozen_before_source_review": True,
        },
        "runner_sha256": digest(Path(__file__).read_bytes()),
        "cases": cases,
    }
    corpus["corpus_payload_sha256"] = digest(canonical(corpus))
    return corpus


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=RESULTS / "corpus.json")
    arguments = parser.parse_args()
    corpus = build_corpus()
    arguments.output.write_text(
        json.dumps(corpus, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "output": str(arguments.output),
                "cases": len(corpus["cases"]),
                "shortfall": corpus["selection_shortfall"],
                "certificate_or_native_executed": False,
                "corpus_payload_sha256": corpus["corpus_payload_sha256"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
