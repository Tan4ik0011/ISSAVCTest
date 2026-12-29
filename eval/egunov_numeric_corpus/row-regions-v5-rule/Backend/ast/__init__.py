"""AST Abstraction Layer — преобразует libclang AST в LoopIR для формального анализа."""
from .ir import (
    AffineIndex,
    ExpressionNode,
    FunctionIR,
    LoopIR,
    LoopInfo,
    LoopShape,
    MemoryAccessInfo,
    ScalarUseInfo,
    ScalarUpdateInfo,
    Signature,
)
from .extractor import LoopIRExtractor
from .data_flow import DataFlowAnalyzer, DataFlowGraph, DependenceInfo
from .pattern_matcher import PatternMatcher, MatchResult
