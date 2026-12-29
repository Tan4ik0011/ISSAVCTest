"""LLM-backed strategy that delegates complex transformations to an LLM.

This strategy runs AFTER the static regex-based strategies. It collects
issues that could not be automatically rewritten and asks the LLM for
suggestions. The suggestions are validated by the isolated benchmark runner
before being presented to the user.

Level 3 runs intrinsic generation. Level 4 runs portable/template SIMD
generation. Standard issue-driven optimization is shared and runs at most once
for the selected loop.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .benchmark_stats import select_strict_candidate, strict_benchmark_decision
from .llm_engine import LLMEngine, LLMSuggestion, VerificationStatus, get_llm_engine
from .llm_metrics import LLMRunRecord, build_llm_run_record
from .models import AnalysisIssue

if TYPE_CHECKING:
    import clang.cindex
    from .evidence_pack import EvidencePack
    from .source import SourceContext


# Category metadata: (category_id, title_prefix, severity)
_LLM_CATEGORIES: dict[str, tuple[str, str]] = {
    "LLM01": ("LLM предложил оптимизацию кода", "INFO"),
    "INR01": ("LLM: SIMD intrinsic оптимизация", "INFO"),
    "INR02": ("LLM: intrinsic prefetch", "INFO"),
    "INR03": ("LLM: проверка переносимости intrinsic", "INFO"),
    "LIB01": ("LLM: template SIMD библиотека", "INFO"),
    "LIB03": ("LLM: Eigen / Blaze", "INFO"),
}


class LLMIntegrationStrategy:
    """Post-analysis pass that uses an LLM for complex transformations.

    This is NOT a BaseStrategy subclass because it does not operate on AST
    nodes. Instead, it is called after all static strategies have run and
    receives the full list of issues.

    Issues with category_id in {LOOP_TIL01, LOOP_INTER01, AOS_SOA01} or
    without a ``suggested_rewrite`` are candidates for LLM assistance.
    """

    def __init__(self, engine: LLMEngine | None = None):
        self.engine = engine or get_llm_engine()
        self.last_run_record: LLMRunRecord | None = None

    def suggest(
        self,
        code: str,
        issues: list[AnalysisIssue],
        *,
        levels: set[int] | None = None,
        loop_id: str | None = None,
        evidence_pack: EvidencePack | None = None,
    ) -> list[AnalysisIssue]:
        """Run LLM analysis and return additional issues with LLM suggestions.

        Returns new AnalysisIssue objects with ``source="llm"`` in extra_info
        and compilation-validated ``suggested_rewrite``.
        """
        if not self.engine.enabled:
            self.last_run_record = None
            return []

        selected_levels = {3, 4} if levels is None else levels
        candidates: list[tuple[LLMSuggestion, str]] = []

        # Common issue-driven pass. The engine itself skips this call when the
        # selected loop has no complex issue.
        for suggestion in self.engine.suggest_optimization(
            code, issues, loop_id=loop_id, evidence_pack=evidence_pack
        ):
            candidates.append((suggestion, "llm_optimization"))

        if 3 in selected_levels:
            for suggestion in self.engine.suggest_intrinsics(
                code, loop_id=loop_id, evidence_pack=evidence_pack
            ):
                candidates.append((suggestion, "llm_intrinsics"))

        if 4 in selected_levels:
            for suggestion in self.engine.suggest_template_libs(
                code, loop_id=loop_id, evidence_pack=evidence_pack
            ):
                candidates.append((suggestion, "llm_template_lib"))

        min_speedup = getattr(self.engine, "min_speedup", 1.0)
        selected_index = select_strict_candidate(
            [suggestion for suggestion, _ in candidates],
            verified_status=VerificationStatus.VERIFIED,
            min_speedup=min_speedup,
            max_cv=getattr(self.engine, "max_benchmark_cv", 0.10),
            min_samples=getattr(self.engine, "min_benchmark_samples", 15),
        )
        self.last_run_record = build_llm_run_record(
            loop_id=loop_id,
            levels=selected_levels & {3, 4},
            evidence_pack=evidence_pack,
            suggestions=[suggestion for suggestion, _ in candidates],
            selected_index=selected_index,
            provider=getattr(self.engine, "provider", "unknown"),
            model=getattr(self.engine, "model", "unknown"),
            prompt_version=getattr(
                self.engine, "prompt_version", "issavct-p6-unknown"
            ),
            schema_version=getattr(
                self.engine, "schema_version", "issavct-schema-unknown"
            ),
            min_speedup=min_speedup,
            max_benchmark_cv=getattr(self.engine, "max_benchmark_cv", 0.10),
            min_benchmark_samples=getattr(
                self.engine, "min_benchmark_samples", 15
            ),
        )

        additional: list[AnalysisIssue] = []
        for index, (suggestion, fix_type) in enumerate(candidates):
            selected = index == selected_index
            strict_pass, strict_reason = strict_benchmark_decision(
                suggestion.benchmark_result,
                min_speedup=min_speedup,
                max_cv=getattr(self.engine, "max_benchmark_cv", 0.10),
                min_samples=getattr(self.engine, "min_benchmark_samples", 15),
            )
            if selected:
                selection_detail = "лучший корректный кандидат по реальному benchmark"
            elif suggestion.verification_status is VerificationStatus.VERIFIED:
                if not strict_pass:
                    selection_detail = f"не прошёл строгий benchmark: {strict_reason}"
                elif suggestion.measured_speedup is None:
                    selection_detail = "benchmark не вернул пригодное числовое ускорение"
                elif suggestion.measured_speedup < min_speedup:
                    selection_detail = (
                        f"ускорение ниже порога {min_speedup:.3g}x"
                    )
                else:
                    selection_detail = "есть более быстрый корректный кандидат"
            else:
                selection_detail = ""
            additional.append(self._to_issue(
                suggestion,
                issues,
                fix_type,
                selected=selected,
                selection_detail=selection_detail,
            ))
        return additional

    @staticmethod
    def _to_issue(
        suggestion: LLMSuggestion,
        source_issues: list[AnalysisIssue],
        fix_type: str,
        *,
        selected: bool = False,
        selection_detail: str = "",
    ) -> AnalysisIssue:
        status = suggestion.verification_status
        category = suggestion.category
        title, default_severity = _LLM_CATEGORIES.get(
            category, ("LLM предложил оптимизацию кода", "INFO")
        )
        line = source_issues[0].line if source_issues else _line_from_loop_id(
            suggestion.loop_id
        )
        if selected:
            speedup = suggestion.measured_speedup
            detail = (
                "P3 выбрал этот LLM-кандидат: код скомпилирован, выходы "
                f"совпадают, измеренное ускорение {speedup:.3f}x. "
                f"Обоснование модели: {suggestion.explanation}"
            )
            recommendation = "Кандидат готов к ручному просмотру и применению."
            severity = default_severity
        elif status is VerificationStatus.VERIFIED:
            speedup_text = (
                f"{suggestion.measured_speedup:.3f}x"
                if suggestion.measured_speedup is not None
                else "не измерено"
            )
            detail = (
                "LLM-кандидат корректен, но не выбран P3: "
                f"{selection_detail or 'не прошёл критерий выбора'}; "
                f"ускорение {speedup_text}."
            )
            recommendation = "Кандидат сохранён только как диагностический результат."
            severity = "INFO"
        else:
            detail = (
                f"LLM-кандидат отклонён ({status.value}): "
                f"{suggestion.verification_detail or 'причина не указана'}"
            )
            recommendation = "Исправьте указанную проблему перед применением кандидата."
            severity = "MEDIUM" if status in {
                VerificationStatus.MISMATCH,
                VerificationStatus.UNSAFE,
                VerificationStatus.COMPILE_FAILED,
            } else "INFO"

        metadata = (
            f"llm;status={status.value};candidate={suggestion.candidate_index};"
            f"selected={str(selected).lower()};strategy={suggestion.strategy}"
        )
        if suggestion.loop_id:
            metadata += f";loop_id={suggestion.loop_id}"
        if suggestion.verification_stage:
            metadata += f";stage={suggestion.verification_stage}"
        if suggestion.repair_attempt:
            metadata += f";repair={suggestion.repair_attempt}"
        if suggestion.measured_speedup is not None:
            metadata += f";speedup={suggestion.measured_speedup:.6g}"
        return AnalysisIssue(
            line=line,
            category_id=category,
            title=title,
            detail=detail,
            severity=severity,
            recommendation=recommendation,
            fix_type=fix_type if selected else "llm_diagnostic",
            original_fragment=None,
            # Keep the code for every correctness-verified candidate so the UI
            # can expose the full portfolio for an explicit comparison run.
            # Rejected/unsupported candidates never receive executable code.
            suggested_rewrite=(
                suggestion.suggested_code
                if status is VerificationStatus.VERIFIED
                else None
            ),
            auto_safe=False,
            extra_info=metadata,
        )


def _line_from_loop_id(loop_id: str | None) -> int:
    if not loop_id:
        return 1
    parts = loop_id.rsplit(":", 2)
    if len(parts) >= 2:
        try:
            return int(parts[-2])
        except ValueError:
            pass
    return 1
