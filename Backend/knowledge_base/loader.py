"""KnowledgeBase loader — загружает YAML-правила из knowledge_base/rules/.

Поддерживает:
- Загрузку всех .yaml файлов из директории rules/
- Парсинг условий (matchers) и действий (actions)
- Фильтрацию по архитектуре
- Поиск правил по категории и паттерну
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml


@dataclass(slots=True)
class RuleCondition:
    """Условие правила: проверка факта в рабочей памяти."""
    fact_type: str                         # "loop_exists", "has_pattern", "has_swap", ...
    # Параметры: {"pattern": "stencil_2d_5pt", "induction_var": "y"}
    params: dict[str, object] = field(default_factory=dict)
    # Оператор сравнения: "eq", "neq", "in", "not_in", "exists", "gt", "lt"
    comparator: str = "eq"


@dataclass(slots=True)
class ActionParam:
    """Параметр действия правила."""
    key: str
    value: object


@dataclass(slots=True)
class KnowledgeRule:
    """Одно правило в базе знаний."""
    id: str                                    # "PRAGMA_OMP01"
    name: str                                  # "Добавить parallel for"
    description: str                           # "Для идеально вложенных циклов"
    category: str                              # "pragma", "simd", "loop", "parallel", "reduction"
    conditions: list[RuleCondition] = field(default_factory=list)
    negative_conditions: list[RuleCondition] = field(default_factory=list)
    action_type: str = "add_pragma"            # "add_pragma", "intrinsics", "template", "tile", ...
    action_params: dict[str, object] = field(default_factory=dict)
    priority: int = 10                         # lower = higher priority
    architectures: list[str] = field(default_factory=list)
    patterns: list[str] = field(default_factory=list)
    confidence: float = 0.8
    level: int = 1


@dataclass(slots=True)
class KnowledgeBase:
    """База знаний: набор правил + мета-информация."""
    rules: list[KnowledgeRule] = field(default_factory=list)
    name: str = "vectorization_kb"
    version: str = "1.0"

    def get_rules_by_category(self, category: str) -> list[KnowledgeRule]:
        return [r for r in self.rules if r.category == category]

    def get_rules_by_pattern(self, pattern: str) -> list[KnowledgeRule]:
        return [r for r in self.rules if pattern in r.patterns]

    def get_rules_by_architecture(self, arch: str) -> list[KnowledgeRule]:
        if not arch:
            return self.rules
        return [
            r for r in self.rules
            if not r.architectures or arch in r.architectures
        ]


def load_knowledge_base(rules_dir: str | None = None) -> KnowledgeBase:
    """Загрузить базу знаний из YAML-файлов в указанной директории.

    Args:
        rules_dir: путь к директории с .yaml правилами.
                   По умолчанию: <package_dir>/rules/

    Returns:
        KnowledgeBase с загруженными правилами.
    """
    if rules_dir is None:
        rules_dir = os.path.join(
            os.path.dirname(__file__), "rules"
        )

    kb = KnowledgeBase()
    rules_path = Path(rules_dir)

    if not rules_path.exists():
        return kb

    for yaml_file in sorted(rules_path.glob("*.yaml")):
        try:
            with open(yaml_file, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
        except (yaml.YAMLError, OSError) as exc:
            continue

        if not data or not isinstance(data, dict):
            continue

        # Может быть один rule или список
        rules_data = data.get("rules", [data])

        for item in rules_data if isinstance(rules_data, list) else [rules_data]:
            rule = _parse_rule(item)
            if rule:
                kb.rules.append(rule)

    return kb


def _parse_rule(item: dict[str, Any]) -> KnowledgeRule | None:
    """Распарсить одно правило из YAML-словаря."""
    if not item or "id" not in item:
        return None

    try:
        conditions = [
            RuleCondition(
                fact_type=c.get("fact", ""),
                params=c.get("params", {}),
                comparator=c.get("comparator", "eq"),
            )
            for c in item.get("conditions", [])
        ]
        negative_conditions = [
            RuleCondition(
                fact_type=c.get("fact", ""),
                params=c.get("params", {}),
                comparator=c.get("comparator", "eq"),
            )
            for c in item.get("not", [])
        ]

        return KnowledgeRule(
            id=str(item["id"]),
            name=str(item.get("name", "")),
            description=str(item.get("description", "")),
            category=str(item.get("category", "unknown")),
            conditions=conditions,
            negative_conditions=negative_conditions,
            action_type=str(item.get("action", "add_pragma")),
            action_params=item.get("action_params", {}),
            priority=int(item.get("priority", 10)),
            architectures=item.get("architectures", []),
            patterns=item.get("patterns", []),
            confidence=float(item.get("confidence", 0.8)),
            level=int(item.get("level", 1)),
        )
    except (KeyError, ValueError, TypeError):
        return None
