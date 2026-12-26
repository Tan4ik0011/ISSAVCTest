"""Compare extracted dependence summaries; this is structural diagnostic data, not a proof of C++ equivalence."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..ast.data_flow import DataFlowGraph


@dataclass(slots=True)
class DFGDiff:
    """One difference between two data-flow graphs."""
    path: str = ""
    property_name: str = ""
    original_value: str = ""
    optimized_value: str = ""
    severity: str = "info"
    explanation: str = ""


@dataclass(slots=True)
class DFGComparisonResult:
    equivalent: bool = True
    diffs: list[DFGDiff] = field(default_factory=list)
    similarity: float = 1.0

    def add_diff(self, diff: DFGDiff) -> None:
        self.diffs.append(diff)
        if diff.severity == "error":
            self.equivalent = False
        penalty = 0.3 if diff.severity == "error" else 0.1 if diff.severity == "warning" else 0.02
        self.similarity = max(0.0, self.similarity - penalty)


class DataFlowComparator:
    """Compare original and rewritten DataFlowGraph.

    Matching extracted dependencies is a diagnostic signal. Runtime checking
    and transformation-specific preconditions are still required.
    """

    def compare(self, original: DataFlowGraph, optimized: DataFlowGraph) -> DFGComparisonResult:
        result = DFGComparisonResult()

        # Compare dependence list lengths
        orig_deps = getattr(original, "dependences", [])
        opt_deps = getattr(optimized, "dependences", [])
        if isinstance(orig_deps, list) and isinstance(opt_deps, list):
            if len(orig_deps) != len(opt_deps):
                result.add_diff(DFGDiff(
                    path="dependences",
                    property_name="count",
                    original_value=str(len(orig_deps)),
                    optimized_value=str(len(opt_deps)),
                    severity="warning",
                    explanation="Количество зависимостей изменилось",
                ))

            # Compare individual dependences — ignore source_loop_id since
            # rewritten code lives in a different temp file with different lines.
            # We compare (kind, variable, distance) tuples only.
            def _key(dep):
                return (getattr(getattr(dep, "kind", None), "name", ""),
                        getattr(dep, "variable", ""),
                        str(getattr(dep, "distance", 0)))

            orig_keys = {_key(d) for d in orig_deps}
            opt_keys = {_key(d) for d in opt_deps}

            added = opt_keys - orig_keys
            removed = orig_keys - opt_keys

            for k in added:
                result.add_diff(DFGDiff(
                    path="dependences",
                    property_name="added_dep",
                    original_value="(none)",
                    optimized_value=str(k),
                    severity="warning" if "REDUCTION" in str(k) else "error",
                    explanation="Новая зависимость в оптимизированном коде",
                ))
            for k in removed:
                result.add_diff(DFGDiff(
                    path="dependences",
                    property_name="removed_dep",
                    original_value=str(k),
                    optimized_value="(none)",
                    severity="error",
                    explanation="Зависимость удалена — возможна потеря семантики",
                ))

        # Compare pointer swap state
        orig_swap = getattr(original, "has_pointer_swap", False)
        opt_swap = getattr(optimized, "has_pointer_swap", False)
        if orig_swap != opt_swap:
            result.add_diff(DFGDiff(
                path="pointer_swap",
                property_name="has_pointer_swap",
                original_value=str(orig_swap),
                optimized_value=str(opt_swap),
                severity="info",
                explanation="Pointer-swap статус изменился (ожидаемо для Jacobi-style)",
            ))

        # Compare loop-carried dependence (normalize loop_id — strip file path)
        def _strip_file(lid: str) -> str:
            return lid.split(".cpp:")[-1].split("):")[-1] if lid else lid

        orig_lc = {_strip_file(k): v for k, v in getattr(original, "_loop_carried", {}).items()}
        opt_lc = {_strip_file(k): v for k, v in getattr(optimized, "_loop_carried", {}).items()}
        all_loop_ids = set(orig_lc.keys()) | set(opt_lc.keys())
        for lid in sorted(all_loop_ids):
            ov = orig_lc.get(lid, False)
            nv = opt_lc.get(lid, False)
            if ov != nv:
                result.add_diff(DFGDiff(
                    path=f"loop_carried/{lid}",
                    property_name="has_loop_carried",
                    original_value=str(ov),
                    optimized_value=str(nv),
                    severity="error" if (ov and not nv) else "warning",
                    explanation=(
                        "Цикл потерял loop-carried зависимость" if ov and not nv
                        else "У цикла появилась loop-carried зависимость"
                    ),
                ))

        return result
