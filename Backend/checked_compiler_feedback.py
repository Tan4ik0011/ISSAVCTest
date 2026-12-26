"""Compiler diagnostics for checked C++ source plans, executed in the runner."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from dataclasses import asdict

import clang.cindex as clang

from .checked_transformations import (
    ALIAS_VERSIONING, BRANCH_TO_CONDITIONAL, SPLIT_FIXED_ELEMENT, PlanRejected, TransformationPlan,
    _parse, _same_file, _walk, apply_checked_plan,
)
from .compiler_report import CompilerReport, CompilerReportEngine, compiler_evidence_for_loop


def _version(binary: str) -> str:
    available = shutil.which(binary)
    if available is None:
        return "unavailable"
    try:
        output = subprocess.run(
            [available, "--version"], capture_output=True, text=True, timeout=5,
        )
        return output.stdout.splitlines()[0][:160] if output.returncode == 0 else "unavailable"
    except (OSError, subprocess.TimeoutExpired, IndexError):
        return "unavailable"


def collect_compiler_reports(
    source: str, *, sandbox_uid: int | None = None, sandbox_gid: int | None = None,
) -> tuple[list[CompilerReport], dict[str, object]]:
    """Return raw GCC/Clang remarks and compiler metadata; never execute source."""
    reports = CompilerReportEngine(
        sandbox_uid=sandbox_uid, sandbox_gid=sandbox_gid,
        checked_benchmark_flags=True,
    ).analyze(source)
    payload = {
        "toolchains": {"GCC": _version("g++"), "Clang": _version("clang++")},
        "reports": [asdict(report) for report in reports],
    }
    return reports, payload


def _loop_lines(source: str, offset: int, *, trusted_generated: bool = False) -> tuple[int, int]:
    unit = _parse(source, "input.cpp", trusted_generated=trusted_generated)
    found = [
        node for node in _walk(unit.cursor)
        if node.kind == clang.CursorKind.FOR_STMT
        and _same_file(node, "input.cpp")
        and node.extent.start.offset == offset
    ]
    if len(found) != 1:
        raise PlanRejected("ambiguous_loop", "compiler report target loop is missing")
    return found[0].extent.start.line, found[0].extent.end.line


def offered_loop_feedback(
    source: str, plans: tuple[TransformationPlan, ...],
    feedback: dict[str, object],
) -> list[dict[str, object]]:
    """Bind raw compiler remarks to each offered loop without inventing blockers."""
    raw_reports = feedback.get("reports")
    if not isinstance(raw_reports, list):
        raise ValueError("compiler report payload has no reports")
    result = []
    for offset in sorted({plan.loop_offset for plan in plans}):
        start, end = _loop_lines(source, offset)
        compilers = []
        for report in raw_reports:
            if not isinstance(report, dict):
                raise ValueError("compiler report payload is malformed")
            scoped = [
                item for item in report.get("remarks", [])
                if isinstance(item, dict) and type(item.get("line")) is int
                and start <= item["line"] <= end
            ]
            status = (
                "compile_failed" if report.get("compile_ok") is not True
                else "vectorized" if any(item.get("kind") == "vectorized" for item in scoped)
                else "not_vectorized" if any(item.get("kind") == "not_vectorized" for item in scoped)
                else "no_scoped_remark"
            )
            compilers.append({
                "compiler": report.get("compiler"),
                "compile_ok": report.get("compile_ok"),
                "status": status,
                "remarks": scoped[:30],
            })
        result.append({"loop_offset": offset, "start_line": start,
                       "end_line": end, "compilers": compilers})
    return result


def _candidate_loop_lines(source: str, plan: TransformationPlan) -> tuple[int, int]:
    applied = apply_checked_plan(source, plan)
    if plan.template_id == BRANCH_TO_CONDITIONAL:
        return _loop_lines(applied.code, plan.loop_offset)
    unit = _parse(
        applied.code, "input.cpp", trusted_generated=plan.template_id == ALIAS_VERSIONING,
    )
    end = applied.start_byte + len(applied.replacement_fragment.encode("utf-8"))
    loops = sorted(
        (
            node for node in _walk(unit.cursor)
            if node.kind == clang.CursorKind.FOR_STMT
            and _same_file(node, "input.cpp")
            and applied.start_byte <= node.extent.start.offset < end
        ),
        key=lambda node: node.extent.start.offset,
    )
    if not loops:
        raise PlanRejected("ambiguous_loop", "generated fast loop is missing")
    if plan.template_id == SPLIT_FIXED_ELEMENT:
        if len(loops) < 2:
            raise PlanRejected("ambiguous_loop", "generated split loops are missing")
        return loops[0].extent.start.line, loops[1].extent.end.line
    return loops[0].extent.start.line, loops[0].extent.end.line


def checked_pair_feedback(
    source: str, plan: TransformationPlan, *,
    sandbox_uid: int | None = None, sandbox_gid: int | None = None,
) -> dict[str, object]:
    """Scope each compiler's baseline and candidate remarks to the selected loop."""
    candidate = apply_checked_plan(source, plan).code
    baseline, baseline_raw = collect_compiler_reports(
        source, sandbox_uid=sandbox_uid, sandbox_gid=sandbox_gid,
    )
    transformed, candidate_raw = collect_compiler_reports(
        candidate, sandbox_uid=sandbox_uid, sandbox_gid=sandbox_gid,
    )
    before = _loop_lines(source, plan.loop_offset)
    after = _candidate_loop_lines(source, plan)
    baseline_evidence = compiler_evidence_for_loop(
        baseline, start_line=before[0], end_line=before[1],
    )
    candidate_evidence = compiler_evidence_for_loop(
        transformed, start_line=after[0], end_line=after[1],
    )
    baseline_by_compiler = {
        str(item["compiler"]): item for item in baseline_evidence["compilers"]
    }
    candidate_by_compiler = {
        str(item["compiler"]): item for item in candidate_evidence["compilers"]
    }
    comparisons = []
    for compiler in ("GCC", "Clang"):
        old = baseline_by_compiler.get(compiler)
        new = candidate_by_compiler.get(compiler)
        comparisons.append({
            "compiler": compiler,
            "baseline": old,
            "candidate": new,
            "newly_vectorized": (
                old is not None and new is not None
                and old.get("vectorized") is False
                and new.get("vectorized") is True
            ),
        })
    return {
        "baseline": baseline_evidence,
        "candidate": candidate_evidence,
        "comparison": comparisons,
        "toolchains": baseline_raw["toolchains"],
        "baseline_reports": baseline_raw["reports"],
        "candidate_reports": candidate_raw["reports"],
    }


