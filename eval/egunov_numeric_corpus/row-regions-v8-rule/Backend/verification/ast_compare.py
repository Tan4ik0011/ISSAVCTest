"""ASTComparator — структурное сравнение двух LoopIR.

Сравнивает оригинальную и оптимизированную версии на уровне
промежуточного представления (LoopIR), а не на уровне текста.
Позволяет ответить на вопрос: «сохранила ли оптимизация структуру циклов?»
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..ast.ir import FunctionIR, LoopInfo, LoopKind, MemoryAccessInfo


@dataclass(slots=True)
class ASTDiff:
    """Различие между двумя AST."""
    path: str = ""                           # где в дереве
    property_name: str = ""                  # что изменилось
    original_value: str = ""
    optimized_value: str = ""
    severity: str = "info"                   # "info", "warning", "error"
    explanation: str = ""


@dataclass(slots=True)
class ASTComparisonResult:
    """Результат сравнения двух AST."""
    equivalent: bool = True
    diffs: list[ASTDiff] = field(default_factory=list)
    similarity: float = 1.0                  # 0.0–1.0

    def add_diff(self, diff: ASTDiff) -> None:
        self.diffs.append(diff)
        if diff.severity == "error":
            self.equivalent = False
        self._recalc_similarity()

    def _recalc_similarity(self) -> None:
        penalty = sum(
            0.3 if d.severity == "error" else 0.1 if d.severity == "warning" else 0.02
            for d in self.diffs
        )
        self.similarity = max(0.0, 1.0 - penalty)


class ASTComparator:
    """Сравнивает оригинальный и оптимизированный FunctionIR.

    Usage:
        comparator = ASTComparator()
        result = comparator.compare(original_ir, optimized_ir)
    """

    def compare(
        self,
        original: FunctionIR,
        optimized: FunctionIR,
    ) -> ASTComparisonResult:
        """Сравнить две функции."""
        result = ASTComparisonResult()

        # Сигнатура должна совпадать
        if original.signature.name != optimized.signature.name:
            result.add_diff(ASTDiff(
                path="function",
                property_name="name",
                original_value=original.signature.name,
                optimized_value=optimized.signature.name,
                severity="error",
                explanation="Имя функции изменилось — это разные функции",
            ))

        if len(original.signature.pointers) != len(optimized.signature.pointers):
            result.add_diff(ASTDiff(
                path="signature",
                property_name="pointers",
                original_value=str(len(original.signature.pointers)),
                optimized_value=str(len(optimized.signature.pointers)),
                severity="error",
                explanation="Количество pointer-параметров изменилось",
            ))

        # Сравниваем циклы
        for orig_loop in original.loops:
            # Ищем соответствующий цикл в оптимизированной версии
            opt_loop = self._find_corresponding_loop(orig_loop, optimized.loops)
            if opt_loop:
                self._compare_loops(orig_loop, opt_loop, result)
            else:
                result.add_diff(ASTDiff(
                    path=orig_loop.id,
                    property_name="exists",
                    original_value=orig_loop.source_text[:50],
                    optimized_value="(удалён)",
                    severity="error",
                    explanation="Цикл удалён оптимизацией",
                ))

        return result

    def _find_corresponding_loop(
        self,
        orig: LoopInfo,
        candidates: list[LoopInfo],
    ) -> LoopInfo | None:
        """Найти соответствующий цикл в оптимизированной версии."""
        for c in candidates:
            if c.induction_var == orig.induction_var:
                return c
            # Проверяем вложенные
            if c.nested:
                found = self._find_corresponding_loop(orig, c.nested)
                if found:
                    return found
        return None

    def _compare_loops(
        self,
        orig: LoopInfo,
        opt: LoopInfo,
        result: ASTComparisonResult,
    ) -> None:
        """Сравнить два цикла."""
        # Индукционная переменная
        if orig.induction_var != opt.induction_var:
            result.add_diff(ASTDiff(
                path=orig.id,
                property_name="induction_var",
                original_value=orig.induction_var,
                optimized_value=opt.induction_var,
                severity="warning",
                explanation="Имя индукционной переменной изменилось",
            ))

        # Границы
        if (orig.lower and opt.lower and orig.lower.expr != opt.lower.expr):
            result.add_diff(ASTDiff(
                path=orig.id,
                property_name="lower_bound",
                original_value=orig.lower.expr,
                optimized_value=opt.lower.expr,
                severity="info",
                explanation="Нижняя граница изменилась (возможно, peeling)",
            ))

        if (orig.upper and opt.upper and orig.upper.expr != opt.upper.expr):
            # Это может быть законно (peeling, tiling) или ошибкой
            result.add_diff(ASTDiff(
                path=orig.id,
                property_name="upper_bound",
                original_value=orig.upper.expr,
                optimized_value=opt.upper.expr,
                severity="warning",
                explanation="Верхняя граница изменилась — проверьте корректность",
            ))

        # Шаг
        if orig.step != opt.step:
            result.add_diff(ASTDiff(
                path=orig.id,
                property_name="step",
                original_value=str(orig.step),
                optimized_value=str(opt.step),
                severity="error" if abs(opt.step) > 1 and orig.depth() == 1 else "warning",
                explanation=(
                    "Шаг цикла изменился с 1 на N. "
                    "Для 2D стена: внешний цикл (y) должен оставаться stride=1." if orig.depth() == 1
                    else "Шаг цикла изменился."
                ),
            ))

        # Форма цикла
        if orig.shape != opt.shape:
            result.add_diff(ASTDiff(
                path=orig.id,
                property_name="shape",
                original_value=str(orig.shape),
                optimized_value=str(opt.shape),
                severity="info",
                explanation="Форма цикла изменилась (tiling/collapse)",
            ))

        # Количество вложенных циклов
        if len(orig.nested) != len(opt.nested):
            result.add_diff(ASTDiff(
                path=orig.id,
                property_name="nest_depth",
                original_value=str(len(orig.nested)),
                optimized_value=str(len(opt.nested)),
                severity="info",
                explanation="Глубина вложенности изменилась",
            ))

        # Сравниваем обращения к памяти
        self._compare_accesses(orig, opt, result)

    def _compare_accesses(
        self,
        orig: LoopInfo,
        opt: LoopInfo,
        result: ASTComparisonResult,
    ) -> None:
        """Сравнить паттерны доступа к памяти."""
        orig_vars = {a.variable for a in orig.memory_accesses}
        opt_vars = {a.variable for a in opt.memory_accesses}

        added = opt_vars - orig_vars
        removed = orig_vars - opt_vars

        for var in added:
            result.add_diff(ASTDiff(
                path=orig.id,
                property_name=f"access_{var}",
                original_value="(отсутствует)",
                optimized_value=f"добавлен доступ к {var}",
                severity="warning",
                explanation=f"Оптимизация добавила обращение к {var}",
            ))

        for var in removed:
            result.add_diff(ASTDiff(
                path=orig.id,
                property_name=f"access_{var}",
                original_value=f"был доступ к {var}",
                optimized_value="(удалён)",
                severity="error",
                explanation=f"Оптимизация убрала обращение к {var} — возможна потеря данных",
            ))
