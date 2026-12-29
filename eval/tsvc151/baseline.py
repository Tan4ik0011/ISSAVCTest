"""Fresh, resumable strict compiler inventory of the pinned TSVC2 codelets.

Compilation is separate from optional source-versus-source harness checks. Neither
compiler remarks nor packed instructions establish correctness or measured gain.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from Backend.atomic_json import write_json
from Backend.benchmarker import BenchmarkEngine, CompilerConfig
from Backend.candidate_patch import function_contract
from Backend.generated_runner import FLAGS, compiler_evidence
from Backend.generated_tsvc import run_tsvc_job, verification_cases
from Backend.tsvc_context import ROOT, catalog, contract, source_case

VERSION = "tsvc2_fresh_baseline_v1"
CODE_FILES = (
    "eval/tsvc151/baseline.py", "Backend/generated_runner.py",
    "Backend/generated_tsvc.py", "Backend/benchmarker.py", "Backend/compiler_report.py",
    "Backend/egunov_compiler_cost.py", "Backend/tsvc_context.py",
    "Backend/candidate_patch.py",
    "Backend/analyzer.py", "Backend/input_snapshot.py", "Backend/tsvc_storage.py",
    "Backend/vector_verification_matrix.py", "Backend/atomic_json.py",
)


def _digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _code_hashes() -> dict[str, str]:
    return {name: _file_sha(ROOT / name) for name in CODE_FILES}


def _engine() -> BenchmarkEngine:
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002)
    engine.configs = tuple(CompilerConfig(name, executable, FLAGS)
                           for name, executable in (("GCC -O3", "g++"),
                                                    ("Clang -O3", "clang++")))
    engine.sanitizer_flags = tuple(
        (name, tuple(flag for flag in flags
                     if not flag.startswith(("-march=", "-fopenmp")))
         + ("-mavx2", "-ffp-contract=off"))
        for name, flags in engine.sanitizer_flags
    )
    return engine


def runtime_identity(engine: BenchmarkEngine) -> dict[str, Any]:
    """Record stable hardware fields and the actual compiler executables/versions."""
    compilers = {}
    with tempfile.TemporaryDirectory(prefix="tsvc-baseline-identity-") as folder:
        directory = Path(folder)
        if os.name == "posix" and engine.sandbox_uid is not None:
            os.chown(directory, engine.sandbox_uid, engine.sandbox_gid)
        for name, executable in (("GCC", "g++"), ("Clang", "clang++")):
            found = shutil.which(executable)
            if not found:
                compilers[name] = {"available": False, "executable": executable}
                continue
            actual = Path(found).resolve()
            result = engine._run_process(
                [str(actual), "--version"], cwd=directory, timeout=10,
                memory_limit=256 * 1024 * 1024, cpu_limit=10,
            )
            compilers[name] = {
                "available": result.returncode == 0, "path": str(actual),
                "binary_sha256": _file_sha(actual),
                "version": (result.stdout + result.stderr).strip(),
            }
    cpu_fields: dict[str, list[str]] = {}
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.exists():
        allowed = {"vendor_id", "cpu family", "model", "model name", "stepping", "flags"}
        raw = cpuinfo.read_text(encoding="utf-8")
        for name in sorted(allowed):
            cpu_fields[name] = sorted({line.partition(":")[2].strip()
                                       for line in raw.splitlines()
                                       if line.partition(":")[0].strip() == name})
    return {
        "version": VERSION, "flags": list(FLAGS), "compilers": compilers,
        "cpu": {"machine": platform.machine(), "processor": platform.processor(),
                "logical_cpus": os.cpu_count(), "fields": cpu_fields},
        "platform": platform.platform(), "python": platform.python_version(),
        "implementation_hashes": _code_hashes(),
        "catalog_sha256": _file_sha(ROOT / "eval/tsvc151/catalog.json"),
    }


def _target_scope(source: str) -> dict[str, Any]:
    _, target, _ = function_contract(source)
    return {
        "symbol": target.mangled_name,
        "function_lines": [target.extent.start.line, target.extent.end.line],
        "loop_lines": [[node.extent.start.line, node.extent.end.line]
                       for node in target.walk_preorder()
                       if node.kind.name in {"FOR_STMT", "WHILE_STMT", "DO_STMT"}],
    }


def _target_reports(evidence: dict, scope: dict) -> list[dict]:
    start, end = scope["function_lines"]
    reports = []
    for original in evidence.get("reports", []):
        remarks = [remark for remark in original.get("remarks", [])
                   if start <= remark.get("line", -1) <= end]
        loop_remarks = [remark for remark in remarks
                        if any(lower <= remark["line"] <= upper
                               for lower, upper in scope["loop_lines"])]
        per_loop = [{"lines": lines, "remarks": []} for lines in scope["loop_lines"]]
        for remark in loop_remarks:
            owners = [row for row in per_loop
                      if row["lines"][0] <= remark["line"] <= row["lines"][1]]
            if owners:
                # Nested loop diagnostics must not also qualify their parent.
                owner = min(owners, key=lambda row: row["lines"][1] - row["lines"][0])
                owner["remarks"].append(remark)
        reports.append({
            **original, "remarks": remarks, "loop_remarks": loop_remarks,
            "loop_statuses": [{"lines": row["lines"],
                               "kinds": sorted({remark["kind"]
                                                for remark in row["remarks"]})}
                              for row in per_loop],
            "excluded_remarks": len(original.get("remarks", [])) - len(remarks),
            "scope": "replaceable target function; helper remarks excluded",
        })
    return reports


def current_stratum(reports: list[dict]) -> str:
    """Use explicit loop remarks from both compilers; silence stays unresolved."""
    by_name = {report["compiler"]: report for report in reports}
    if any(name not in by_name or by_name[name].get("compile_ok") is not True
           for name in ("GCC", "Clang")):
        return "unresolved"
    kinds = {name: {remark.get("kind")
                    for remark in by_name[name].get("loop_remarks", [])}
             for name in ("GCC", "Clang")}
    if any("vectorized" in values for values in kinds.values()):
        return "simd_or_mixed"
    coverage = [by_name[name].get("loop_statuses", []) for name in ("GCC", "Clang")]
    if all(rows and all("not_vectorized" in row["kinds"] for row in rows)
           for rows in coverage):
        return "missed_both"
    return "unresolved"


def _assembly_counts(assembly: str, symbol: str) -> dict[str, Any]:
    escaped = re.escape(symbol)
    match = re.search(
        r"(?m)^" + escaped + r":[^\n]*\n(.*?)^\s*\.size\s+" + escaped + r"\s*,",
        assembly, re.S,
    )
    target = match[1] if match else ""
    compute = []
    data = []
    for line in target.splitlines():
        if not re.search(r"%[xy]mm\d+", line):
            continue
        packed_compute = re.search(
            r"\bv?(?:add|sub|mul|div|min|max|sqrt|blend|cmp)[a-z0-9_]*p[sd]\b", line
        )
        if packed_compute:
            compute.append(line.strip())
        if (packed_compute
                or re.search(r"\bv?mov(?:[au]|nt)p[sd]\b", line) and "(" in line
                or re.search(r"\bv?broadcast[a-z0-9]+\b", line)):
            data.append(line.strip())
    return {
        "target_symbol_found": match is not None,
        "packed_compute_operation_count": len(compute),
        "packed_compute_operation_examples": compute[:24],
        "packed_data_operation_count": len(data),
        "packed_data_operation_examples": data[:24],
        "scope": "target instructions present; useful work/runtime path not established",
    }


def _clang_assembly(engine: BenchmarkEngine, source: str, scope: dict) -> dict:
    with tempfile.TemporaryDirectory(prefix="tsvc-clang-assembly-") as folder:
        directory = Path(folder)
        if os.name == "posix" and engine.sandbox_uid is not None:
            os.chown(directory, engine.sandbox_uid, engine.sandbox_gid)
        src, output = directory / "source.cpp", directory / "target.s"
        src.write_text(source, encoding="utf-8")
        src.chmod(0o644)
        result = engine._run_process(
            ["clang++", *FLAGS, "-S", str(src), "-o", str(output)],
            cwd=directory, timeout=engine.compile_timeout,
            memory_limit=768 * 1024 * 1024, cpu_limit=engine.compile_timeout,
        )
        text = output.read_text(encoding="utf-8") if output.exists() else ""
        return {
            **_assembly_counts(text, scope["symbol"]),
            "compile_ok": result.returncode == 0,
            "compile_error": result.stderr if result.returncode else "",
        }


def _case_result(engine: BenchmarkEngine, source: str, case: dict, verify: bool) -> dict:
    scope = _target_scope(source)
    evidence = compiler_evidence(engine, source, FLAGS)
    reports = _target_reports(evidence, scope)
    try:
        clang = _clang_assembly(engine, source, scope)
    except Exception as exc:
        clang = {"compile_ok": False, "compile_error": str(exc)}
    gcc = {key: value for key, value in evidence.items()
           if key.startswith("packed_") or key in {"assembly_examples", "scope"}}
    gcc["compile_ok"] = evidence.get("assembly_compile_ok") is True
    correctness = {"status": "not_run"}
    if verify:
        try:
            verification = run_tsvc_job(
                engine, source, source, contract(source), measure_performance=False,
            )
        except Exception as exc:
            verification = {"validation_passed": False, "error": str(exc)}
        verified = verification.get("validation_passed") is True
        correctness = {
            "status": "passed" if verified else "failed",
            "scope": "unchanged source versus itself; harness readiness only",
            "result": verification,
        }
    compile_ok = (
        {report["compiler"] for report in reports} == {"GCC", "Clang"}
        and all(report.get("compile_ok") is True for report in reports)
        and gcc["compile_ok"] and clang["compile_ok"]
    )
    return {
        "case_id": case["id"], "source": case["source"],
        "source_sha256": case["source_sha256"], "flags": list(FLAGS),
        "target_scope": scope, "compilers": reports,
        "target_assembly": {"GCC": gcc, "Clang": clang},
        "current_adapted_stratum": current_stratum(reports),
        "historical_upstream_stratum": case["compiler_stratum"],
        "correctness": correctness, "speedup": {"status": "not_measured"},
        "status": (
            "complete" if compile_ok and correctness["status"] != "failed" else "failed"
        ),
    }


def _selection(case_ids: list[str] | None) -> list[dict]:
    cases = catalog()["cases"]
    if case_ids is None:
        return cases
    unknown = set(case_ids) - {case["id"] for case in cases}
    if unknown or not case_ids:
        raise ValueError("Select valid TSVC2 cases; unknown: " + ", ".join(sorted(unknown)))
    return [case for case in cases if case["id"] in case_ids]


def _summarize(report: dict) -> None:
    states = Counter(row["status"] for row in report["cases"])
    report["summary"] = {
        "selected": len(report["cases"]),
        **{name: states[name] for name in ("pending", "complete", "failed")},
        "current_adapted_strata": dict(Counter(
            row["current_adapted_stratum"] for row in report["cases"]
            if "current_adapted_stratum" in row
        )),
    }
    report["exit_code"] = int(states["pending"] > 0 or states["failed"] > 0)


def collect_baseline(
    output: Path, case_ids: list[str] | None = None, *,
    verify_case_ids: list[str] | None = None, resume: bool = False,
    engine: BenchmarkEngine | None = None, max_cases: int | None = None,
) -> dict:
    """Checkpoint every case; resume requires an identical complete provenance tuple."""
    if max_cases is not None and (type(max_cases) is not int or max_cases < 0):
        raise ValueError("max_cases must be a nonnegative integer")
    selected = _selection(case_ids)
    verify = set(verify_case_ids or [])
    if verify - {case["id"] for case in selected}:
        raise ValueError("Correctness subset must be inside selected TSVC2 cases")
    engine = engine or _engine()
    identity = runtime_identity(engine)
    manifest = []
    for case in selected:
        source = (ROOT / case["source"]).read_text(encoding="utf-8")
        pinned = source_case(source)
        if pinned is None or pinned["id"] != case["id"]:
            raise ValueError("TSVC2 source identity mismatch")
        manifest.append({
            "case_id": case["id"], "source": case["source"],
            "source_sha256": case["source_sha256"], "verify": case["id"] in verify,
            "verifier_inputs_sha256": _digest(verification_cases(case)),
            "status": "pending",
        })
    identity["source_manifest_sha256"] = _digest(manifest)
    identity_sha = _digest(identity)
    output = Path(output)
    checkpoint = output / "report.json"
    report = {
        "version": VERSION, "identity": identity, "identity_sha256": identity_sha,
        "model_requests": 0, "scope": "fresh adapted C++17 compiler inventory",
        "limitations": [
            "Compiler loop remarks and target packed instructions are separate evidence.",
            "Instruction presence does not prove useful dynamic SIMD or speedup.",
            "Optional source-versus-source checks establish harness readiness only.",
        ],
        "cases": manifest,
    }
    if checkpoint.exists():
        if not resume:
            raise ValueError("Existing baseline requires --resume or a fresh directory")
        previous = json.loads(checkpoint.read_text(encoding="utf-8"))
        if (previous.get("identity") != identity
                or previous.get("identity_sha256") != identity_sha):
            raise ValueError("Baseline resume identity changed; use a fresh directory")
    elif resume:
        raise ValueError("No baseline checkpoint to resume")
    elif output.exists() and any(output.iterdir()):
        raise ValueError("Baseline output directory must be empty")
    for row in report["cases"]:
        case_path = output / "cases" / (row["case_id"] + ".json")
        if not case_path.exists():
            continue
        saved = json.loads(case_path.read_text(encoding="utf-8"))
        if saved.get("source_sha256") != row["source_sha256"]:
            raise ValueError("Baseline case source identity changed")
        if (saved.get("case_id") != row["case_id"]
                or saved.get("status") not in {"complete", "failed"}):
            raise ValueError("Baseline case checkpoint is incomplete")
        if (saved.get("identity_sha256") != identity_sha
                or saved.get("verifier_inputs_sha256") != row["verifier_inputs_sha256"]):
            raise ValueError("Baseline case identity changed")
        row.update({key: saved[key] for key in ("status", "current_adapted_stratum")
                    if key in saved})
    _summarize(report)
    write_json(checkpoint, report)
    processed = 0
    for row, case in zip(report["cases"], selected, strict=True):
        if row["status"] != "pending":
            continue
        if max_cases is not None and processed >= max_cases:
            break
        source = (ROOT / case["source"]).read_text(encoding="utf-8")
        if source_case(source)["source_sha256"] != row["source_sha256"]:
            raise ValueError("TSVC2 source changed during baseline collection")
        try:
            result = _case_result(engine, source, case, row["verify"])
        except Exception as exc:
            result = {
                "case_id": row["case_id"], "source_sha256": row["source_sha256"],
                "status": "failed", "error": str(exc),
                "current_adapted_stratum": "unresolved",
                "correctness": {"status": "not_run"}, "speedup": {"status": "not_measured"},
            }
        result.update(identity_sha256=identity_sha,
                      verifier_inputs_sha256=row["verifier_inputs_sha256"])
        write_json(output / "cases" / (row["case_id"] + ".json"), result)
        row.update(status=result["status"],
                   current_adapted_stratum=result["current_adapted_stratum"])
        processed += 1
        _summarize(report)
        write_json(checkpoint, report)
        print(json.dumps({"case": row["case_id"], "status": row["status"],
                          "stratum": row["current_adapted_stratum"]}), flush=True)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--cases", nargs="+")
    parser.add_argument("--verify-cases", nargs="+", default=[])
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--max-cases", type=int)
    args = parser.parse_args(argv)
    if args.verify_cases and os.name != "posix":
        parser.error("Native correctness checks require the existing isolated Linux runner")
    try:
        report = collect_baseline(
            args.output, args.cases, verify_case_ids=args.verify_cases,
            resume=args.resume, max_cases=args.max_cases,
        )
    except (ValueError, OSError, RuntimeError) as exc:
        print(json.dumps({"error": str(exc)}), flush=True)
        return 2
    print(json.dumps(report["summary"]), flush=True)
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
