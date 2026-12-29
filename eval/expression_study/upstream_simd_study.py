# ruff: noqa: E501 -- embedded C++ and generated Markdown tables
"""Rev4 upstream TSVC s319 correctness and ExpressionID/SIMD experiment.

Two explicit memory models are compiled from the same byte-exact upstream inner
loop: the previous pointer adapter and separate 32-byte-aligned global arrays.
Correctness, emitted SIMD and speedup are separate.  The bounded correctness
rule applies only under the recorded pairwise-disjoint/exact-FP contract.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from collections import Counter
from pathlib import Path

from Backend.verification.certificate_verifier import verify_certificate
from Backend.verification.expression_provenance import (
    attribution_from_dict,
    build_clang_provenance,
    emitted_simd_transitions,
)
from Backend.verification.fission_certificate import certify_fission
from eval.expression_study.build_hpc_corpus import (
    _distribute,
    _extract,
    _matching_brace,
    _source_record,
)
from eval.expression_study.hpc_native_validation import CONFIGS, _execute, _version

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "eval/hpc_corpus/sources/manifest.json"
FUNCTION_MARKER = "real_t s319(struct args_t * func_args)"
LOOP_HEADER = "for (int i = 0; i < LEN_1D; i++) {"
GROUPS = [[0, 2], [1, 3]]
PROTOCOL = "upstream-tsvc-s319-fission-correctness-simd-v3"

PRELUDE = """// Identical minimal compile shim for the pinned upstream TSVC s319 inner loop.
using real_t = float;
real_t *a, *b, *c, *d, *e;
real_t tsvc_observed_scalar;
#define LEN_1D 32000
real_t s319() {
    real_t sum;
    sum = 0.;
"""
ALIGNED_PRELUDE = PRELUDE.replace(
    "real_t *a, *b, *c, *d, *e;\n"
    "real_t tsvc_observed_scalar;\n"
    "#define LEN_1D 32000",
    "#define LEN_1D 32000\n"
    "alignas(32) real_t a[LEN_1D], b[LEN_1D], c[LEN_1D], d[LEN_1D], e[LEN_1D];\n"
    "real_t tsvc_observed_scalar;",
)
POSTLUDE = """    tsvc_observed_scalar = sum;
    return sum;
}
"""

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

static uint64_t mix(uint64_t left, uint64_t right) {
  return (left ^ right) * UINT64_C(1099511628211);
}
static real_t input_value(int slot, int index) {
  return static_cast<real_t>(((index * 37 + slot * 61 + 19) % 257 - 128)) / 7.0f;
}
static std::string run_case(bool special, bool misaligned, const std::string& name) {
  const int logical = LEN_1D;
  std::vector<std::vector<real_t>> storage(5);
  for (int slot = 0; slot < 5; ++slot) {
    storage[slot].resize(static_cast<size_t>(logical) + 2, 0.0f);
    real_t* data = storage[slot].data() + (misaligned ? 1 : 0);
    for (int index = 0; index < logical; ++index) data[index] = input_value(slot, index);
    if (special) {
      data[0] = std::numeric_limits<real_t>::quiet_NaN();
      data[1] = std::numeric_limits<real_t>::infinity();
      data[2] = -0.0f;
    }
  }
  a = storage[0].data() + (misaligned ? 1 : 0);
  b = storage[1].data() + (misaligned ? 1 : 0);
  c = storage[2].data() + (misaligned ? 1 : 0);
  d = storage[3].data() + (misaligned ? 1 : 0);
  e = storage[4].data() + (misaligned ? 1 : 0);
  const real_t returned = s319();
  uint64_t hash = UINT64_C(1469598103934665603);
  real_t* arrays[] = {a, b, c, d, e};
  for (real_t* array : arrays) for (int index = 0; index < logical; ++index) {
    uint32_t bits; std::memcpy(&bits, &array[index], sizeof(bits)); hash = mix(hash, bits);
  }
  for (real_t value : {returned, tsvc_observed_scalar}) {
    uint32_t bits; std::memcpy(&bits, &value, sizeof(bits)); hash = mix(hash, bits);
  }
  std::ostringstream output;
  output << name << " " << std::hex << std::setw(16) << std::setfill('0') << hash;
  return output.str();
}
int main() {
  std::cout << run_case(false, false, "ordinary") << "\n";
  std::cout << run_case(true, false, "special_nan_inf_signed_zero") << "\n";
  std::cout << run_case(false, true, "misaligned") << "\n";
  return 0;
}
"""


