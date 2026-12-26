"""Compiler report integration for Level 2 — Compiler reports.

Parses ``-fopt-info-vec-*`` (GCC) and ``-Rpass=loop-vectorize`` (Clang)
output to detect which loops were vectorized, which were not, and why.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class VectorizationRemark:
    """A single vectorization remark from the compiler."""
    line: int
    kind: str  # "vectorized", "not_vectorized", "unavailable"
    message: str
    loop_variable: str = ""
    reason: str = ""
    reason_code: str = ""
    blocker_code: str = ""


@dataclass(frozen=True, slots=True)
class CompilerReport:
    """Aggregated compiler report for one compiler."""
    compiler: str  # "GCC" or "Clang"
    flags: tuple[str, ...]
    remarks: list[VectorizationRemark] = field(default_factory=list)
    compile_ok: bool = True
    compile_error: str = ""

    @property
    def loops_vectorized(self) -> int:
        return sum(1 for r in self.remarks if r.kind == "vectorized")

    @property
    def loops_not_vectorized(self) -> int:
        return sum(1 for r in self.remarks if r.kind == "not_vectorized")


class CompilerReportEngine:
    """Compiles source code and retrieves vectorization reports."""

    def __init__(
        self, *, sandbox_uid: int | None = None, sandbox_gid: int | None = None,
        checked_benchmark_flags: bool = False,
    ) -> None:
        self.sandbox_uid = sandbox_uid
        self.sandbox_gid = sandbox_gid
        self.compilers: list[tuple[str, str, tuple[str, ...]]] = []
        if shutil.which("g++"):
            self.compilers.append((
                "GCC",
                "g++",
                ("-O3", "-march=native", "-std=c++17",
                 "-fopt-info-vec-all",
                 "-fopenmp" if checked_benchmark_flags else "-fopenmp-simd"),
            ))
        if shutil.which("clang++"):
            self.compilers.append((
                "Clang",
                "clang++",
                ("-O3", "-march=native", "-std=c++17",
                 "-fopenmp=libgomp" if checked_benchmark_flags else "-fopenmp-simd",
                 "-Rpass=loop-vectorize",
                 "-Rpass-missed=loop-vectorize",
                 "-Rpass-analysis=loop-vectorize"),
            ))

    def analyze(self, code: str) -> list[CompilerReport]:
        """Compile the given code with each available compiler and parse reports."""
        reports: list[CompilerReport] = []
        for compiler_name, compiler_path, flags in self.compilers:
            report = self._compile_and_parse(code, compiler_name, compiler_path, flags)
            reports.append(report)
        return reports

    def _compile_and_parse(
        self,
        code: str,
        compiler_name: str,
        compiler_path: str,
        flags: tuple[str, ...],
    ) -> CompilerReport:
        wrapped, source_line_offset = self._wrap_code_with_offset(code)
        with tempfile.TemporaryDirectory(prefix="hpc-report-") as d:
            src = Path(d) / "report.cpp"
            src.write_text(wrapped, encoding="utf-8")
            run_options: dict[str, object] = {}
            if self.sandbox_uid is not None and os.name == "posix":
                group = self.sandbox_gid if self.sandbox_gid is not None else self.sandbox_uid
                os.chown(d, self.sandbox_uid, group)
                os.chown(src, self.sandbox_uid, group)
                run_options.update(user=self.sandbox_uid, group=group)
            try:
                result = subprocess.run(
                    [compiler_path, *flags, "-c", str(src), "-o", str(Path(d) / "report.o")],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    **run_options,
                )
            except subprocess.TimeoutExpired:
                return CompilerReport(
                    compiler=compiler_name, flags=flags,
                    compile_ok=False, compile_error="compilation timed out",
                )
            except Exception as exc:
                return CompilerReport(
                    compiler=compiler_name, flags=flags,
                    compile_ok=False, compile_error=str(exc)[:500],
                )

        stderr_text = result.stderr
        stdout_text = result.stdout
        combined = stderr_text + "\n" + stdout_text
        remarks = [
            VectorizationRemark(
                line=max(1, item.line - source_line_offset),
                kind=item.kind,
                message=item.message,
                loop_variable=item.loop_variable,
                reason=item.reason,
                reason_code=item.reason_code,
                blocker_code=item.blocker_code,
            )
            for item in self._parse_remarks(combined, compiler_name)
        ]
        compile_ok = result.returncode == 0

        # If the original code had errors, extract the first error message
        compile_error = ""
        if not compile_ok:
            for line in stderr_text.splitlines() if stderr_text else []:
                if "error:" in line.lower():
                    compile_error = line.strip()[:300]
                    break

        return CompilerReport(
            compiler=compiler_name,
            flags=flags,
            remarks=remarks,
            compile_ok=compile_ok,
            compile_error=compile_error,
        )

    def _wrap_code(self, code: str) -> str:
        """Wrap user code in a minimal compilable unit."""
        return self._wrap_code_with_offset(code)[0]

    def _wrap_code_with_offset(self, code: str) -> tuple[str, int]:
        """Return compilable code and the number of prepended source lines."""
        prefix = """#include <cstddef>
