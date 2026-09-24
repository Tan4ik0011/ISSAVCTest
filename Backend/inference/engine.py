"""InferenceEngine — Rete-like система вывода.

Как работает:
1. FactBase заполняется фактами из AST-абстракции
2. KnowledgeBase содержит правила (загруженные из YAML)
3. InferenceEngine сопоставляет правила с фактами:
   - Match: найти все правила, чьи conditions совпадают с фактами
   - Check: проверить negative conditions (not)
   - Resolve: при конфликте — по приоритету (priority)
   - Explain: записать цепочку вывода
4. Результат: список StrategyProposal с обоснованием

Основные отличия от старого подхода:
- Не硬кодит правила в Python
- Есть Conflict Resolution (приоритеты)
- Есть объяснение каждого решения
- Негативные условия (запреты)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..knowledge_base import KnowledgeBase, KnowledgeRule, RuleCondition
from .fact_base import Fact, FactBase


@dataclass(slots=True)
class InferenceStep:
    """Один шаг вывода: какое правило сработало и почему."""
    rule_id: str
    rule_name: str
    matched_facts: list[Fact] = field(default_factory=list)
    confidence: float = 0.0
    reasoning: str = ""


@dataclass(slots=True)
class InferenceResult:
    """Результат вывода: что делать и почему."""
    action_type: str                        # "add_pragma", "rewrite_intrinsics", ...
    action_params: dict[str, object] = field(default_factory=dict)
    rule_id: str = ""
    pattern_name: str = ""
    loop_id: str = ""
    confidence: float = 0.0
    reasoning_chain: list[InferenceStep] = field(default_factory=list)
    architectures: list[str] = field(default_factory=list)

    @property
    def summary(self) -> str:
        steps = "; ".join(
            f"{s.rule_id}: {s.reasoning[:60]}"
            for s in self.reasoning_chain[-3:]
        )
        return f"[{self.rule_id}] {self.action_type} (conf={self.confidence:.2f}) — {steps}"


class InferenceEngine:
    """Rete-like inference engine.

    Usage:
        engine = InferenceEngine(knowledge_base)
        results = engine.infer(fact_base)
    """

    def __init__(self, knowledge_base: KnowledgeBase):
        self.kb = knowledge_base
        self.arch: str = ""  # текущая архитектура

    def set_architecture(self, arch: str) -> None:
        """Установить целевую архитектуру (фильтрация правил)."""
        self.arch = arch

    def infer(
        self,
        fact_base: FactBase,
        architecture: str | None = None,
        levels: set[int] | None = None,
    ) -> list[InferenceResult]:
        """Запустить вывод по фактам.

        Args:
            fact_base: рабочая память с фактами
            architecture: целевая архитектура (опционально)

        Returns:
            Список решений (InferenceResult), отсортированный по приоритету.
        """
        if architecture:
            self.arch = architecture

        candidates: list[tuple[KnowledgeRule, float, list[Fact]]] = []

        # 1. MATCH: найти все правила, подходящие под факты
        for rule in self.kb.rules:
            # Фильтр по архитектуре
            if rule.architectures and self.arch and self.arch not in rule.architectures:
                continue
            # Фильтр по уровню анализа
            if levels is not None and rule.level not in levels:
                continue

            match_confidence, matched_facts = self._match_rule(rule, fact_base)
            if match_confidence > 0:
                candidates.append((rule, match_confidence, matched_facts))

        # 2. RESOLVE: сортировка по приоритету (чем меньше число, тем выше)
        candidates.sort(key=lambda x: (x[0].priority, -x[1], x[0].id))

        # 3. PRODUCE: результаты
        results: list[InferenceResult] = []
        seen_actions: set[str] = set()

        for rule, conf, matched_facts in candidates:
            # Дедупликация: если то же действие уже предложено с higher priority — пропускаем
            action_key = f"{rule.action_type}:{rule.patterns}:{rule.id}"
            if action_key in seen_actions and rule.priority >= 5:
                continue
            seen_actions.add(action_key)

            # Строим reasoning chain
            chain = [
                InferenceStep(
                    rule_id=rule.id,
                    rule_name=rule.name,
                    matched_facts=matched_facts,
                    confidence=conf,
                    reasoning=self._build_reasoning(rule, matched_facts),
                )
            ]

            # Определяем loop_id
            loop_id = ""
            for fact in matched_facts:
                lid = fact.attributes.get("loop_id", "")
                if lid:
                    loop_id = lid
                    break

            # Определяем имя паттерна
            pattern_name = ""
            for fact in matched_facts:
                pn = fact.attributes.get("pattern", "")
                if pn:
                    pattern_name = pn
                    break

            results.append(
                InferenceResult(
                    action_type=rule.action_type,
                    action_params=rule.action_params,
                    rule_id=rule.id,
                    pattern_name=pattern_name,
                    loop_id=loop_id,
                    confidence=conf * rule.confidence,
                    reasoning_chain=chain,
                    architectures=rule.architectures,
                )
            )

        return results

    def _match_rule(
        self,
        rule: KnowledgeRule,
        fact_base: FactBase,
    ) -> tuple[float, list[Fact]]:
        """Сопоставить правило с фактами.

        Returns:
            (confidence, matched_facts) — (0, []) если не совпало
        """
        condition_matches: list[list[Fact]] = []
        for condition in rule.conditions:
            facts = self._match_condition(condition, fact_base)
            if not facts:
                return 0.0, []
            condition_matches.append(facts)

        loop_ids = sorted({
            str(fact.attributes["loop_id"])
            for facts in condition_matches
            for fact in facts
            if fact.attributes.get("loop_id")
        })

        if loop_ids:
            for loop_id in loop_ids:
                matched_facts = []
                for facts in condition_matches:
                    scoped = [
                        fact for fact in facts
                        if not fact.attributes.get("loop_id")
                        or fact.attributes.get("loop_id") == loop_id
                    ]
                    if not scoped:
                        break
                    matched_facts.extend(scoped)
                else:
                    if self._negative_conditions_match(
                        rule, fact_base, loop_id=loop_id
                    ):
                        continue
                    return self._confidence(matched_facts), matched_facts
            return 0.0, []

        matched_facts = [
            fact for facts in condition_matches for fact in facts
        ]

        # Проверяем negative conditions (NOT)
        if self._negative_conditions_match(rule, fact_base, loop_id=None):
            return 0.0, []

        return self._confidence(matched_facts), matched_facts

    @staticmethod
    def _confidence(matched_facts: list[Fact]) -> float:
        """Confidence = средняя уверенность по всем совпавшим фактам."""
        if matched_facts:
            return sum(f.confidence for f in matched_facts) / len(matched_facts)
        return 0.5

    def _negative_conditions_match(
        self,
        rule: KnowledgeRule,
        fact_base: FactBase,
        loop_id: str | None,
    ) -> bool:
        for condition in rule.negative_conditions:
            facts = self._match_condition(condition, fact_base)
            if loop_id:
                facts = [
                    fact for fact in facts
                    if not fact.attributes.get("loop_id")
                    or fact.attributes.get("loop_id") == loop_id
                ]
            if facts:
                return True
        return False

    def _match_condition(
        self,
        condition: RuleCondition,
        fact_base: FactBase,
    ) -> list[Fact]:
        """Сопоставить одно условие с фактами."""
        facts = fact_base.query(condition.fact_type)

        if not condition.params:
            return facts

        results = []
        for fact in facts:
            if self._check_constraints(fact, condition.params, condition.comparator):
                results.append(fact)
        return results

    def _check_constraints(
        self,
        fact: Fact,
        constraints: dict[str, object],
        comparator: str,
    ) -> bool:
        """Проверить, удовлетворяет ли факт ограничениям."""
        for key, expected in constraints.items():
            actual = fact.attributes.get(key)
            if actual is None:
                return False

            if comparator == "eq":
                if isinstance(expected, str) and expected.startswith("${"):
                    # Переменная — подставляем из других атрибутов факта
                    var_name = expected.strip("${}")
                    actual_val = fact.attributes.get(var_name, actual)
                    if actual != actual_val:
                        return False
                elif actual != expected:
                    return False
            elif comparator == "neq":
                if actual == expected:
                    return False
            elif comparator == "gt":
                try:
                    if not (float(actual) > float(expected)):
                        return False
                except (ValueError, TypeError):
                    return False
            elif comparator == "in":
                if isinstance(expected, (list, tuple)):
                    if actual not in expected:
                        return False
                else:
                    return False
            elif comparator == "not_in":
                if actual in expected:
                    return False
            elif comparator == "exists":
                return True

        return True

    def _build_reasoning(
        self,
        rule: KnowledgeRule,
        matched_facts: list[Fact],
    ) -> str:
        """Сформировать человекочитаемое объяснение, почему правило сработало."""
        parts = [rule.description]

        for fact in matched_facts:
            ft = fact.fact_type
            if ft == "has_pattern":
                parts.append(f"обнаружен паттерн «{fact.get('pattern', '?')}»")
            elif ft == "loop_exists":
                parts.append(f"цикл на строке {fact.get('line', '?')}")
            elif ft == "has_pointer_swap":
                parts.append(f"обнаружен swap указателей")
            elif ft == "has_loop_carried_dependence":
                parts.append("есть loop-carried зависимость")
            elif ft == "no_loop_carried_dependence":
                parts.append("нет loop-carried зависимостей")
            elif ft == "has_reduction":
                parts.append(f"редукция {fact.get('op', '?')} по {fact.get('var', '?')}")

        return "; ".join(parts) if len(parts) > 1 else rule.description