BOUND_DRIVER = r"""
#include <iostream>
#include <vector>
int main() {
  std::vector<real_t> av(32000, 0.0f), bv(32000, 0.0f), cv(32000, 0.0f);
  std::vector<real_t> dv(32000, 0.0f), ev(32000, 0.0f);
  a = av.data(); b = bv.data(); c = cv.data(); d = dv.data(); e = ev.data();
  c[0] = 1.0f;
  const real_t result = s319();
  std::cout << "sum " << result << "\n";
  std::cout << "observed " << tsvc_observed_scalar << "\n";
  return 0;
}
"""


def _aligned_driver() -> str:
    old = """  a = storage[0].data() + (misaligned ? 1 : 0);
  b = storage[1].data() + (misaligned ? 1 : 0);
  c = storage[2].data() + (misaligned ? 1 : 0);
  d = storage[3].data() + (misaligned ? 1 : 0);
  e = storage[4].data() + (misaligned ? 1 : 0);
  const real_t returned = s319();
  uint64_t hash = UINT64_C(1469598103934665603);
  real_t* arrays[] = {a, b, c, d, e};
"""
    new = """  real_t* arrays[] = {a, b, c, d, e};
  for (int slot = 0; slot < 5; ++slot) {
    real_t* data = storage[slot].data() + (misaligned ? 1 : 0);
    for (int index = 0; index < logical; ++index) arrays[slot][index] = data[index];
  }
  const real_t returned = s319();
  uint64_t hash = UINT64_C(1469598103934665603);
"""
    if old not in DRIVER:
        raise RuntimeError("Aligned driver source block changed")
    return DRIVER.replace(old, new)


def _digest(payload: str | bytes) -> str:
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def prepare_case(memory_model: str = "pointer_adapter") -> dict:
    if memory_model not in {"pointer_adapter", "aligned_arrays"}:
        raise ValueError(f"Unknown memory model: {memory_model}")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    source = _source_record(manifest, "TSVC_2", "src/tsvc.c")
    snapshot = (ROOT / source["path"]).read_text(encoding="utf-8")
    upstream, start, end = _extract(snapshot, FUNCTION_MARKER)
    loop_start = upstream.index(LOOP_HEADER)
    opening = upstream.index("{", loop_start + len(LOOP_HEADER) - 1)
    closing = _matching_brace(upstream, opening)
    inner_loop = upstream[loop_start : closing + 1]
    prelude = ALIGNED_PRELUDE if memory_model == "aligned_arrays" else PRELUDE
    original = prelude + inner_loop + "\n" + POSTLUDE
    candidate, transformation = _distribute(original, LOOP_HEADER, GROUPS)
    return {
        "case_id": f"TSVC_2_s319_{memory_model}",
        "memory_model": memory_model,
        "source": {
            **source,
            "upstream_function_sha256": _digest(upstream),
            "upstream_function_start_byte": len(snapshot[:start].encode("utf-8")),
            "upstream_function_end_byte": len(snapshot[:end].encode("utf-8")),
            "upstream_function_start_line": snapshot.count("\n", 0, start) + 1,
            "upstream_function_end_line": snapshot.count("\n", 0, end) + 1,
            "inner_loop_sha256": _digest(inner_loop),
            "inner_loop_byte_exact": inner_loop in upstream,
        },
        "upstream_function": upstream,
        "original": original,
        "candidate": candidate,
        "transformation": transformation,
        "correctness_contract": {
            "kind": "pairwise_disjoint_array_reduction_fission",
            "arrays": ["a", "b", "c", "d", "e"],
            "exact_fp": True,
            "fp_contract": "off",
            "label": "equivalent_under_pairwise_disjoint_arrays",
            "precondition": "a, b, c, d and e designate pairwise-disjoint arrays of at least LEN_1D=32000 floats",
            "reason": "Both reduction loops retain a[0],b[0],a[1],b[1],... FP order; array updates precede all corresponding reads.",
            "alias_claim": "none",
        },
    }


