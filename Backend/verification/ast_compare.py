"""ASTComparator — структурное сравнение двух LoopIR.

Сравнивает оригинальную и оптимизированную версии на уровне
промежуточного представления (LoopIR), а не на уровне текста.
Позволяет ответить на вопрос: «сохранила ли оптимизация структуру циклов?»
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from ..ast.ir import AccessType, FunctionIR, LoopInfo
from .loop_split import LoopSplit, recognize_split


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
    loop_splits: list[LoopSplit] = field(default_factory=list)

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
        *,
        helper_definitions: str = "",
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

        self._compare_siblings(original.loops, optimized.loops, result, helper_definitions)
        return result

    @staticmethod
    def _match_key(loop: LoopInfo) -> tuple[str, ...]:
        writes = {
            access.variable for access in loop.memory_accesses
            if access.access_type in {AccessType.WRITE, AccessType.READ_WRITE}
        }
        if writes:
            if "" in writes or "unknown" in writes:
                return ()
            return ("writes", *sorted(writes))
        # Preserve index-based matching for loops without recorded array writes.
        return ("index", loop.induction_var) if loop.induction_var else ()

    def _compare_siblings(
        self, originals: list[LoopInfo], candidates: list[LoopInfo],
        result: ASTComparisonResult, helper_definitions: str,
    ) -> None:
        groups = defaultdict(list)
        for loop in candidates:
            groups[self._match_key(loop)].append(loop)
        original_groups = defaultdict(list)
        for loop in originals:
            original_groups[self._match_key(loop)].append(loop)

        for key, sources in original_groups.items():
            targets = groups.get(key, [])
            if key and len(sources) == len(targets) == 1:
                source, target = sources[0], targets[0]
                self._compare_loops(source, target, result)
                self._compare_siblings(
                    source.nested, target.nested, result, helper_definitions
                )
                continue
            multi_output = len(key) > 2 and key[0] == "writes"
            if multi_output and len(sources) == 1 and not targets:
                names = set(key[1:])
                # Every destination must belong exclusively to this original loop
                # and to exactly one single-output loop in the edited siblings.
                owners = [k for k in original_groups
                          if k[:1] == ("writes",) and names.intersection(k[1:])]
                parts = {k: v for k, v in groups.items()
                         if k[:1] == ("writes",) and names.intersection(k[1:])}
                if owners == [key] and all(len(k) == 2 and len(v) == 1
                                           for k, v in parts.items()):
                    # groups and parts retain the encounter order of the edited loops.
                    destinations = {k[1]: v[0] for k, v in parts.items()}
                    split = recognize_split(sources[0], destinations, helper_definitions)
                    if split:
                        result.loop_splits.append(split)
                        result.add_diff(ASTDiff(
                            path=split.original_loop_id, property_name="loop_split",
                            original_value=sources[0].id,
                            optimized_value=", ".join(split.updates.values()),
                            severity="error",
                            explanation=self._split_explanation(split),
                        ))
                        continue
            ambiguous = bool(key and targets and (len(sources) > 1 or len(targets) > 1))
            for source in sources:
                result.add_diff(ASTDiff(
                    path=source.id,
                    property_name="loop_match_ambiguous" if ambiguous
                    else "loop_match_unresolved",
                    original_value=source.source_text[:50],
                    optimized_value=", ".join(target.id for target in targets),
                    severity="error",
                    explanation=(
                        "Неоднозначное соответствие циклов: "
                        f"{len(sources)} исходных и {len(targets)} новых "
                        f"с одинаковым признаком ({', '.join(key[1:])})."
                        if ambiguous else "Соответствие цикла установить не удалось."
                    ),
                ))

    @staticmethod
    def _split_explanation(split: LoopSplit) -> str:
        passes = " → ".join(split.updates)
        analysis = split.order_analysis
        description = {
            "violated": (
                "Порядок зависимых обращений к памяти нарушен. "
                "Даже при раздельных массивах результат может измениться."
            ),
            "preserved": (
                "При раздельных массивах порядок учтённых зависимых обращений сохранён."
            ),
            "unknown": "Сохранение порядка зависимых обращений не установлено.",
        }
        message = f"Обнаружено разделение цикла ({passes}). " + description[
            analysis["status"]
        ]
        if analysis["status"] == "violated":
            dep = next(d for d in analysis["dependences"] if not d["preserved"])
            offset = dep["read_offset"]
            index = f"i{offset:+d}" if offset else "i"
            cell = f"{dep['array']}[{index}]"
            timing = (
                "после записи вместо чтения до записи"
                if dep["original_order"] == "read_before_write"
                else "до записи вместо чтения после записи"
            )
            message += (
                f" При числе итераций от {dep['min_iterations']} обновление "
                f"{dep['reader_update']} может читать {cell} {timing}."
            )
        return message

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
                    "Для 2D стена: внешний цикл (y) должен оставаться stride=1."
                    if orig.depth() == 1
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
                explanation=(
                    f"Оптимизация убрала обращение к {var} — возможна потеря данных"
                ),
            ))
