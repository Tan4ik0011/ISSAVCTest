"""RuntimeVerifier — runtime-верификация через BenchmarkEngine.

Компилирует оригинал + трансформированный код в один бинарник,
запускает с репрезентативными данными, сравнивает поэлементно выходные массивы.

Использует существующий BenchmarkEngine (benchmarker.py) под капотом.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from ..benchmarker import BenchmarkEngine, BenchmarkPolicyError, BenchmarkError

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class SizeResult:
    """Результат проверки для одного компилятора/размера."""
    config: str
    compiled: bool = False
    ran: bool = False
    passed: bool = False
    mismatches: int = 0
    max_abs_diff: float = 0.0
    error: str = ""


@dataclass(slots=True)
class RuntimeVerificationResult:
    """Результат полной runtime-проверки.

    Атрибуты:
        passed: все выходы совпали
        could_test: удалось ли скомпилировать и запустить
        sizes: результаты по каждому компилятору
        mismatches: общее число несовпадений
        max_abs_diff: максимальная абсолютная разница
        explanation: человекочитаемое описание
    """
    passed: bool = False
    could_test: bool = False
    sizes: list[SizeResult] = field(default_factory=list)
    mismatches: int = 0
    max_abs_diff: float = 0.0
    explanation: str = ""

    @property
    def summary(self) -> str:
        if not self.could_test:
            return f"Runtime не проверялся: {self.explanation}"
        if self.passed:
            detail = f" ({len(self.sizes)} компиляторов)" if self.sizes else ""
            return f"✓ Все выходы совпадают{detail}"
        return (
            f"✗ {self.mismatches} несовпадений, "
            f"max_abs_diff={self.max_abs_diff:.2e}"
        )


class RuntimeVerifier:
    """Runtime-верификация через компиляцию и запуск.

    Usage:
        verifier = RuntimeVerifier()
        result = verifier.verify(original_text, optimized_text)
        if result.passed:
            print("✓ Код семантически эквивалентен")
    """

    def __init__(
        self,
        compile_timeout: int = 30,
        run_timeout: int = 30,
    ):
        self._benchmark = BenchmarkEngine(
            compile_timeout=compile_timeout,
            run_timeout=run_timeout,
        )

    def verify(
        self,
        original_text: str,
        optimized_text: str,
    ) -> RuntimeVerificationResult:
        """Запустить полную runtime-верификацию.

        Args:
            original_text: исходный C++ код
            optimized_text: трансформированный C++ код

        Returns:
            RuntimeVerificationResult
        """
        # ── 1. Запускаем BenchmarkEngine ──────────────────────────────
        try:
            result: dict[str, Any] = self._benchmark.run(
                original_text, optimized_text,
            )
        except BenchmarkPolicyError as exc:
            return RuntimeVerificationResult(
                could_test=False,
                explanation=f"Политика безопасности: {exc}",
            )
        except BenchmarkError as exc:
            return RuntimeVerificationResult(
                could_test=False,
                explanation=f"Ошибка benchmark: {exc}",
            )
        except FileNotFoundError:
            return RuntimeVerificationResult(
                could_test=False,
                explanation="Компилятор (g++/clang++) не найден на этой системе",
            )
        except Exception as exc:
            logger.warning("Runtime verification error", exc_info=True)
            return RuntimeVerificationResult(
                could_test=False,
                explanation=f"Неожиданная ошибка: {exc}",
            )

        # ── 2. Разбираем результат ────────────────────────────────────
        if not result.get("success"):
            return RuntimeVerificationResult(
                could_test=False,
                explanation=result.get("error", "Неизвестная ошибка"),
            )

        details = result.get("results", [])
        if not details:
            sanitizer_details = result.get("sanitizers", [])
            if (
                result.get("failure_stage") == "sanitizer_correctness"
                and isinstance(sanitizer_details, list)
                and sanitizer_details
            ):
                sizes: list[SizeResult] = []
                total_mismatches = 0
                max_diff = 0.0
                for item in sanitizer_details:
                    if not isinstance(item, dict):
                        continue
                    mis = int(item.get("mismatches", 0))
                    diff = float(item.get("max_abs_diff", 0.0))
                    total_mismatches += mis
                    max_diff = max(max_diff, diff)
                    sizes.append(SizeResult(
                        config=str(item.get("config", "sanitizer")),
                        compiled=True,
                        ran=True,
                        passed=bool(item.get("valid", False)),
                        mismatches=mis,
                        max_abs_diff=diff,
                    ))
                return RuntimeVerificationResult(
                    passed=False,
                    could_test=True,
                    sizes=sizes,
                    mismatches=total_mismatches,
                    max_abs_diff=max_diff,
                    explanation=(
                        "Граничная проверка под sanitizer обнаружила различие: "
                        f"{total_mismatches} несовпадений, "
                        f"max_abs_diff={max_diff:.2e}"
                    ),
                )
            return RuntimeVerificationResult(
                could_test=False,
                explanation="Нет результатов компиляции (нет компилятора?)",
            )

        sizes: list[SizeResult] = []
        total_mismatches = 0
        max_diff = 0.0
        all_passed = True

        for item in details:
            is_valid = bool(item.get("valid", False))
            if not is_valid:
                all_passed = False

            mis = int(item.get("mismatches", 0))
            diff = float(item.get("max_abs_diff", 0.0))
            total_mismatches += mis
            max_diff = max(max_diff, diff)

            sizes.append(SizeResult(
                config=str(item.get("config", "?")),
                compiled=True,
                ran=True,
                passed=is_valid,
                mismatches=mis,
                max_abs_diff=diff,
            ))

        return RuntimeVerificationResult(
            passed=all_passed,
            could_test=True,
            sizes=sizes,
            mismatches=total_mismatches,
            max_abs_diff=max_diff,
            explanation=(
                "✓ Все выходы совпали (runtime проверка пройдена)"
                if all_passed
                else f"✗ {total_mismatches} несовпадений, "
                     f"max_abs_diff={max_diff:.2e}"
            ),
        )
