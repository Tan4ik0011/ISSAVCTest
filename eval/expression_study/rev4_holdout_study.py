# ruff: noqa: E501 -- embedded upstream C++, native driver and Markdown tables
"""Rev4 post-freeze execution for the complete deterministic two-project sample.

Run ``--build-only`` first. It writes selection provenance, transformation,
labels, valid inputs and native adapters without invoking certifier/native/SIMD.
The execution mode refuses to run unless that exact corpus is already present.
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
from Backend.verification.expression_provenance import (
    attribution_from_dict,
    build_clang_provenance,
    emitted_simd_transitions,
)
from Backend.verification.fission_certificate import certify_fission
from eval.expression_study.build_hpc_corpus import _distribute
from eval.expression_study.hpc_native_validation import CONFIGS, _execute, _version

ROOT = Path(__file__).resolve().parents[2]
SELECTION = ROOT / "eval/expression_study/results_rev4_holdout/selection.json"
PROTOCOL = "isac-rev4-miniAero-miniAMR-execution-v1"
VERSION = "isac-rev4-unseen-corpus-v1"
FREEZE_COMMIT = "da684f31d196321b6073b46566903226e6ca51a1"
LOOP_HEADER = "for(int i=0; i<num_procs_; ++i){"
GROUPS = [[0], [1]]

PRELUDE = """// Minimal compile shim; the selected upstream loop remains byte-exact.
int num_procs_;
int *recvCount, *sendCount;
void kernel(int* observed) {
  int total_recvCount=0;
  int total_sendCount=0;
"""
POSTLUDE = """  observed[0] = total_recvCount;
  observed[1] = total_sendCount;
}
"""

DRIVER = r"""
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>
void kernel(int*);
static uint64_t mix(uint64_t left, uint64_t right) {
  return (left ^ right) * UINT64_C(1099511628211);
}
static std::string run_case(int n, bool alias, const std::string& name) {
  std::vector<int> recv_storage(static_cast<size_t>(n));
  std::vector<int> send_storage(static_cast<size_t>(n));
  for (int slot = 0; slot < 2; ++slot) {
    auto& storage = slot == 0 ? recv_storage : send_storage;
    for (int index = 0; index < n; ++index)
      storage[static_cast<size_t>(index)] = (index * 37 + slot * 61 + 19) % 65;
  }
  recvCount = recv_storage.data();
  sendCount = alias ? recv_storage.data() : send_storage.data();
  num_procs_ = n;
  int observed[2] = {-1, -1};
  kernel(observed);
  uint64_t hash = UINT64_C(1469598103934665603);
  for (int slot = 0; slot < 2; ++slot) {
    const auto& storage = slot == 0 ? recv_storage : send_storage;
    for (int value : storage) hash = mix(hash, static_cast<uint32_t>(value));
  }
  for (int value : observed) hash = mix(hash, static_cast<uint32_t>(value));
  std::ostringstream output;
  output << name << " " << observed[0] << "," << observed[1] << ";"
         << std::hex << std::setw(16) << std::setfill('0') << hash;
  return output.str();
}
int main() {
  for (int n : {0, 1, 2, 3, 7, 8, 31, 32, 33, 1024})
    std::cout << run_case(n, false, "size_" + std::to_string(n)) << "\n";
  for (int n : {8, 33})
    std::cout << run_case(n, true, "adapter_alias_" + std::to_string(n)) << "\n";
  return 0;
}
"""


def digest(payload: str | bytes) -> str:
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def canonical(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def build_corpus() -> dict:
    selection = json.loads(SELECTION.read_text(encoding="utf-8"))
    if selection["protocol"] != "isac-rev4-miniAero-miniAMR-selection-v1":
        raise ValueError("Unexpected rev4 selection protocol")
    if (
        selection["runner_sha256"]
        != "278de9b8f49273d62dea49f2cf3382646d8b41800b0bbc9723ac1c6e14e702dd"
    ):
        raise ValueError("Selection runner differs from the rev4 freeze")
    cases = []
    for selected in selection["selected"]:
        if selected["project"] != "miniAero":
            raise ValueError("Unexpected selected project")
        metadata = selection["projects"][selected["project"]]
        snapshot = (
            ROOT / "eval/hpc_corpus/sources_rev4" / selected["project"] / metadata["commit"]
        )
        source_path = snapshot / selected["path"]
        payload = source_path.read_bytes()
        extracted = payload[selected["start_byte"] : selected["end_byte"]].decode("utf-8")
        if extracted != selected["loop"] or digest(extracted) != selected["loop_sha256"]:
            raise ValueError("Selected loop is not a byte-exact pinned extraction")
        original = PRELUDE + extracted + "\n" + POSTLUDE
        candidate, transformation = _distribute(original, LOOP_HEADER, GROUPS)
        cases.append(
            {
                "case_id": "miniAero_setupCommunication_independent_integer_reductions",
                "project": selected["project"],
                "original": original,
                "candidate": candidate,
                "ground_truth": {
                    "label": "equivalent",
                    "rationale": (
                        "The two scalar accumulators are independent. Each reduction retains "
                        "its original iteration order and both arrays are read-only, so fission "
                        "preserves both sums for every defined input, including read-only aliases."
                    ),
                    "method": "source_semantics_review_after_selection_before_any_execution",
                    "human_annotation": False,
                },
                "valid_input_contract": {
                    "num_procs": "0 <= n <= 1024 in native tests; any nonnegative n in the source contract",
                    "arrays": "recvCount/sendCount have at least n readable int cells",
                    "overflow": "both partial and final signed-int sums must be representable",
                    "observable": "total_recvCount and total_sendCount; input arrays remain unchanged",
                },
                "real_program_alias_contract": (
                    "Upstream sendCount and recvCount are distinct std::vector<int> objects; "
                    "counts are nonnegative and their totals size subsequent vectors."
                ),
                "adapter_alias_contract": (
                    "The adapter additionally tests recvCount==sendCount as a read-only alias; "
                    "no stronger restrict assumption is introduced and shifted overlaps are untested."
                ),
                "alias_profiles": [[0, 1]],
                "provenance": {
                    "repository": metadata["repository"],
                    "commit": metadata["commit"],
                    "project": selected["project"],
                    "path": selected["path"],
                    "snapshot_path": source_path.relative_to(ROOT).as_posix(),
                    "snapshot_sha256": digest(payload),
                    "license": "BSD-3-Clause-like Sandia notice in kokkos/LICENSE",
                    "license_path": (snapshot / "kokkos/LICENSE")
                    .relative_to(ROOT)
                    .as_posix(),
                    "license_sha256": digest((snapshot / "kokkos/LICENSE").read_bytes()),
                    "function": selected["function"],
                    "start_line": selected["start_line"],
                    "end_line": selected["end_line"],
                    "start_byte": selected["start_byte"],
                    "end_byte": selected["end_byte"],
                    "loop_sha256": selected["loop_sha256"],
                    "selection_rank_sha256": selected["selection_rank_sha256"],
                    "upstream_loop_byte_exact": True,
                    "transformation": transformation,
                    "adapter": PRELUDE + POSTLUDE,
                    "adapter_sha256": digest(PRELUDE + POSTLUDE),
                    "native_driver": DRIVER,
                    "native_driver_sha256": digest(DRIVER),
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
        "freeze_commit": FREEZE_COMMIT,
        "selection_sha256": digest(SELECTION.read_bytes()),
        "selection_payload_sha256": selection["selection_payload_sha256"],
        "projects": projects,
        "selected_case_count": len(cases),
        "labels_and_adapters_frozen_before_execution": True,
        "certificate_or_native_executed_during_build": False,
        "runner_sha256": digest(Path(__file__).read_bytes()),
        "cases": cases,
    }
    corpus["corpus_payload_sha256"] = digest(canonical(corpus))
    return corpus


def run_native(case: dict) -> dict:
    records = []
    # Keep link outputs away from the provenance directories named original/candidate.
    with tempfile.TemporaryDirectory(prefix="isac-rev4-holdout-") as temporary:
        native_root = Path(temporary)
        for config_index, (config, compiler, flags) in enumerate(CONFIGS):
            directory = native_root / str(config_index)
            directory.mkdir()
            revisions = {
                revision: _execute(
                    case[revision], DRIVER, compiler, flags, directory, revision
                )
                for revision in ("original", "candidate")
            }
            errors = [result for result in revisions.values() if "error" in result]
            if errors:
                records.append(
                    {"config": config, "status": "infrastructure_error", "errors": errors}
                )
                continue
            original = revisions["original"]["records"]
            candidate = revisions["candidate"]["records"]
            failed = sorted(
                name for name, value in original.items() if candidate.get(name) != value
            )
            failed.extend(
                f"missing_{name}" for name in sorted(set(original) ^ set(candidate))
            )
            ordinary_failed = [
                name for name in failed if not name.startswith("adapter_alias_")
            ]
            alias_failed = [name for name in failed if name.startswith("adapter_alias_")]
            records.append(
                {
                    "config": config,
                    "compiler": compiler,
                    "flags": list(flags),
                    "status": "mismatch" if failed else "verified",
                    "ordinary_cases": sum(
                        not name.startswith("adapter_alias_") for name in original
                    ),
                    "adapter_alias_cases": sum(
                        name.startswith("adapter_alias_") for name in original
                    ),
                    "ordinary_mismatches": len(ordinary_failed),
                    "adapter_alias_mismatches": len(alias_failed),
                    "failed_case_ids": failed,
                    "original_outputs": original,
                    "candidate_outputs": candidate,
                    "first_counterexample": {
                        "case_id": failed[0],
                        "original_output": original.get(failed[0]),
                        "candidate_output": candidate.get(failed[0]),
                        "input": "deterministic values in frozen DRIVER; n is encoded in case_id",
                    }
                    if failed
                    else None,
                }
            )
    return {
        "records": records,
        "summary": {
            "configurations": len(records),
            "ordinary_executions": sum(item.get("ordinary_cases", 0) for item in records),
            "adapter_alias_executions": sum(
                item.get("adapter_alias_cases", 0) for item in records
            ),
            "ordinary_mismatches": sum(
                item.get("ordinary_mismatches", 0) for item in records
            ),
            "adapter_alias_mismatches": sum(
                item.get("adapter_alias_mismatches", 0) for item in records
            ),
            "infrastructure_errors": sum(
                item["status"] == "infrastructure_error" for item in records
            ),
        },
        "comparison": "decimal total sums plus 64-bit checksum of exact int array/scalar state",
    }


def execute_case(case: dict, output: Path) -> dict:
    provenance = {}
    for revision in ("original", "candidate"):
        artifacts = output / case["case_id"] / revision
        artifacts.mkdir(parents=True, exist_ok=True)
        (artifacts / "native_driver.cpp").write_text(DRIVER, encoding="utf-8", newline="\n")
        (artifacts / "native_combined.cpp").write_text(
            case[revision] + "\n#undef min\n" + DRIVER, encoding="utf-8", newline="\n"
        )
        provenance[revision] = build_clang_provenance(
            case[revision], "kernel", artifacts=artifacts
        )
    certificate = certify_fission(
        case["original"],
        case["candidate"],
        before_provenance=provenance["original"],
        after_provenance=provenance["candidate"],
        function="kernel",
    )
    independent = verify_certificate(certificate, case["original"], case["candidate"])
    native = run_native(case)
    candidate_ir_path = provenance["candidate"].get("artifacts", {}).get("llvm_ir")
    if candidate_ir_path and Path(candidate_ir_path).is_file():
        candidate_ir = Path(candidate_ir_path).read_text(encoding="utf-8")
        emitted = emitted_simd_transitions(
            [
                attribution_from_dict(item)
                for item in provenance["original"].get("attributions", [])
            ],
            [
                attribution_from_dict(item)
                for item in provenance["candidate"].get("attributions", [])
            ],
            after_llvm_ir=candidate_ir,
            function="kernel",
        )
    else:
        emitted = {}
    strict = certificate.get("simd_evidence", {}).get("transitions", {})
    replayed_verified = bool(
        independent["valid"]
        and independent["replayed"]
        and independent["status"] == "verified"
    )
    strict_gain = any(item.get("transition") == "gained" for item in strict.values())
    emitted_gain = any(item.get("transition") == "gained" for item in emitted.values())
    return {
        "case_id": case["case_id"],
        "ground_truth": case["ground_truth"],
        "provenance": provenance,
        "certificate": certificate,
        "independent_verification": independent,
        "native": native,
        "strict_simd": strict,
        "emitted_simd": emitted,
        "summary": {
            "producer_status": certificate["status"],
            "independent_status": independent["status"],
            "independent_replayed": independent["replayed"],
            "independently_replayed_verified": replayed_verified,
            "strict_simd_gain": strict_gain,
            "emitted_simd_gain": emitted_gain,
            "verified_and_traced_simd_same_pair": replayed_verified
            and (strict_gain or emitted_gain),
            "native_ordinary_mismatches": native["summary"]["ordinary_mismatches"],
            "native_adapter_alias_mismatches": native["summary"][
                "adapter_alias_mismatches"
            ],
            "native_infrastructure_errors": native["summary"]["infrastructure_errors"],
        },
    }


def markdown(report: dict) -> str:
    summary = report["summary"]
    lines = [
        "# Rev4: post-freeze hold-out miniAero + miniAMR",
        "",
        f"Freeze: `{report['freeze_commit']}`; protocol: `{report['protocol']}`.",
        f"Selected: **{summary['selected_cases']}**; miniAero shortfall **{report['projects']['miniAero']['shortfall']}**, miniAMR shortfall **{report['projects']['miniAMR']['shortfall']}**.",
        f"Producer: {summary['producer_statuses']}; independently replayed decisive: **{summary['independently_replayed_decisive']}**; verified+SIMD: **{summary['verified_and_traced_simd_pairs']}**.",
        f"Native ordinary/alias mismatches: **{summary['native_ordinary_mismatches']} / {summary['native_adapter_alias_mismatches']}**; infrastructure errors **{summary['native_infrastructure_errors']}**.",
        "",
        "| Project / loop | Expected | Producer | Independent replay | Ordinary mismatch | Alias mismatch | Strict SIMD | Emitted SIMD |",
        "|---|---|---|---|---:|---:|---|---|",
    ]
    for item in report["cases"]:
        strict = Counter(
            value.get("transition", "unknown") for value in item["strict_simd"].values()
        )
        emitted = Counter(
            value.get("transition", "unknown") for value in item["emitted_simd"].values()
        )
        lines.append(
            f"| `{item['case_id']}` | {item['ground_truth']['label']} | {item['summary']['producer_status']} "
            f"| {item['summary']['independent_status']} (replayed={item['summary']['independent_replayed']}) "
            f"| {item['summary']['native_ordinary_mismatches']} | {item['summary']['native_adapter_alias_mismatches']} "
            f"| {dict(strict) or 'no ExpressionID'} | {dict(emitted) or 'no ExpressionID'} |"
        )
    lines.extend(
        [
            "",
            "## Ограничения",
            "",
            "- Один выбранный loop из двух проектов; отбор зафиксирован до просмотра функций, shortfall не восполнялся вручную.",
            "- Source label — single-agent semantics review до выполнения, не независимая человеческая разметка.",
            "- Native differential — bounded evidence на определённых входах, не общее формальное доказательство.",
            "- Strict SIMD и emitted vector path со scalar fallback разделены; speedup не измерялся.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--build-only", action="store_true")
    arguments = parser.parse_args()
    output = arguments.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    corpus = build_corpus()
    corpus_path = output / "corpus.json"
    serialized = json.dumps(corpus, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if arguments.build_only:
        corpus_path.write_text(serialized, encoding="utf-8", newline="\n")
        print(
            json.dumps(
                {
                    "corpus": str(corpus_path),
                    "cases": len(corpus["cases"]),
                    "executed": False,
                },
                indent=2,
            )
        )
        return
    if not corpus_path.is_file() or corpus_path.read_text(encoding="utf-8") != serialized:
        raise RuntimeError("Run --build-only and freeze labels/adapters before execution")
    results = [execute_case(case, output) for case in corpus["cases"]]
    report = {
        "protocol": PROTOCOL,
        "version": VERSION,
        "freeze_commit": FREEZE_COMMIT,
        "runner_sha256": digest(Path(__file__).read_bytes()),
        "selection_sha256": corpus["selection_sha256"],
        "corpus_payload_sha256": corpus["corpus_payload_sha256"],
        "projects": corpus["projects"],
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "clang": _version("clang++"),
            "gcc": _version("g++"),
            "objdump": _version("objdump"),
            "network": "none",
        },
        "cases": results,
        "summary": {
            "selected_cases": len(results),
            "producer_statuses": dict(
                Counter(item["summary"]["producer_status"] for item in results)
            ),
            "independent_statuses": dict(
                Counter(item["summary"]["independent_status"] for item in results)
            ),
            "independently_replayed_decisive": sum(
                item["independent_verification"]["replayed"]
                and item["independent_verification"]["status"] in {"verified", "rejected"}
                for item in results
            ),
            "independently_replayed_verified": sum(
                item["summary"]["independently_replayed_verified"] for item in results
            ),
            "verified_and_traced_simd_pairs": sum(
                item["summary"]["verified_and_traced_simd_same_pair"] for item in results
            ),
            "native_ordinary_mismatches": sum(
                item["summary"]["native_ordinary_mismatches"] for item in results
            ),
            "native_adapter_alias_mismatches": sum(
                item["summary"]["native_adapter_alias_mismatches"] for item in results
            ),
            "native_infrastructure_errors": sum(
                item["summary"]["native_infrastructure_errors"] for item in results
            ),
            "speedup_measured": False,
        },
    }
    report["report_payload_sha256"] = digest(canonical(report))
    (output / "study.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (output / "study.md").write_text(markdown(report), encoding="utf-8", newline="\n")
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
