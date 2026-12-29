"""FactBase — рабочая память inference engine.

Содержит факты, извлечённые из AST-абстракции (LoopIR, DataFlowGraph,
MatchResult). Inference engine сопоставляет правила с фактами.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class Fact:
    """Один факт в рабочей памяти.

    Attributes:
        fact_type: тип факта (например, "loop_exists", "has_swap")
        attributes: словарь атрибутов (зависит от типа)
        confidence: уверенность в факте (0.0–1.0)
        source: откуда получен факт ("extractor", "pattern_matcher", "dfa")
    """
    fact_type: str
    attributes: dict[str, Any] = field(default_factory=dict)
    confidence: float = 1.0
    source: str = "unknown"

    def get(self, key: str, default: Any = None) -> Any:
        return self.attributes.get(key, default)


class FactBase:
    """Рабочая память: хранит факты и поддерживает query.

    Основные операции:
        add_fact: добавить факт
        query: найти факты по типу и атрибутам
        has_fact: проверить существование факта
        remove_fact: удалить факт
    """

    def __init__(self):
        self._facts: dict[str, list[Fact]] = {}  # fact_type → [facts]

    def add_fact(self, fact: Fact) -> None:
        """Добавить факт в рабочую память."""
        if fact.fact_type not in self._facts:
            self._facts[fact.fact_type] = []
        # Избегаем дубликатов
        for existing in self._facts[fact.fact_type]:
            if (existing.fact_type == fact.fact_type
                    and existing.attributes == fact.attributes):
                return
        self._facts[fact.fact_type].append(fact)

    def add_facts(self, facts: list[Fact]) -> None:
        for fact in facts:
            self.add_fact(fact)

    def query(
        self,
        fact_type: str,
        constraints: dict[str, Any] | None = None,
    ) -> list[Fact]:
        """Найти факты по типу и опциональным ограничениям на атрибуты.

        Args:
            fact_type: тип факта
            constraints: словарь {key: value} — все должны совпасть

        Returns:
            Список подходящих фактов.
        """
        facts = self._facts.get(fact_type, [])
        if not constraints:
            return facts

        results = []
        for fact in facts:
            match = True
            for key, value in constraints.items():
                if key not in fact.attributes:
                    match = False
                    break
                actual = fact.attributes[key]
                if isinstance(value, (list, tuple)):
                    if actual not in value:
                        match = False
                        break
                elif actual != value:
                    match = False
                    break
            if match:
                results.append(fact)
        return results

    def has_fact(
        self,
        fact_type: str,
        constraints: dict[str, Any] | None = None,
    ) -> bool:
        """Проверить, существует ли хотя бы один факт данного типа."""
        return len(self.query(fact_type, constraints)) > 0

    def remove_fact(self, fact: Fact) -> None:
        """Удалить конкретный факт."""
        if fact.fact_type in self._facts:
            self._facts[fact.fact_type] = [
                f for f in self._facts[fact.fact_type]
                if not (f.fact_type == fact.fact_type
                        and f.attributes == fact.attributes)
            ]

    def get_all_facts(self) -> list[Fact]:
        """Вернуть все факты."""
        result = []
        for facts in self._facts.values():
            result.extend(facts)
        return result

    def clear(self) -> None:
        self._facts.clear()
