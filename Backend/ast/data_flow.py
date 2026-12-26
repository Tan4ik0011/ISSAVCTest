"""DataFlowAnalyzer — строит граф потока данных из LoopIR и детектирует
зависимости между итерациями: RAW (flow), WAR (anti), WAW (output),
reduction, pointer swap, recurrence.

В отличие от regex-эвристик, data-flow анализ работает на структурированном
LoopIR и даёт формальные результаты, которые inference engine использует
для принятия решений.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .ir import (
    AccessPatternKind,
    AccessType,
    DependenceKind,
    FunctionIR,
    LoopInfo,
    LoopShape,
    MemoryAccessInfo,
    MemoryRegionKind,
    ScalarUpdateInfo,
)


@dataclass(slots=True)
class DependenceInfo:
    """Одна зависимость между обращениями."""
    kind: DependenceKind = DependenceKind.UNKNOWN
    source_var: str = ""
    sink_var: str = ""
    source_loop_id: str = ""
    sink_loop_id: str = ""
    distance: int = 0               # 0 = intra-iteration, >0 = loop-carried
    loop_level: int = 0
    is_loop_carried: bool = False
    reduction_op: str = ""
    is_scalar: bool = False
    reason: str = ""


@dataclass(slots=True)
class DataFlowNode:
    """Узел графа потока данных."""
    variable: str
    access: MemoryAccessInfo
    loop_id: str
    statement_idx: int = 0
    # Ссылки на связанные узлы
    definitions: list[DataFlowNode] = field(default_factory=list)
    uses: list[DataFlowNode] = field(default_factory=list)


@dataclass(slots=True)
class DataFlowGraph:
    """Граф потока данных для одной функции."""
    nodes: list[DataFlowNode] = field(default_factory=list)
    dependences: list[DependenceInfo] = field(default_factory=list)
    has_pointer_swap: bool = False
    swap_variables: tuple[str, str, str] = ("", "", "")  # a, b, tmp
    # Группировки
    reads_per_variable: dict[str, list[DataFlowNode]] = field(default_factory=dict)
    writes_per_variable: dict[str, list[DataFlowNode]] = field(default_factory=dict)
    per_loop_nodes: dict[str, list[DataFlowNode]] = field(default_factory=dict)
    per_loop_dependences: dict[str, list[DependenceInfo]] = field(default_factory=dict)
    scalar_reductions: dict[str, list[ScalarUpdateInfo]] = field(default_factory=dict)
    scalar_recurrences: dict[str, list[ScalarUpdateInfo]] = field(default_factory=dict)

    def has_dependence(self, kind: DependenceKind) -> bool:
        return any(d.kind == kind for d in self.dependences)

    def has_loop_carried(self, loop_id: str | None = None) -> bool:
        """True если есть loop-carried dependence (кроме POINTER_SWAP)."""
        dependences = (
            self.per_loop_dependences.get(loop_id, [])
            if loop_id else self.dependences
        )
        return any(
            d.is_loop_carried
            and d.kind not in (DependenceKind.POINTER_SWAP, DependenceKind.REDUCTION)
            for d in dependences
        )

    def dependences_for_loop(self, loop_id: str) -> list[DependenceInfo]:
        return self.per_loop_dependences.get(loop_id, [])

    def nodes_for_loop(self, loop_id: str) -> list[DataFlowNode]:
        return self.per_loop_nodes.get(loop_id, [])


class DataFlowAnalyzer:
    """Строит DataFlowGraph из FunctionIR.

    Usage:
        analyzer = DataFlowAnalyzer(func_ir)
        dfg = analyzer.analyze()
    """

    def __init__(self, func_ir: FunctionIR):
        self.func_ir = func_ir
        self.dfg = DataFlowGraph()

    def analyze(self) -> DataFlowGraph:
        """Главная точка входа: построить граф потока данных."""
        self._build_nodes()
        self._detect_dependences()
        self._analyze_scalar_flows()
        self._detect_pointer_swap()
        return self.dfg

    def _build_nodes(self) -> None:
        """Построить узлы графа из всех обращений к памяти."""
        idx = 0
        for loop in self.func_ir.loops:
            self._walk_loop(loop, idx)

    def _walk_loop(self, loop: LoopInfo, idx: int) -> int:
        """Рекурсивно обойти цикл и собрать обращения."""
        current = idx
        for access in loop.memory_accesses:
            node = DataFlowNode(
                variable=access.variable,
                access=access,
                loop_id=loop.id,
                statement_idx=access.statement_idx or current,
            )
            self.dfg.nodes.append(node)
            self.dfg.per_loop_nodes.setdefault(loop.id, []).append(node)
            if self._writes(access):
                self.dfg.writes_per_variable.setdefault(
                    access.variable, []
                ).append(node)
            if self._reads(access):
                self.dfg.reads_per_variable.setdefault(
                    access.variable, []
                ).append(node)
            current += 1

        for child in loop.nested:
            current = self._walk_loop(child, current)

        return current

    def _detect_dependences(self) -> None:
        """Детектировать зависимости между обращениями."""
        for loop in self.func_ir.loops:
            self._detect_dependences_in_loop(loop)

    def _detect_dependences_in_loop(self, loop: LoopInfo) -> None:
        """Анализ зависимостей внутри одного цикла и его вложенных."""
        accesses = self._collect_accesses(loop)

        for i, a1 in enumerate(accesses):
            for a2 in accesses[i:]:
                if not self._may_alias(a1, a2):
                    continue
                dep = self._check_dependence(a1, a2, loop)
                if dep:
                    self._add_dependence(dep)

        for child in loop.nested:
            self._detect_dependences_in_loop(child)

    def _add_dependence(self, dep: DependenceInfo) -> None:
        self.dfg.dependences.append(dep)
        if dep.source_loop_id:
            self.dfg.per_loop_dependences.setdefault(dep.source_loop_id, []).append(dep)

    def _collect_accesses(self, loop: LoopInfo) -> list[MemoryAccessInfo]:
        """Собрать все обращения в цикле (включая вложенные)."""
        result = list(loop.memory_accesses)
        for child in loop.nested:
            result.extend(self._collect_accesses(child))
        return result

    def _may_alias(self, a1: MemoryAccessInfo, a2: MemoryAccessInfo) -> bool:
        r1 = self._region_for_access(a1)
        r2 = self._region_for_access(a2)
        n1 = r1.name if r1 else (a1.memory_region or a1.variable)
        n2 = r2.name if r2 else (a2.memory_region or a2.variable)
        same_region = n1 and n1 == n2

        if same_region:
            # Range-based check: если byte_offset_range не пересекаются → не alias
            if not self._ranges_may_overlap(a1, a2):
                return False
            return True

        k1 = r1.kind if r1 else a1.region_kind
        k2 = r2.kind if r2 else a2.region_kind

        if MemoryRegionKind.LOCAL_BUFFER in {k1, k2}:
            return False

        if k1 == k2 == MemoryRegionKind.POINTER_PARAM:
            if r1 and r2 and r1.is_restrict and r2.is_restrict:
                return False
            return True

        if MemoryRegionKind.POINTER_PARAM in {k1, k2}:
            return True

        return False

    @staticmethod
    def _ranges_may_overlap(a1: MemoryAccessInfo, a2: MemoryAccessInfo) -> bool:
        """Проверить, могут ли пересекаться byte_offset_range двух доступов
        к одной области памяти. Если оба range числовые и не пересекаются → False.
        Иначе → True (conservative: не можем доказать непересечение)."""
        b1 = getattr(a1, "byte_offset_range", None)
        b2 = getattr(a2, "byte_offset_range", None)
        if b1 is not None and b2 is not None:
            # [start1, end1] vs [start2, end2]
            start1, end1 = b1
            start2, end2 = b2
            if end1 < start2 or end2 < start1:
                return False  # ranges are disjoint
        return True  # can't prove non-overlap

    def _region_for_access(self, access: MemoryAccessInfo):
        name = access.memory_region or access.variable.split(".", 1)[0]
        return self.func_ir.memory_regions.get(name)

    @staticmethod
    def _reads(access: MemoryAccessInfo) -> bool:
        return access.access_type in (AccessType.READ, AccessType.READ_WRITE)

    @staticmethod
    def _writes(access: MemoryAccessInfo) -> bool:
        return access.access_type in (AccessType.WRITE, AccessType.READ_WRITE)

    def _alias_reason(self, a1: MemoryAccessInfo, a2: MemoryAccessInfo) -> str:
        r1 = self._region_for_access(a1)
        r2 = self._region_for_access(a2)
        n1 = r1.name if r1 else (a1.memory_region or a1.variable)
        n2 = r2.name if r2 else (a2.memory_region or a2.variable)
        if n1 == n2:
            return "same_memory_region"
        if (
            (r1 and r1.kind == MemoryRegionKind.POINTER_PARAM)
            and (r2 and r2.kind == MemoryRegionKind.POINTER_PARAM)
        ):
            return "possible_pointer_param_alias"
        return "possible_alias"

    def _check_dependence(
        self,
        a1: MemoryAccessInfo,
        a2: MemoryAccessInfo,
        loop: LoopInfo,
    ) -> DependenceInfo | None:
        """Проверить пару обращений на зависимость.
        Вычисляет точное dependence distance для аффинных индексов.
        Для loop-carried зависимостей (distance > 0) line check не применяется,
        т.к. зависимость跨度ит итерации, а не строки."""
        dist = self._compute_distance(a1, a2, loop)
        is_lc = dist is not None and dist > 0
        on_diff_line = a1.line != a2.line  # разные строки → intra-iteration ordering
        alias_reason = self._alias_reason(a1, a2)

        # READ_WRITE describes one statement's load/store, not a reduction.
        # Distinct affine elements have only an intra-iteration self edge;
        # repeated or unproved addresses must remain a blocking dependence.
        # Scalar reductions are classified separately from AST update facts.
        if a1 is a2 and a1.access_type == AccessType.READ_WRITE:
            coeff = None
            affine = a1.affine
            if loop.induction_var:
                if affine and affine.is_affine:
                    try:
                        coeff = int(affine.terms.get(loop.induction_var, "0"), 0)
                    except (TypeError, ValueError):
                        pass
                if coeff is None:
                    coeff, _ = self._affine_pair(a1, loop.induction_var)
            unknown = coeff is None
            carried = unknown or coeff == 0
            return DependenceInfo(
                kind=DependenceKind.UNKNOWN if unknown else DependenceKind.FLOW,
                source_var=a1.variable,
                sink_var=a2.variable,
                source_loop_id=loop.id,
                sink_loop_id=loop.id,
                distance=1 if coeff == 0 else 0,
                loop_level=loop.depth() if carried else 0,
                is_loop_carried=carried,
                reason=("unproved_update_index" if unknown else
                        "repeated_location_update" if carried else "elementwise_update"),
            )

        # Read after Write (RAW) — flow dependence
        # Может быть loop-carried (a[i] = a[i-1]) или intra-iteration (a[i+1] = a[i])
        if self._writes(a1) and self._reads(a2):
            if on_diff_line or is_lc:
                d = dist if dist is not None else 0
                return DependenceInfo(
                    kind=DependenceKind.FLOW,
                    source_var=a1.variable,
                    sink_var=a2.variable,
                    source_loop_id=loop.id,
                    sink_loop_id=loop.id,
                    distance=d,
                    loop_level=loop.depth() if is_lc else 0,
                    is_loop_carried=is_lc,
                    reason=alias_reason,
                )

        # Write after Read (WAR) — anti-dependence
        if self._reads(a1) and self._writes(a2):
            if on_diff_line or is_lc:
                d = dist if dist is not None else 0
                return DependenceInfo(
                    kind=DependenceKind.ANTI,
                    source_var=a1.variable,
                    sink_var=a2.variable,
                    source_loop_id=loop.id,
                    sink_loop_id=loop.id,
                    distance=d,
                    loop_level=loop.depth() if is_lc else 0,
                    is_loop_carried=is_lc,
                    reason=alias_reason,
                )

        # Write after Write (WAW) — output dependence
        if self._writes(a1) and self._writes(a2):
            if on_diff_line or is_lc:
                d = dist if dist is not None else 0
                return DependenceInfo(
                    kind=DependenceKind.OUTPUT,
                    source_var=a1.variable,
                    sink_var=a2.variable,
                    source_loop_id=loop.id,
                    sink_loop_id=loop.id,
                    distance=d,
                    loop_level=loop.depth() if is_lc else 0,
                    is_loop_carried=is_lc,
                    reason=alias_reason,
                )

        return None

    def _analyze_scalar_flows(self) -> None:
        """Classify scalar loop-carried updates using SSA-lite def-use facts."""
        for loop in self.func_ir.loops:
            self._analyze_scalar_flows_in_loop(loop)

    def _analyze_scalar_flows_in_loop(self, loop: LoopInfo) -> None:
        updates_by_target: dict[str, list[ScalarUpdateInfo]] = {}
        for update in loop.scalar_updates:
            updates_by_target.setdefault(update.target, []).append(update)

        for target, updates in updates_by_target.items():
            reduction_ops = {
                update.reduction_op
                for update in updates
                if update.reduction_op
            }
            has_mixed_ops = len(reduction_ops) > 1
            for update in updates:
                if not update.reads_previous_value:
                    continue

                escaping_uses = [
                    use for use in loop.scalar_uses
                    if use.variable == target
                    and use.role in {"memory_write_rhs", "memory_index"}
                    and use.statement_idx >= update.statement_idx
                ]
                update.escapes_to_memory = bool(escaping_uses)

                if update.is_reduction_candidate and not has_mixed_ops and not escaping_uses:
                    update.is_true_reduction = True
                    self.dfg.scalar_reductions.setdefault(loop.id, []).append(update)
                    self._add_dependence(
                        DependenceInfo(
                            kind=DependenceKind.REDUCTION,
                            source_var=target,
                            sink_var=target,
                            source_loop_id=loop.id,
                            sink_loop_id=loop.id,
                            distance=1,
                            loop_level=loop.depth(),
                            is_loop_carried=True,
                            reduction_op=update.reduction_op,
                            is_scalar=True,
                            reason="scalar_reduction",
                        )
                    )
                    continue

                update.is_true_reduction = False
                if escaping_uses:
                    update.blocking_reason = "scalar_used_by_memory_write"
                elif has_mixed_ops:
                    update.blocking_reason = "mixed_reduction_ops"
                else:
                    update.blocking_reason = "not_reduction"
                self.dfg.scalar_recurrences.setdefault(loop.id, []).append(update)
                self._add_dependence(
                    DependenceInfo(
                        kind=DependenceKind.FLOW,
                        source_var=target,
                        sink_var=target,
                        source_loop_id=loop.id,
                        sink_loop_id=loop.id,
                        distance=1,
                        loop_level=loop.depth(),
                        is_loop_carried=True,
                        is_scalar=True,
                        reason=update.blocking_reason,
                    )
                )

        for child in loop.nested:
            self._analyze_scalar_flows_in_loop(child)

    @staticmethod
    def _extract_affine(expr: str, iv: str) -> tuple[int | None, int | None]:
        """Извлечь коэффициент и смещение аффинного выражения вида K*iv + L.
        Возвращает (coeff, offset) или (None, None) если не аффинное.
        Примеры: 'i' → (1,0), 'i-2' → (1,-2), '4*i+3' → (4,3), 'j' → (0,0) для iv=i.
        """
        def _int(s: str) -> int | None:
            try:
                return int(s.strip(), 0)
            except (ValueError, TypeError):
                return None

        s = expr.strip()
        ive = re.escape(iv)

        # --- Simple forms ---
        if re.fullmatch(rf'{ive}', s):
            return (1, 0)
        # -iv
        if re.fullmatch(rf'-{ive}', s):
            return (-1, 0)

        # iv ± K
        m = re.fullmatch(rf'{ive}\s*\+\s*(\d+)', s)
        if m: return (1, int(m.group(1)))
        m = re.fullmatch(rf'{ive}\s*\-\s*(\d+)', s)
        if m: return (1, -int(m.group(1)))
        m = re.fullmatch(rf'(\d+)\s*\+\s*{ive}', s)
        if m: return (1, int(m.group(1)))
        # K - iv
        m = re.fullmatch(rf'(\d+)\s*\-\s*{ive}', s)
        if m: return (-1, int(m.group(1)))

        # --- K*iv, iv*K, -K*iv, iv*(-K) ---
        m = re.fullmatch(rf'(\d+)\s*\*\s*{ive}', s)
        if m: return (int(m.group(1)), 0)
        m = re.fullmatch(rf'{ive}\s*\*\s*(\d+)', s)
        if m: return (int(m.group(1)), 0)
        m = re.fullmatch(rf'-(\d+)\s*\*\s*{ive}', s)
        if m: return (-int(m.group(1)), 0)
        m = re.fullmatch(rf'{ive}\s*\*\s*\(-(\d+)\)', s)
        if m: return (-int(m.group(1)), 0)

        # --- (iv ± K) * N  and  N * (iv ± K) ---
        m = re.fullmatch(rf'\(\s*{ive}\s*\+\s*(\d+)\s*\)\s*\*\s*(\d+)', s)
        if m: return (int(m.group(2)), int(m.group(2)) * int(m.group(1)))
        m = re.fullmatch(rf'(\d+)\s*\*\s*\(\s*{ive}\s*\+\s*(\d+)\s*\)', s)
        if m: return (int(m.group(1)), int(m.group(1)) * int(m.group(2)))
        m = re.fullmatch(rf'\(\s*{ive}\s*\-\s*(\d+)\s*\)\s*\*\s*(\d+)', s)
        if m: return (int(m.group(2)), -int(m.group(2)) * int(m.group(1)))
        m = re.fullmatch(rf'(\d+)\s*\*\s*\(\s*{ive}\s*\-\s*(\d+)\s*\)', s)
        if m: return (int(m.group(1)), -int(m.group(1)) * int(m.group(2)))
        # N * (-K + iv)  /  N * (iv - K)
        m = re.fullmatch(rf'(\d+)\s*\*\s*\(\s*-(\d+)\s*\+\s*{ive}\s*\)', s)
        if m: return (int(m.group(1)), -int(m.group(1)) * int(m.group(2)))

        # --- K*iv + L, iv*K + L ---
        m = re.fullmatch(rf'(\d+)\s*\*\s*{ive}\s*\+\s*(\d+)', s)
        if m: return (int(m.group(1)), int(m.group(2)))
        m = re.fullmatch(rf'{ive}\s*\*\s*(\d+)\s*\+\s*(\d+)', s)
        if m: return (int(m.group(1)), int(m.group(2)))
        m = re.fullmatch(rf'(\d+)\s*\+\s*{ive}\s*\*\s*(\d+)', s)
        if m: return (int(m.group(2)), int(m.group(1)))
        # K + L*iv
        m = re.fullmatch(rf'(\d+)\s*\+\s*(\d+)\s*\*\s*{ive}', s)
        if m: return (int(m.group(2)), int(m.group(1)))
        # -K*iv + L
        m = re.fullmatch(rf'-(\d+)\s*\*\s*{ive}\s*\+\s*(\d+)', s)
        if m: return (-int(m.group(1)), int(m.group(2)))
        m = re.fullmatch(rf'(\d+)\s*\+\s*-(\d+)\s*\*\s*{ive}', s)
        if m: return (-int(m.group(2)), int(m.group(1)))

        # --- K*iv - L, iv*K - L ---
        m = re.fullmatch(rf'(\d+)\s*\*\s*{ive}\s*\-\s*(\d+)', s)
        if m: return (int(m.group(1)), -int(m.group(2)))
        m = re.fullmatch(rf'{ive}\s*\*\s*(\d+)\s*\-\s*(\d+)', s)
        if m: return (int(m.group(1)), -int(m.group(2)))
        # -K*iv - L
        m = re.fullmatch(rf'-(\d+)\s*\*\s*{ive}\s*\-\s*(\d+)', s)
        if m: return (-int(m.group(1)), -int(m.group(2)))

        # --- Canonical form "coeff * iv + offset" with symbolic coeff ---
        # Check if we can extract at least the sign and numeric offset
        m = re.fullmatch(rf'(-?\w+)\s*\*\s*{ive}\s*\+\s*(-?\d+)', s)
        if m:
            coeff_str = m.group(1)
            c = _int(coeff_str)
            if c is not None:
                return (c, int(m.group(2)))
            return (None, None)  # symbolic coeff
        m = re.fullmatch(rf'(-?\w+)\s*\*\s*{ive}\s*\-\s*(\d+)', s)
        if m:
            coeff_str = m.group(1)
            c = _int(coeff_str)
            if c is not None:
                return (c, -int(m.group(2)))
            return (None, None)

        # --- L - K*iv ---
        m = re.fullmatch(rf'(\d+)\s*\-\s*(\d+)\s*\*\s*{ive}', s)
        if m: return (-int(m.group(2)), int(m.group(1)))

        # iv не участвует — константа или другая переменная
        if iv not in s:
            return (0, None)
        return (None, None)

    @staticmethod
    def _compute_distance(
        a1: MemoryAccessInfo, a2: MemoryAccessInfo, loop: LoopInfo
    ) -> int | None:
        """Вычислить dependence distance между двумя обращениями.
        Для аффинных выражений K*iv+La и K*iv+Lb:
          distance = (Lb - La) / abs(K)
        Возвращает None если выражения не аффинные или iv разный.
        """
        iv = loop.induction_var
        if not iv:
            return None
        coeff1, off1 = DataFlowAnalyzer._affine_pair(a1, iv)
        coeff2, off2 = DataFlowAnalyzer._affine_pair(a2, iv)
        if coeff1 is None or coeff2 is None:
            return None
        # Если iv не участвует — distance неопределён
        if coeff1 == 0 and coeff2 == 0:
            return None
        # Если у одного coeff=0, а у другого нет — выражения разнородные
        if coeff1 == 0 or coeff2 == 0:
            return None
        if coeff1 != coeff2:
            return None
        if off1 is None or off2 is None:
            return None
        # Берём abs от coeff для корректного distance
        k = abs(coeff1)
        dist = (off2 - off1) // k
        if dist < 0:
            dist = -dist
        return dist

    @staticmethod
    def _affine_pair(access: MemoryAccessInfo, iv: str) -> tuple[int | None, int | None]:
        """Try multiple sources for affine (coeff, offset):
           1. AffineIndex from AST pipeline
           2. normalized_index (canonical form)
           3. raw index_expr
        Returns (None, None) when none works."""
        # 1. AffineIndex from AST pipeline
        affine = getattr(access, "affine", None)
        if affine and affine.is_affine and affine.terms.get(iv):
            try:
                return int(affine.terms[iv], 0), int(affine.offset, 0)
            except (TypeError, ValueError):
                pass

        # 2. normalized_index (canonical form) — try clean form first
        for src in (
            getattr(access, "normalized_index", ""),
            getattr(access, "index_expr", ""),
        ):
            if src:
                result = DataFlowAnalyzer._extract_affine(src, iv)
                if result != (None, None):
                    return result

        # 3. raw index_expr (original, unnormalized) as last resort
        raw = getattr(access, "index_expr", "") or getattr(access, "normalized_index", "")
        if raw:
            result = DataFlowAnalyzer._extract_affine(raw, iv)
            if result != (None, None):
                return result

        return (None, None)

    def _is_recurrence(
        self,
        a1: MemoryAccessInfo,
        a2: MemoryAccessInfo,
        loop: LoopInfo,
    ) -> bool:
        """Проверить паттерн рекуррентности: a[i] зависит от a[i-1].
        Теперь использует _compute_distance для точного distance."""
        d = self._compute_distance(a1, a2, loop)
        return d is not None and d > 0

    def _detect_adjacent_recurrence(
        self,
        a1: MemoryAccessInfo,
        a2: MemoryAccessInfo,
        loop: LoopInfo,
    ) -> bool:
        """Проверить паттерн рекуррентности с distance > 1:
        a[i-2] → a[i], a[i-N] → a[i+N] и т.д."""
        d = self._compute_distance(a1, a2, loop)
        return d is not None and d >= 2

    def _detect_pointer_swap(self) -> None:
        """Детектировать паттерн swap указателей (Jacobi, Gauss-Seidel).

        Ищет:
            const double* tmp = u;
            u = unew;
            unew = const_cast<double*>(tmp);
        или другие варианты обмена двух указателей через временную переменную.
        """
        text = self.func_ir.source_text

        # Паттерн: type* tmp = A; A = B; B = tmp;
        swap_patterns = [
            # const double* tmp = u; u = unew; unew = const_cast<double*>(tmp)
            r'\b(?:const\s+)?(?:\w+\s*)?\*?\s*(\w+)\s*=\s*(\w+)\s*;'  # tmp = A
            r'.*?'                                                       # ...
            r'(\w+)\s*=\s*(\w+)\s*;'                                     # B = tmp
            r'.*?'
            r'(\w+)\s*=\s*(?:const_cast<[^>]+>\s*)?\(\s*\1\s*\)\s*;',   # A = tmp
            # tmp = A; A = B; B = tmp  (simpler form)
            r'\b(\w+)\s*=\s*(\w+)\s*;\s*'
            r'\b(\w+)\s*=\s*(\w+)\s*;\s*'
            r'\b(\w+)\s*=\s*\1\s*;',
        ]

        for pat in swap_patterns:
            m = re.search(pat, text, re.DOTALL)
            if m:
                groups = m.groups()
                if len(groups) >= 3:
                    tmp_var = groups[0]
                    a_var = groups[1]
                    b_var = groups[2] if len(groups) > 2 else ""
                    self.dfg.has_pointer_swap = True
                    self.dfg.swap_variables = (a_var, b_var, tmp_var)

                    # Добавляем dependence типа POINTER_SWAP
                    self.dfg.dependences.append(
                        DependenceInfo(
                            kind=DependenceKind.POINTER_SWAP,
                            source_var=a_var,
                            sink_var=b_var,
                            source_loop_id="",
                            sink_loop_id="",
                            distance=1,
                            loop_level=1,
                            is_loop_carried=True,
                        )
                    )
                    return
