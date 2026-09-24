"""ASTTransformerEngine — тяжелый AST-based трансформер циклов.

Использует libclang → LoopIR для анализа структуры циклов,
затем генерирует корректный C++-код на основе AST-понимания.

Намеренно отдельный модуль — не изменяет optimizer.py / analysis_pipeline.py.
Трансформации применяются к КОПИИ файла.
"""

from .engine import ASTTransformerEngine, TransformResult

__all__ = ["ASTTransformerEngine", "TransformResult"]
