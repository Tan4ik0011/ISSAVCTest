"""AnalyzerEngine — анализатор C++ HPC-кода на формальной модели.

Переписан на новую архитектуру: AST Abstraction → Data-Flow → Pattern Matcher
→ Knowledge Base → Inference Engine → Verification.

Старый regex-based подход (strategies.py) полностью заменён.
"""

from __future__ import annotations

import os
import platform
from pathlib import Path

import clang.cindex

from .analysis_pipeline import AnalysisPipeline
from .models import AnalysisRepository, AnalysisResult, CompilerDiagnostic, NullRepository


def _parse_levels(raw: str | None) -> set[int]:
    """Parse a comma-separated level string like '1,5,7' into {1, 5, 7}.

    Returns all 7 levels when raw is None or empty.
    """
    if not raw or not raw.strip():
        return {1, 2, 3, 4, 5, 6, 7}
    try:
        return {int(x.strip()) for x in raw.split(",") if x.strip()}
    except (ValueError, TypeError):
        return {1, 2, 3, 4, 5, 6, 7}


class CppParseError(ValueError):
    def __init__(self, diagnostics: list[CompilerDiagnostic]):
        self.diagnostics = diagnostics
        message = "; ".join(item.message for item in diagnostics[:3])
        super().__init__(message or "C++ source could not be parsed")


class AnalyzerConfigurationError(RuntimeError):
    pass


def setup_clang() -> None:
    """Locate and load libclang."""
    if clang.cindex.Config.loaded:
        return

    explicit_file = os.getenv("LIBCLANG_FILE")
    explicit_path = os.getenv("LIBCLANG_PATH")
    if explicit_file:
        clang.cindex.Config.set_library_file(explicit_file)
        return
    if explicit_path:
        clang.cindex.Config.set_library_path(explicit_path)
        return

    candidates: list[Path] = []
    if platform.system() == "Windows":
        candidates.extend([
            Path(r"C:\Program Files\LLVM\bin\libclang.dll"),
            Path(r"C:\Program Files (x86)\LLVM\bin\libclang.dll"),
        ])
    else:
        for version in (18, 17, 16, 15, 14):
            candidates.extend([
                Path(f"/usr/lib/llvm-{version}/lib/libclang.so.1"),
                Path(f"/usr/lib/llvm-{version}/lib/libclang.so"),
            ])

    for candidate in candidates:
        if candidate.exists():
            clang.cindex.Config.set_library_file(str(candidate))
            return


class AnalyzerEngine:
    """Анализатор C++ HPC-кода, построенный на формальной модели.

    Использует новый пайплайн (AnalysisPipeline) вместо старых regex-стратегий.
    API совместим с предыдущей версией для обратной совместимости.
    """

    def __init__(
        self,
        repository: AnalysisRepository | None = None,
        strategies: object | None = None,   # заглушка для совместимости
        levels: set[int] | None = None,
        rules_dir: str | None = None,
    ):
        self.repository = repository or NullRepository()
        self.pipeline = AnalysisPipeline(rules_dir=rules_dir)
        # Уровни анализа (1-7). В новой архитектуре все правила загружаются,
        # но уровни можно использовать для фильтрации в будущем.
        self.levels = levels or {1, 2, 3, 4, 5, 6, 7}

    def analyze(
        self,
        filename: str | Path,
        *,
        annotate: bool = True,
        mode: str = "annotate",
        use_new_pipeline: bool = True,
        collect_fact_report: bool = False,
        collect_rule_report: bool = False,
        extra_args: list[str] | None = None,
    ) -> AnalysisResult:
        """Запустить полный анализ C++ файла.

        Args:
            filename: путь к .cpp файлу
            annotate: добавлять ли аннотации в код
            mode: "annotate" | "rewrite" | "rewrite_all"
            use_new_pipeline: использовать новый пайплайн (всегда True)
            extra_args: дополнительные аргументы для libclang (напр. -I пути)

        Returns:
            AnalysisResult
        """
        setup_clang()
        source_path = Path(filename).resolve()

        # ── 1. Парсинг через libclang ────────────────────────────────
        base_args = ["-x", "c++", "-std=c++17", "-Wno-unknown-pragmas"]
        if extra_args:
            base_args.extend(extra_args)
        try:
            index = clang.cindex.Index.create()
            translation_unit = index.parse(
                str(source_path),
                args=base_args,
                options=clang.cindex.TranslationUnit.PARSE_DETAILED_PROCESSING_RECORD,
            )
        except clang.cindex.LibclangError as exc:
            raise AnalyzerConfigurationError(
                "libclang is unavailable or incompatible with the Python bindings"
            ) from exc

        diagnostics = [
            CompilerDiagnostic(
                line=diagnostic.location.line,
                column=diagnostic.location.column,
                severity=_diagnostic_severity(diagnostic.severity),
                message=diagnostic.spelling,
            )
            for diagnostic in translation_unit.diagnostics
            if diagnostic.severity != clang.cindex.Diagnostic.Ignored
        ]
        fatal_diagnostics = [
            item for item in diagnostics if item.severity in {"ERROR", "FATAL"}
        ]
        if fatal_diagnostics:
            raise CppParseError(fatal_diagnostics)

        # ── 2. Запуск нового пайплайна ───────────────────────────────
        # Используем AnalysisPipeline для формального анализа.
        # Пока читаем исходный текст напрямую (не через TU).
        result = self.pipeline.analyze(
            source_path,
            annotate=annotate,
            mode=mode,
            collect_fact_report=collect_fact_report,
            collect_rule_report=collect_rule_report,
            levels=self.levels,
        )

        # ── 3. Сохраняем сессию ──────────────────────────────────────
        self.repository.save_session(result)

        return result


def _diagnostic_severity(value: int) -> str:
    mapping = {
        clang.cindex.Diagnostic.Ignored: "IGNORED",
        clang.cindex.Diagnostic.Note: "NOTE",
        clang.cindex.Diagnostic.Warning: "WARNING",
        clang.cindex.Diagnostic.Error: "ERROR",
        clang.cindex.Diagnostic.Fatal: "FATAL",
    }
    return mapping.get(value, "UNKNOWN")
