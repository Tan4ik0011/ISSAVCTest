"""Inference Engine — Rete-like система вывода на знаниях.

Отличается от текущих regex-стратегий тем, что:
1. Работает на формальных фактах (а не на сыром тексте)
2. Правила хранятся в YAML-базе знаний (а не в Python-коде)
3. Есть conflict resolution (приоритеты)
4. Объясняет каждое решение (chain of reasoning)
5. Поддерживает negative conditions (условия-исключения)
"""

from .engine import InferenceEngine
from .fact_base import FactBase, Fact
