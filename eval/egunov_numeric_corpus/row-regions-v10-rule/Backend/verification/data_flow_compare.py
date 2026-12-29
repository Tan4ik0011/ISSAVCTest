"""DataFlowComparator — семантическое сравнение графов потока данных.

Сравнивает data-flow графы оригинальной и оптимизированной версий.
Если графы изоморфны (с точностью до переименования переменных),
то оптимизация сохраняет семантику.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..ast.data_flow import DataFlowGraph, DataFlowNode, DependenceInfo, DependenceKind


@dataclass(slots=True)
class DFGDiff:
    """Различие между двумя DFG."""
    description: str = ""
    severity: str = "info"
    original_detail: str = ""
    optimized_detail: str = ""


@dataclass(slots=True)
class DFGComparisonResult:
    """Результат сравнения двух DFG."""
    equivalent: bool = True
    diffs: list[DFGDiff] = field(default_factory=list)
    similarity: float = 1.0

    def add_diff(self, diff: DFGDiff) -> None:
        self.diffs.append(diff)
        if diff.severity == "error":
            self.equivalent = False

    def explain(self) -> str:
        if self.equivalent:
            return "✓ Data-flow графы эквивалентны"
        reasons = [d.description for d in self.diffs if d.severity == "error"]
        return f"✗ Data-flow различается: {'; '.join(reasons[:3])}"


class DataFlowComparator:
    """Сравнивает data-flow графы оригинальной и оптимизированной функций.

    Проверяет:
    1. Те же переменные читаются и пишутся
    2. Те же зависимости между переменными
    3. Pointer swap не добавлен и не удалён (если он был)
    """

    def compare(
        self,
        original: DataFlowGraph,
        optimized: DataFlowGraph,
    ) -> DFGComparisonResult:
        result = DFGComparisonResult()

        # 1. Сравниваем наборы переменных
        orig_vars = set()
        for node in original.nodes:
            orig_vars.add(node.variable)
        opt_vars = set()
        for node in optimized.nodes:
            opt_vars.add(node.variable)

        added = opt_vars - orig_vars
        removed = orig_vars - opt_vars

        if added:
            result.add_diff(DFGDiff(
                description=f"Добавлены переменные: {', '.join(added)}",
                severity="warning",
                original_detail="нет",
                optimized_detail=str(added),
            ))
        if removed:
            result.add_diff(DFGDiff(
                description=f"Удалены переменные: {', '.join(removed)}",
                severity="error",
                original_detail=str(removed),
                optimized_detail="нет",
            ))

        # 2. Сравниваем наборы зависимостей
        orig_deps = set()
        for d in original.dependences:
            orig_deps.add((d.kind.name, d.source_var, d.sink_var, d.is_loop_carried))

        opt_deps = set()
        for d in optimized.dependences:
            opt_deps.add((d.kind.name, d.source_var, d.sink_var, d.is_loop_carried))

        added_deps = opt_deps - orig_deps
        removed_deps = orig_deps - opt_deps

        for dep in added_deps:
            if dep[0] == "POINTER_SWAP":
                result.add_diff(DFGDiff(
                    description=f"Добавлен pointer swap ({dep[1]}, {dep[2]})",
                    severity="warning",
                    original_detail="нет",
                    optimized_detail=str(dep),
                ))
            else:
                result.add_diff(DFGDiff(
                    description=f"Добавлена зависимость {dep[0]} ({dep[1]}→{dep[2]})",
                    severity="warning",
                ))

        for dep in removed_deps:
            if dep[0] in ("FLOW", "OUTPUT"):
                result.add_diff(DFGDiff(
                    description=f"Удалена true-зависимость {dep[0]} ({dep[1]}→{dep[2]})",
                    severity="error",
                    original_detail=str(dep),
                    optimized_detail="нет",
                ))

        # 3. Pointer swap
        if original.has_pointer_swap and not optimized.has_pointer_swap:
            result.add_diff(DFGDiff(
                description="Pointer swap был в оригинале, но удалён в оптимизации",
                severity="error",
            ))
        if not original.has_pointer_swap and optimized.has_pointer_swap:
            result.add_diff(DFGDiff(
                description="Pointer swap добавлен в оптимизации, хотя в оригинале его не было",
                severity="error",
            ))

        return result