def polly_pair_feedback(
    source: str, plan: TransformationPlan, *,
    sandbox_uid: int | None = None, sandbox_gid: int | None = None,
) -> dict[str, object]:
    """Probe a real Polly-enabled Clang and scope remarks to the target loops."""
    clang_binary = shutil.which("clang++")
    if clang_binary is None:
        return {"status": "not_run", "reason": "clang++ unavailable"}
    flags = (
        "-O3", "-march=native", "-std=c++17", "-mllvm", "-polly",
        "-mllvm", "-polly-vectorizer=stripmine", "-fopenmp=libgomp",
    )
    with tempfile.TemporaryDirectory(prefix="isac-polly-probe-") as directory:
        empty = Path(directory) / "empty.cpp"
        empty.write_text("void probe() {}\n", encoding="utf-8")
        probe = subprocess.run(
            [clang_binary, *flags, "-c", str(empty), "-o", str(Path(directory) / "empty.o")],
            capture_output=True, text=True, timeout=30,
        )
    if probe.returncode:
        return {"status": "not_run", "reason": probe.stderr[-300:]}
    reporter = CompilerReportEngine(
        sandbox_uid=sandbox_uid, sandbox_gid=sandbox_gid,
        checked_benchmark_flags=True,
    )
    reporter.compilers = [("Clang", "clang++", (
        *flags, "-Rpass=loop-vectorize", "-Rpass-missed=loop-vectorize",
        "-Rpass-analysis=loop-vectorize",
    ))]
    candidate = apply_checked_plan(source, plan).code
    old, = reporter.analyze(source)
    new, = reporter.analyze(candidate)
    if not old.compile_ok or not new.compile_ok:
        return {"status": "compile_failed", "reason": old.compile_error or new.compile_error,
                "flags": flags}
    before = _loop_lines(source, plan.loop_offset)
    after = _candidate_loop_lines(source, plan)
    old_evidence = compiler_evidence_for_loop([old], start_line=before[0], end_line=before[1])
    new_evidence = compiler_evidence_for_loop([new], start_line=after[0], end_line=after[1])
    baseline = old_evidence["compilers"][0]
    transformed = new_evidence["compilers"][0]
    return {
        "status": "available", "toolchain": _version("clang++"), "flags": flags,
        "baseline": baseline, "candidate": transformed,
        "newly_vectorized": (baseline["vectorized"] is False
                              and transformed["vectorized"] is True),
    }
