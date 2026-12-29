"""Verification — верификация корректности трансформаций.

Три уровня верификации:
1. AST-сравнение (ast_compare.py) — структурная эквивалентность
2. Data-Flow сравнение (dfg_compare.py) — семантическая эквивалентность
3. Runtime проверка (runtime_check.py) — эмпирическая проверка (адаптация существующей)
"""

from .ast_compare import ASTComparator, ASTDiff
from .dfg_compare import DataFlowComparator, DFGDiff
from .runtime_check import RuntimeVerifier
