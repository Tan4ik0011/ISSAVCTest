"""Build the pinned diagnostic and checked-template evaluation dataset.

Run in the project's toolchain container with GCC, Clang and libclang. Existing
TSVC labels remain provisional; no compiler message is promoted to a gold cause.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import platform
import re
import shutil
import subprocess
from dataclasses import asdict
from pathlib import Path

import clang.cindex as clang

from Backend.checked_transformations import _parse, _same_file, _walk, discover_checked_plans
from Backend.compiler_report import CompilerReportEngine
from eval.polybench_vectorization_profile import _compiler_commands


ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "eval" / "checked_dataset"
KERNELS = DATASET / "kernels"
TSVC_SOURCE = ROOT / "work" / "tsvc2-source" / "src" / "tsvc.c"
TSVC_PROFILE = ROOT / "work" / "tsvc2-profile-fiveclass-20260927.json"
TSVC_FLAG_EXPERIMENT = ROOT / "eval" / "tsvc2" / "flag_sensitivity_20260928.json"
S1113_PROBE = ROOT / "eval" / "tsvc2" / "s1113_split_probe_20260928.json"
S1113_CANDIDATE = ROOT / "work" / "tsvc2-s1113-split-candidate.c"
POLYBENCH_PROFILE = ROOT / "work" / "polybench-vector-profile-20260927.json"
POLYBENCH_MANIFEST = ROOT / "eval" / "polybench" / "manifest.json"
POLYBENCH_ROOT = ROOT / "examples" / "polybench"

CPP_CASES = (
    ("alias_axpy", "train", ("alias_versioning.v1",), 2),
    ("alias_weighted", "test", ("alias_versioning.v1",), 2),
    ("branch_select", "train", ("branch_to_conditional.v1",), 2),
    ("branch_threshold", "test", ("branch_to_conditional.v1",), 2),
    ("hoist_sum", "train", ("invariant_hoist.v1",), 2),
    ("hoist_product", "test", ("invariant_hoist.v1",), 2),
    ("reject_shifted", "dev", (), 2),
    ("reject_reduction", "dev", (), 3),
    ("reject_call", "dev", (), 3),
    ("reject_transpose", "dev", (), 3),
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _relative(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _snippet(path: Path, line: int, count: int = 8) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(lines[max(0, line - 2):line - 1 + count])


def _status(remarks: list[dict[str, object]], compile_ok: bool) -> str:
    if not compile_ok:
        return "compile_failed"
    if any(item.get("kind") == "vectorized" for item in remarks):
        return "vectorized"
    if any(item.get("kind") == "not_vectorized" for item in remarks):
        return "not_vectorized"
    return "no_scoped_remark"


def _compiler_version(binary: str) -> str:
    resolved = shutil.which(binary)
    if resolved is None:
        raise RuntimeError(f"required compiler is unavailable: {binary}")
    result = subprocess.run([resolved, "--version"], capture_output=True, text=True, timeout=10)
    if result.returncode != 0:
        raise RuntimeError(f"cannot determine {binary} version")
    return result.stdout.splitlines()[0]


def _cpu_model() -> str:
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        for line in cpuinfo.read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    return platform.processor() or platform.machine()


def _tsvc_cases() -> list[dict[str, object]]:
    profile = json.loads(TSVC_PROFILE.read_text(encoding="utf-8"))
    digest = _sha(TSVC_SOURCE)
    if digest != profile["source_sha256"]:
        raise RuntimeError("TSVC source differs from the pinned compiler profile")
    by_key = {(item["function"], item["line"]): item for item in profile["cases"]}
    records = []
    with (ROOT / "eval" / "tsvc2" / "reference_sample_v1.csv").open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            if row["source_sha256"] != digest:
                raise RuntimeError(f"TSVC label has a stale source hash: {row['case_id']}")
            case = by_key.get((row["function"], int(row["line"])))
            if case is None:
                raise RuntimeError(f"TSVC loop missing from profile: {row['case_id']}")
            reports = {}
            for compiler in ("GCC", "Clang"):
                remarks = [item for item in case["compiler_remarks"] if item["compiler"] == compiler]
                reports[compiler] = {
                    "status": _status(remarks, True), "remarks": remarks,
                }
            record = {
                "case_id": row["case_id"], "track": "diagnosis_c99",
                "corpus": "TSVC2", "split": row["split"],
                "source": {"path": _relative(TSVC_SOURCE), "sha256": digest,
                           "function": row["function"], "line": int(row["line"]),
                           "snippet": _snippet(TSVC_SOURCE, int(row["line"]))},
                "compiler_evidence": reports,
                "static_labels": case["static_labels"],
                "reference": {
                    "candidate_class": row["candidate_class"],
                    "decision": row["decision"], "compiler": row["compiler"],
                    "evidence": row["evidence"], "review_note": row["review_note"],
                },
                "checked_templates": [],
            }
            if row["case_id"] == "tsvc_s1113_182":
                record["manual_research_probe"] = {
                    "status": "manual_paper_example_not_checked_template",
                    "report_path": _relative(S1113_PROBE),
                    "report_sha256": _sha(S1113_PROBE),
                    "candidate_path": _relative(S1113_CANDIDATE),
                    "candidate_sha256": _sha(S1113_CANDIDATE),
                }
            records.append(record)
    return records


def _polybench_split(path: str) -> str:
    # Frozen program groups keep loops from one kernel in the same split.
    groups = {
        "train": {
            "linear-algebra/kernels/2mm/2mm.c",
            "linear-algebra/kernels/mvt/mvt.c",
            "datamining/covariance/covariance.c",
            "stencils/heat-3d/heat-3d.c",
            "medley/deriche/deriche.c",
            "linear-algebra/solvers/gramschmidt/gramschmidt.c",
            "linear-algebra/blas/gemm/gemm.c",
        },
        "dev": {
            "datamining/correlation/correlation.c",
            "linear-algebra/solvers/durbin/durbin.c",
        },
        "test": {
            "stencils/jacobi-1d/jacobi-1d.c",
            "medley/nussinov/nussinov.c",
            "linear-algebra/solvers/ludcmp/ludcmp.c",
        },
    }
    matches = [split for split, paths in groups.items() if path in paths]
    if len(matches) != 1:
        raise RuntimeError(f"unassigned PolyBench program: {path}")
    return matches[0]


def _polybench_runs(source: Path) -> dict[str, dict[str, object]]:
    parser = CompilerReportEngine()
    result = {}
    for name, command in _compiler_commands(source, POLYBENCH_ROOT):
        completed = subprocess.run(command, capture_output=True, text=True, timeout=120)
        remarks = [asdict(item) for item in parser._parse_remarks(
            completed.stderr + "\n" + completed.stdout, name,
        )]
        result[name] = {
            "compile_ok": completed.returncode == 0,
            "error": (completed.stderr + completed.stdout)[-500:] if completed.returncode else "",
            "flags": command[1:], "remarks": remarks,
        }
    if set(result) != {"GCC", "Clang"}:
        raise RuntimeError("both GCC and Clang are required for PolyBench")
    return result


def _polybench_cases() -> list[dict[str, object]]:
    manifest = json.loads(POLYBENCH_MANIFEST.read_text(encoding="utf-8"))
    if _sha(POLYBENCH_PROFILE) != manifest["source_profile"]["sha256"]:
        raise RuntimeError("PolyBench static profile differs from the pinned manifest")
    profile = json.loads(POLYBENCH_PROFILE.read_text(encoding="utf-8"))
    by_id = {item["loop_id"]: item for item in profile["loops"]}
    cache: dict[str, dict[str, dict[str, object]]] = {}
    records = []
    for row in manifest["cases"]:
        source_info = row["source"]
        relative = str(source_info["file"])
        source = POLYBENCH_ROOT / relative
        if _sha(source) != source_info["sha256"]:
            raise RuntimeError(f"PolyBench source hash changed: {relative}")
        profile_loop = by_id.get(source_info["loop_id"])
        if profile_loop is None or profile_loop["line"] != source_info["line"]:
            raise RuntimeError(f"PolyBench profile loop mismatch: {row['id']}")
        if relative not in cache:
            cache[relative] = _polybench_runs(source)
        reports = {}
        for compiler, run in cache[relative].items():
            remarks = [item for item in run["remarks"] if item["line"] == source_info["line"]]
            reports[compiler] = {
                "status": _status(remarks, bool(run["compile_ok"])),
                "remarks": remarks, "compile_ok": run["compile_ok"],
                "error": run["error"], "flags": run["flags"],
            }
        records.append({
            "case_id": row["id"], "track": "diagnosis_c99",
            "corpus": "PolyBench/C", "split": _polybench_split(relative),
            "source": {"path": _relative(source), "sha256": source_info["sha256"],
                       "function": source_info["function"], "line": source_info["line"],
                       "snippet": _snippet(source, source_info["line"])},
            "compiler_evidence": reports,
            "static_labels": profile_loop["static_labels"],
            "reference": {"cohort": row["cohort"], "decision": row["decision"],
                          "label_quality": "planning_only"},
            "checked_templates": [],
        })
    return records


def _cpp_loop_span(source: str, line: int) -> tuple[int, int]:
    unit = _parse(source, "input.cpp")
    matches = [
        node for node in _walk(unit.cursor)
        if node.kind == clang.CursorKind.FOR_STMT
        and _same_file(node, "input.cpp") and node.extent.start.line == line
    ]
    if len(matches) != 1:
        raise RuntimeError(f"expected one C++ loop at line {line}")
    return line, matches[0].extent.end.line


def _cpp_cases() -> list[dict[str, object]]:
    engine = CompilerReportEngine(checked_benchmark_flags=True)
    records = []
    for case_id, split, expected, line in CPP_CASES:
        source = KERNELS / f"{case_id}.cpp"
        code = source.read_text(encoding="utf-8")
        found = discover_checked_plans(code)
        templates = tuple(sorted({item.template_id for item in found}))
        if templates != expected:
            raise RuntimeError(f"checked template set changed for {case_id}: {templates}")
        start, end = _cpp_loop_span(code, line)
        compiler_reports = {}
        for report in engine.analyze(code):
            scoped = [asdict(item) for item in report.remarks if start <= item.line <= end]
            compiler_reports[report.compiler] = {
                "status": _status(scoped, report.compile_ok),
                "remarks": scoped, "compile_ok": report.compile_ok,
                "error": report.compile_error, "flags": list(report.flags),
            }
        if set(compiler_reports) != {"GCC", "Clang"}:
            raise RuntimeError(f"both C++ compilers are required for {case_id}")
        records.append({
            "case_id": case_id, "track": "checked_cpp17", "corpus": "ISAC synthetic",
            "split": split,
            "source": {"path": _relative(source), "sha256": _sha(source),
                       "function": re.findall(r"\b(?:void|double)\s+(\w+)\s*\(", code)[-1],
                       "line": line,
                       "snippet": _snippet(source, line), "code": code},
            "compiler_evidence": compiler_reports,
            "static_labels": [],
            "reference": {"label_quality": "template_contract",
                          "expected_safe_templates": list(expected)},
            "checked_templates": [asdict(item) for item in found],
        })
    return records


def build() -> dict[str, object]:
    records = [*_tsvc_cases(), *_polybench_cases(), *_cpp_cases()]
    ids = [item["case_id"] for item in records]
    if len(ids) != len(set(ids)):
        raise RuntimeError("duplicate dataset case id")
    if any(set(item["compiler_evidence"]) != {"GCC", "Clang"} for item in records):
        raise RuntimeError("incomplete compiler evidence")
    return {
        "schema_version": 1,
        "purpose": "diagnosis and checked-template evaluation; provisional labels are not gold causes",
        "source_revisions": {
            "TSVC2": "badf9adb2974867ac0937718d85a44dec6dec95a",
            "PolyBench/C": "4.2.1",
        },
        "source_profiles": {
            "TSVC2": {
                "path": _relative(TSVC_PROFILE), "sha256": _sha(TSVC_PROFILE),
                "compiler_runs": json.loads(TSVC_PROFILE.read_text(encoding="utf-8"))["compiler_runs"],
            },
            "PolyBench/C": {
                "path": _relative(POLYBENCH_PROFILE),
                "sha256": _sha(POLYBENCH_PROFILE),
            },
        },
        "compiler_flag_experiment": {
            "path": _relative(TSVC_FLAG_EXPERIMENT),
            "sha256": _sha(TSVC_FLAG_EXPERIMENT),
            "role": "flag sensitivity; no source transformation or correctness claim",
        },
        "compiler_versions": {
            "GCC": _compiler_version("g++"), "Clang": _compiler_version("clang++"),
        },
        "environment": {
            "machine": platform.machine(),
            "cpu_model": _cpu_model(),
            "isa_setting": "-march=native; see each compiler's flags",
        },
        "counts": {
            "total": len(records),
            "tsvc": sum(item["corpus"] == "TSVC2" for item in records),
            "polybench": sum(item["corpus"] == "PolyBench/C" for item in records),
            "checked_cpp": sum(item["track"] == "checked_cpp17" for item in records),
        },
        "cases": records,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=DATASET / "manifest.json")
    args = parser.parse_args()
    result = build()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["counts"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