#include <cmath>
#include <algorithm>

#ifndef __restrict
#define __restrict __restrict__
#endif

"""
        # Object compilation does not require main().  Not appending one also
        # avoids a duplicate-main failure for complete translation units.
        return prefix + code + "\n", prefix.count("\n")

    def _parse_remarks(
        self, text: str, compiler_name: str
    ) -> list[VectorizationRemark]:
        """Parse vectorization remarks from compiler stderr/stdout."""
        remarks: list[VectorizationRemark] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue

            if compiler_name == "GCC":
                # GCC: filename.cpp:line:col: note: Loop vectorized
                # GCC: filename.cpp:line:col: note: loop not vectorized: reason
                m = re.match(
                    r"^[^:]+:(\d+):\d+:\s*(note|optimized|missed):\s*(.+)$",
                    line,
                )
                if not m:
                    continue
                lineno = int(m.group(1))
                diagnostic_kind = m.group(2).lower()
                msg = m.group(3).strip()
                lowered = msg.lower()
                if re.search(r"\bvectorized\s+\d+\s+loops?\s+in\s+function\b", lowered):
                    # Function totals, especially zero, are not loop-scoped
                    # vectorization successes at this diagnostic's source line.
                    kind = "unavailable"
                elif "vectorized" in lowered and "not" not in lowered:
                    kind = "vectorized"
                elif (
                    "not vectorized" in lowered
                    or "couldn't vectorize" in lowered
                    or (diagnostic_kind == "missed" and "vector" in lowered)
                ):
                    kind = "not_vectorized"
                else:
                    kind = "unavailable"
                remarks.append(
                    VectorizationRemark(
                        line=lineno,
                        kind=kind,
                        message=msg[:200],
                        reason=self._extract_reason(msg),
                        reason_code=self._classify_reason(msg),
                        blocker_code=(
                            self._classify_blocker(msg) if kind == "not_vectorized" else ""
                        ),
                    )
                )

            elif compiler_name == "Clang":
                # Clang: report.cpp:line:col: remark: <remark>
                m = re.match(
                    r"^[^:]+:(\d+):\d+:\s*(remark|optimization|missed|analysis):\s*(.+)$",
                    line,
                )
                if not m:
                    continue
                lineno = int(m.group(1))
                msg = m.group(3).strip()
                if "vectorized" in msg.lower():
                    if "not" in msg.lower() or "failed" in msg.lower():
                        kind = "not_vectorized"
                    else:
                        kind = "vectorized"
                elif "loop" in msg.lower() and "vectorize" in msg.lower():
                    kind = "not_vectorized"
                else:
                    kind = "unavailable"
                remarks.append(
                    VectorizationRemark(
                        line=lineno,
                        kind=kind,
                        message=msg[:200],
                        reason=self._extract_reason(msg),
                        reason_code=self._classify_reason(msg),
                        blocker_code=(
                            self._classify_blocker(msg) if kind == "not_vectorized" else ""
                        ),
                    )
                )

        return remarks

    def _extract_reason(self, message: str) -> str:
        """Extract the reason portion after a colon/dash in the message."""
        for sep in (": ", ":  ", "; ", " — "):
            if sep in message:
                parts = message.split(sep, 1)
                if len(parts) > 1:
                    return parts[1].strip()[:150]
        return ""

    @staticmethod
    def _classify_reason(message: str) -> str:
        """Normalize compiler wording into stable SIMD obstacle categories."""
        lowered = message.lower()
        categories = (
            ("aliasing", ("alias", "may overlap", "might overlap")),
            ("branching", (
                "control flow", "if-convert", "if conversion", "divergent branch",
                "cannot be substituted for a select",
            )),
            ("dependence", (
                "dependence", "dependency", "loop-carried", "unsafe dependent",
                "reduction could not", "not identify array bounds",
                "could not be identified as reduction",
            )),
            ("unknown_stride", (
                "stride", "not consecutive", "non-consecutive", "non consecutive",
            )),
            ("alignment", ("align", "misaligned")),
            ("complex_access", (
                "gather", "scatter", "complicated access", "unsupported pattern",
                "unsupported data type", "could not determine loop bounds",
                "cannot identify array bounds", "not vectorized: relevant stmt",
                "no vectype for stmt",
            )),
        )
        for category, tokens in categories:
            if any(token in lowered for token in tokens):
                return category
        return "other"

    @staticmethod
    def _classify_blocker(message: str) -> str:
        """Conservative five-class feedback label; generic remarks stay unknown."""
        lowered = message.lower()
        patterns = (
            ("possible_aliasing", (
                "possible aliasing", "may alias", "might alias",
                "may overlap", "might overlap",
            )),
            ("reduction_not_recognized", (
                "could not be identified as reduction",
                "reduction could not be identified",
                "not recognized as a reduction",
                "not recognised as a reduction",
            )),
            ("complex_control_flow", (
                "control flow", "if-convert", "if conversion",
                "cannot be substituted for a select", "loop contains a switch",
            )),
            ("unsupported_call", (
                "call instruction cannot be vectorized",
                "function call cannot be vectorized",
                "unvectorizable call", "unsupported call",
            )),
            ("non_contiguous_access", (
                "not consecutive", "non-consecutive", "non consecutive",
                "non-contiguous", "non contiguous", "gather", "scatter",
                "strided access",
            )),
        )
        for code, phrases in patterns:
            if any(phrase in lowered for phrase in phrases):
                return code
        return "unknown"


def compiler_evidence_for_loop(
    reports: list[CompilerReport],
    *,
    start_line: int,
    end_line: int,
) -> dict[str, Any]:
    """Create bounded, loop-scoped compiler evidence for an EvidencePack."""
    compiler_items: list[dict[str, Any]] = []
    normalized_obstacles: set[str] = set()
    normalized_blockers: set[str] = set()
    for report in reports:
        scoped = [
            item for item in report.remarks
            if start_line <= item.line <= end_line
            and item.kind in {"vectorized", "not_vectorized"}
        ]
        missed = [item for item in scoped if item.kind == "not_vectorized"]
        successful = [item for item in scoped if item.kind == "vectorized"]
        if successful:
            status = "vectorized"
            vectorized: bool | None = True
        elif missed:
            status = "not_vectorized"
            vectorized = False
        else:
            status = "unavailable"
            vectorized = None
        reasons = []
        for item in missed:
            code = item.reason_code or "other"
            normalized_obstacles.add(code)
            blocker = item.blocker_code or CompilerReportEngine._classify_blocker(
                item.message
            )
            if blocker != "unknown":
                normalized_blockers.add(blocker)
            reasons.append({
                "code": code,
                "blocker_code": blocker,
                "detail": item.reason or item.message,
                "line": item.line,
            })
        compiler_items.append({
            "ref": f"compiler:{report.compiler.lower()}:vectorization",
            "compiler": report.compiler,
            "compile_ok": report.compile_ok,
            "status": status if report.compile_ok else "compile_failed",
            "vectorized": vectorized if report.compile_ok else None,
            "reasons": reasons,
            "compile_error": report.compile_error,
        })
    return {
        "scope": {"start_line": start_line, "end_line": end_line},
        "compilers": compiler_items,
        "normalized_obstacles": sorted(normalized_obstacles),
        "normalized_blockers": sorted(normalized_blockers),
    }


def compiler_report_to_issues(reports: list[CompilerReport]) -> list:
    """Convert compiler reports to AnalysisIssue-compatible dicts."""
    from .models import AnalysisIssue

    issues: list[AnalysisIssue] = []
    for report in reports:
        if not report.compile_ok:
            issues.append(
                AnalysisIssue(
                    line=1,
                    category_id="RPT01",
                    title=f"Компиляция с {report.compiler} завершилась ошибкой",
                    detail=(
                        f"Не удалось скомпилировать код для получения "
                        f"отчёта о векторизации: {report.compile_error}"
                    ),
                    severity="HIGH",
                    recommendation="Проверьте синтаксис C++ или ограничения веб-ввода.",
                    fix_type="compiler_report",
                )
            )
            continue

        if report.loops_vectorized == 0 and report.loops_not_vectorized == 0:
            issues.append(
                AnalysisIssue(
                    line=1,
                    category_id="RPT02",
                    title=f"{report.compiler}: не обнаружено циклов в отчёте",
                    detail=(
                        f"Компилятор {report.compiler} не выдал замечаний "
                        f"о векторизации. Возможно, код не содержит циклов "
                        f"или флаги отчёта не сработали."
                    ),
                    severity="LOW",
                    recommendation=(
                        "Убедитесь, что код содержит for-циклы и "
                        "скомпилирован с -O3."
                    ),
                    fix_type="compiler_report",
                )
            )
            continue

        for remark in report.remarks:
            if remark.kind == "vectorized":
                issues.append(
                    AnalysisIssue(
                        line=remark.line,
                        category_id="RPT03",
                        title=f"{report.compiler}: цикл векторизован",
                        detail=remark.message,
                        severity="INFO",
                        recommendation="Векторизация подтверждена компилятором.",
                        fix_type="compiler_report",
                    )
                )
            elif remark.kind == "not_vectorized":
                issues.append(
                    AnalysisIssue(
                        line=remark.line,
                        category_id="RPT04",
                        title=f"{report.compiler}: цикл НЕ векторизован",
                        detail=remark.message,
                        severity="MEDIUM",
                        recommendation=(
                            f"Причина: {remark.reason or 'не указана'}. "
                            f"Проверьте зависимости и паттерны доступа."
                        ),
                        fix_type="compiler_report",
                    )
                )

        # Check for missing flags
        missing_flags = []
        if "-march=native" not in " ".join(report.flags):
            missing_flags.append("-march=native")
        if "-fopenmp-simd" not in " ".join(report.flags):
            missing_flags.append("-fopenmp-simd")
        if missing_flags:
            issues.append(
                AnalysisIssue(
                    line=1,
                    category_id="RPT05",
                    title=f"{report.compiler}: рекомендуемые флаги",
                    detail=(
                        f"Рекомендуется добавить флаги компиляции: "
                        f"{', '.join(missing_flags)}."
                    ),
                    severity="LOW",
                    recommendation=(
                        f"Добавьте {' '.join(missing_flags)} "
                        f"для улучшения векторизации."
                    ),
                    fix_type="compiler_report",
                )
            )

    return issues