def run_native(case: dict, driver: str) -> dict:
    records = []
    import tempfile

    with tempfile.TemporaryDirectory(prefix="isac-upstream-s319-rev4-") as temporary:
        directory = Path(temporary)
        for config, compiler, flags in CONFIGS:
            revisions = {
                revision: _execute(
                    case[revision], driver, compiler, flags, directory, revision
                )
                for revision in ("original", "candidate")
            }
            errors = [result for result in revisions.values() if "error" in result]
            if errors:
                records.append(
                    {
                        "config": config,
                        "status": "infrastructure_error",
                        "errors": errors,
                    }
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
            records.append(
                {
                    "config": config,
                    "compiler": compiler,
                    "flags": list(flags),
                    "status": "mismatch" if failed else "verified",
                    "valid_input_cases": len(original),
                    "mismatches": len(failed),
                    "failed_case_ids": failed,
                    "first_counterexample": {
                        "case_id": failed[0],
                        "original_output_hash": original.get(failed[0]),
                        "candidate_output_hash": candidate.get(failed[0]),
                    }
                    if failed and failed[0] in original
                    else None,
                }
            )
    return {
        "records": records,
        "summary": {
            "configurations": len(records),
            "valid_input_executions": sum(
                item.get("valid_input_cases", 0) for item in records
            ),
            "statuses": dict(Counter(item["status"] for item in records)),
            "mismatches": sum(item.get("mismatches", 0) for item in records),
            "infrastructure_errors": sum(
                item["status"] == "infrastructure_error" for item in records
            ),
        },
        "comparison": "64-bit hashes of exact array/scalar bit patterns",
        "limitations": [
            "Bounded differential evidence, not a general C++ equivalence proof.",
            "Only pairwise-disjoint arrays are valid inputs; aliases are outside contract.",
            "Hash equality is reported as bit-state checksum equality, not cell-by-cell proof.",
            "No runtime-path or speedup measurement is collected.",
        ],
    }


def run_effective_bound_regression(output: Path) -> dict:
    """Development regression: data-dependent and changed macro bounds fail closed."""
    base = prepare_case("pointer_adapter")
    data_original = base["original"].replace(
        "#define LEN_1D 32000", "#define LEN_1D 32000 * (a[0] == 0)"
    )
    data_candidate = base["candidate"].replace(
        "#define LEN_1D 32000", "#define LEN_1D 32000 * (a[0] == 0)"
    )
    redefined = (
        "#define LEN_1D 32000\n#undef LEN_1D\n"
        "#define LEN_1D (32000 * (a[0] == 0))"
    )
    redefined_original = base["original"].replace("#define LEN_1D 32000", redefined)
    redefined_candidate = base["candidate"].replace("#define LEN_1D 32000", redefined)
    changed_candidate = base["candidate"].replace(
        "#define LEN_1D 32000", "#define LEN_1D 31999"
    )
    second_pass_candidate = base["candidate"].replace(
        "}\nfor (int i = 0; i < LEN_1D; i++) {\n  sum += a[i];",
        "}\n#undef LEN_1D\n#define LEN_1D 31999\n"
        "for (int i = 0; i < LEN_1D; i++) {\n  sum += a[i];",
    )
    assert second_pass_candidate != base["candidate"]
    variants = {
        "same_data_dependent_bound": (data_original, data_candidate),
        "undef_redefine_data_dependent_bound": (
            redefined_original,
            redefined_candidate,
        ),
        "candidate_changed_bound": (base["original"], changed_candidate),
        "second_pass_changed_bound": (base["original"], second_pass_candidate),
    }
    decisions = {}
    for name, (original, candidate) in variants.items():
        certificate = certify_fission(
            original,
            candidate,
            contract=base["correctness_contract"],
            function="s319",
        )
        decisions[name] = {
            "producer_status": certificate["status"],
            "producer_reason": certificate["reason"],
            "independent_verification": verify_certificate(
                certificate, original, candidate
            ),
        }
    native_dir = output / "development_bound_regression"
    native_dir.mkdir(parents=True, exist_ok=True)
    (native_dir / "original.cpp").write_text(redefined_original, encoding="utf-8", newline="\n")
    (native_dir / "candidate.cpp").write_text(redefined_candidate, encoding="utf-8", newline="\n")
    (native_dir / "driver.cpp").write_text(BOUND_DRIVER, encoding="utf-8", newline="\n")
    executions = []
    observed = {}
    for config, compiler, flags in CONFIGS[:2]:
        revisions = {
            revision: _execute(
                source, BOUND_DRIVER, compiler, flags, native_dir, revision
            )
            for revision, source in (
                ("original", redefined_original), ("candidate", redefined_candidate)
            )
        }
        errors = [result for result in revisions.values() if "error" in result]
        if errors:
            executions.append({"config": config, "status": "infrastructure_error", "errors": errors})
            continue
        original_records = revisions["original"]["records"]
        candidate_records = revisions["candidate"]["records"]
        observed[config] = {
            "original_sum": original_records.get("sum"),
            "candidate_sum": candidate_records.get("sum"),
        }
        executions.append({
            "config": config,
            "compiler": compiler,
            "flags": list(flags),
            "status": "completed",
            "original": original_records,
            "candidate": candidate_records,
        })
    native_two_vs_zero = bool(observed) and all(
        item["original_sum"] == "2" and item["candidate_sum"] == "0"
        for item in observed.values()
    )
    return {
        "role": "development_regression_not_external_holdout",
        "input": "five pairwise-disjoint zero arrays except c[0]=1; initially a[0]=0",
        "decisions": decisions,
        "native": {
            "comparison": "decimal returned and observed scalar values, not hashes",
            "executions": executions,
            "observed": observed,
            "two_vs_zero_observed": native_two_vs_zero,
            "infrastructure_errors": sum(
                item["status"] == "infrastructure_error" for item in executions
            ),
        },
    }


def _run_variant(memory_model: str, output: Path) -> dict:
    case = prepare_case(memory_model)
    driver = _aligned_driver() if memory_model == "aligned_arrays" else DRIVER
    provenance = {}
    for revision in ("original", "candidate"):
        artifacts = output / memory_model / revision
        provenance[revision] = build_clang_provenance(
            case[revision], "s319", artifacts=artifacts
        )
        (artifacts / "native_driver.cpp").write_text(driver, encoding="utf-8", newline="\n")
        (artifacts / "native_combined.cpp").write_text(
            case[revision] + "\n#undef min\n" + driver,
            encoding="utf-8",
            newline="\n",
        )
    upstream_path = output / memory_model / "upstream_s319.c"
    upstream_path.write_text(case["upstream_function"], encoding="utf-8", newline="\n")
    certificate = certify_fission(
        case["original"],
        case["candidate"],
        contract=case["correctness_contract"],
        before_provenance=provenance["original"],
        after_provenance=provenance["candidate"],
        function="s319",
    )
    independent = verify_certificate(certificate, case["original"], case["candidate"])
    native = run_native(case, driver)
    strict = certificate.get("simd_evidence", {}).get("transitions", {})
    strict_gained = [
        item
        for item in strict.values()
        if item.get("transition") == "gained"
        and item.get("before", {}).get("status") == "resolved"
        and item.get("after", {}).get("status") == "resolved"
    ]
    candidate_ir = Path(provenance["candidate"]["artifacts"]["llvm_ir"]).read_text(
        encoding="utf-8"
    )
    emitted = emitted_simd_transitions(
        [attribution_from_dict(item) for item in provenance["original"]["attributions"]],
        [attribution_from_dict(item) for item in provenance["candidate"]["attributions"]],
        after_llvm_ir=candidate_ir,
        function="s319",
    )
    emitted_gained = [item for item in emitted.values() if item["transition"] == "gained"]
    correctness = (
        certificate["status"] == "verified"
        and independent["valid"]
        and independent["replayed"]
        and independent["status"] == "verified"
    )
    return {
        "case": case,
        "provenance": provenance,
        "certificate": certificate,
        "independent_verification": independent,
        "native": native,
        "emitted_simd_evidence": {
            "transitions": emitted,
            "scope": "CFG-bound emitted vector path; no runtime-path or speedup claim",
        },
        "summary": {
            "independently_replayed_correctness_verified": correctness,
            "fission_induced_emitted_simd_confirmed": bool(emitted_gained),
            "strict_simd_gain_confirmed": bool(strict_gained),
            "gained_expression_count": len(emitted_gained),
            "strict_gained_expression_count": len(strict_gained),
            "gained_destinations": sorted(item["destination"] for item in emitted_gained),
            "strict_gained_destinations": sorted(
                item["destination"] for item in strict_gained
            ),
            "certificate_status": certificate["status"],
            "native_mismatches": native["summary"]["mismatches"],
            "native_infrastructure_errors": native["summary"]["infrastructure_errors"],
            "correctness_and_simd_same_pair": correctness
            and bool(emitted_gained or strict_gained),
            "speedup_measured": False,
        },
    }


def _markdown(report: dict) -> str:
    lines = [
        "# Rev4: TSVC_2 s319 — correctness и ExpressionID/SIMD",
        "",
        f"Протокол: `{report['protocol']}`",
        "Корректность доказывается только при попарно непересекающихся массивах и exact-FP/no-FMA.",
        "Native differential сравнивает 64-битные контрольные суммы битового состояния; это отдельный bounded test.",
        "",
        "| Memory model | Correctness producer | Independent replay | Native mismatches | Destination | Strict SIMD | Emitted SIMD | Scalar fallback | Packed ELF |",
        "|---|---|---|---:|---|---|---|---|---|",
    ]
    for name, variant in report["variants"].items():
        certificate = variant["certificate"]
        replay = variant["independent_verification"]
        strict = certificate.get("simd_evidence", {}).get("transitions", {})
        emitted = variant["emitted_simd_evidence"]["transitions"]
        for binding in certificate.get("expression_bindings", []):
            expression_id = binding["original_expression_id"]
            strict_item = strict.get(expression_id, {})
            emitted_item = emitted.get(expression_id, {})
            packed = "<br>".join(
                item["text"] for item in emitted_item.get("packed_machine_instructions", [])
            ) or "<br>".join(
                item["text"]
                for item in strict_item.get("after", {}).get("machine_instructions", [])
                if item.get("vectorized")
            )
            fallback = emitted_item.get("scalar_fallback_preserved")
            if fallback is None:
                fallback = any(
                    not item.get("vectorized", True)
                    for item in strict_item.get("after", {}).get("machine_instructions", [])
                )
            lines.append(
                f"| {name} | {certificate['status']} | {replay['status']} "
                f"(replayed={replay['replayed']}) | "
                f"{variant['native']['summary']['mismatches']} | "
                f"`{binding['destination']}` / `{expression_id}` | "
                f"{strict_item.get('transition', 'unknown')} | "
                f"{emitted_item.get('transition', 'unknown')} | {fallback} | `{packed}` |"
            )
    lines.extend(
        [
            "",
            f"Главный критерий correctness + SIMD на одной паре: **{str(report['summary']['external_correctness_and_simd_same_pair']).lower()}**.",
            f"Выбранный вариант: `{report['summary']['selected_variant']}`; роль: development-пример, не transfer hold-out.",
            "",
            "## Регрессия фактической границы",
            "",
            f"Нативно наблюдено 2 против 0: **{str(report['effective_bound_regression']['native']['two_vs_zero_observed']).lower()}**; наблюдения: `{report['effective_bound_regression']['native']['observed']}`.",
            "",
            "| Случай | Producer | Independent replay |",
            "|---|---|---|",
            *[
                f"| `{name}` | {item['producer_status']} | {item['independent_verification']['status']} (replayed={item['independent_verification']['replayed']}) |"
                for name, item in report["effective_bound_regression"]["decisions"].items()
            ],
            "",
            "Измерение ускорения не проводилось. Emitted SIMD не означает выполнение векторного пути на каждом входе.",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    output = arguments.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    variants = {
        name: _run_variant(name, output) for name in ("pointer_adapter", "aligned_arrays")
    }
    selected = next(
        (
            name
            for name, variant in variants.items()
            if variant["summary"]["correctness_and_simd_same_pair"]
        ),
        None,
    )
    report = {
        "protocol": PROTOCOL,
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "clang": _version("clang++"),
            "gcc": _version("g++"),
            "objdump": _version("objdump"),
            "network": "none",
        },
        "study_script_sha256": _digest(Path(__file__).read_bytes()),
        "s319_role": "development_example_used_to_design_the_bounded_rule_not_transfer_holdout",
        "effective_bound_regression": run_effective_bound_regression(output),
        "variants": variants,
        "summary": {
            "external_correctness_and_simd_same_pair": selected is not None,
            "selected_variant": selected,
            "native_mismatches": sum(
                item["native"]["summary"]["mismatches"] for item in variants.values()
            ),
            "native_infrastructure_errors": sum(
                item["native"]["summary"]["infrastructure_errors"]
                for item in variants.values()
            ),
            "speedup_measured": False,
        },
    }
    canonical = json.dumps(report, sort_keys=True, separators=(",", ":"))
    report["report_sha256"] = _digest(canonical)
    (output / "study.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (output / "study.md").write_text(_markdown(report), encoding="utf-8", newline="\n")
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
