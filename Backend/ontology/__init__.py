"""Ontology — формальная модель предметной области векторизации C++ кода.

Содержит типы, отношения и ограничения, описывающие:
- Структуру циклов (LoopIR)
- Паттерны доступа к памяти
- Зависимости между итерациями
- Архитектуры SIMD (SSE, AVX2, AVX-512, NEON, SVE)
- Стратегии векторизации и их условия применимости

Онтология определяет **язык**, на котором база знаний (knowledge_base/)
формулирует правила, а inference engine принимает решения.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Optional


# ──────────────────────────────────────────────
# 1.  Абстрактное синтаксическое дерево циклов
# ──────────────────────────────────────────────

class LoopType(Enum):
    FOR = auto()
    WHILE = auto()
    DO_WHILE = auto()
    RANGE_FOR = auto()


class StatementKind(Enum):
    LOOP = auto()
    ASSIGNMENT = auto()
    DECLARATION = auto()
    CONDITIONAL = auto()
    CALL = auto()
    RETURN = auto()
    BREAK = auto()
    CONTINUE = auto()
    COMPOUND = auto()
    UNKNOWN = auto()


@dataclass(slots=True)
class Expression:
    """Каноническое представление выражения (нормализованная строка)."""
    text: str
    # Для аффинных выражений — разложение на coefficient * var + offset
    is_affine: bool = False
    coefficient: str = "0"  # относительно какой-либо переменной цикла
    offset: str = "0"
    # Переменные, от которых зависит выражение
    depends_on: set[str] = field(default_factory=set)


@dataclass(slots=True)
class AccessPattern:
    """Паттерн доступа к массиву внутри цикла."""
    class PatternType(Enum):
        SEQUENTIAL = auto()       # stride=1 (a[i])
        UNIT_STRIDED = auto()     # stride константа >1 (a[4*i])
        STRIDED = auto()          # stride переменный (a[width*i])
        GATHER = auto()           # непрямой (a[b[i]])
        SCATTER = auto()          # непрямой по индексу (b[a[i]] = ...)
        REDUCTION = auto()        # a[i] += ... (read+write)
        INVARIANT = auto()        # не зависит от переменной цикла
        RANDOM = auto()           # нерегулярный
        UNKNOWN = auto()

    type: PatternType = PatternType.UNKNOWN
    stride: int | None = None
    base_variable: str = ""          # имя массива
    index_expression: str = ""       # нормализованное индексное выражение
    is_write: bool = False
    is_read: bool = True
    is_volatile: bool = False      # volatile-qualified access


@dataclass(slots=True)
class MemoryAccess:
    """Одно обращение к памяти внутри цикла."""
    variable: str                      # имя массива
    index: Expression                  # индексное выражение
    access_type: AccessPattern.PatternType = AccessPattern.PatternType.UNKNOWN
    is_read: bool = True
    is_write: bool = False
    dtype: str = "double"              # double, float, int32, ...
    alignment: int | None = None       # известное выравнивание (байт)


@dataclass(slots=True)
class LoopBound:
    """Граница цикла (нижняя или верхняя)."""
    expression: Expression
    is_inclusive: bool = True


@dataclass(slots=True)
class Loop:
    """Абстрактное представление одного цикла."""
    id: str                              # уникальный id (source_file:line:col)
    loop_type: LoopType = LoopType.FOR
    induction_variable: str = ""
    lower_bound: Optional[LoopBound] = None
    upper_bound: Optional[LoopBound] = None
    stride: int = 1
    body_statements: list[Statement] = field(default_factory=list)
    memory_accesses: list[MemoryAccess] = field(default_factory=list)
    nested_loops: list[Loop] = field(default_factory=list)
    parent: Optional[Loop] = None
    line: int = 0
    col: int = 0
    source_range: tuple[int, int] = (0, 0)  # (start, end) offsets
    # Исходный текст для code generation
    original_text: str = ""

    def depth(self) -> int:
        """Глубина вложенности (1 = внешний)."""
        d = 1
        p = self.parent
        while p:
            d += 1
            p = p.parent
        return d

    def is_perfect_nest(self) -> bool:
        """Проверка: идеально вложенный цикл (нет операторов между уровнями)."""
        if not self.nested_loops:
            return True
        inner = self.nested_loops[0]
        # Между внешним и внутренним циклом не должно быть других операторов
        other_stmts = [
            s for s in self.body_statements
            if s.kind != StatementKind.LOOP
        ]
        return len(other_stmts) == 0 and len(self.nested_loops) == 1


@dataclass(slots=True)
class Statement:
    """Один оператор в теле цикла."""
    kind: StatementKind = StatementKind.UNKNOWN
    text: str = ""
    memory_accesses: list[MemoryAccess] = field(default_factory=list)
    inner_loops: list[Loop] = field(default_factory=list)
    # AST node reference (clang cursor kind hash for structural matching)
    ast_hash: str = ""
    line: int = 0


# ──────────────────────────────────────────────
# 2.  Data-Flow зависимости
# ──────────────────────────────────────────────

class DependenceType(Enum):
    FLOW = auto()              # RAW (true dependence) — a = ...; ... = a
    ANTI = auto()              # WAR — ... = a; a = ...
    OUTPUT = auto()            # WAW — a = ...; a = ...
    REDUCTION = auto()         # a += ... (commutative/associative)
    INDUCTION = auto()         # i = i + 1 (loop-carried)
    POINTER_SWAP = auto()      # tmp = a; a = b; b = tmp
    CONTROL = auto()           # if → loop-carried control dependency
    UNKNOWN = auto()


@dataclass(slots=True)
class Dependence:
    """Зависимость между двумя обращениями к памяти."""
    type: DependenceType = DependenceType.UNKNOWN
    source_variable: str = ""        # переменная, от которой зависим
    sink_variable: str = ""          # переменная, которая зависит
    source_access: Optional[MemoryAccess] = None
    sink_access: Optional[MemoryAccess] = None
    distance: int = 0                # 0 = внутри одной итерации, 1 = loop-carried, ...
    loop_level: int = 0              # какой уровень вложенности несёт зависимость
    is_loop_carried: bool = False
    is_reduction: bool = False
    reduction_op: str = ""           # "+", "*", "min", "max", "and", "or"


@dataclass(slots=True)
class PointerSwap:
    """Обнаруженный паттерн swap указателей (Jacobi, Gauss-Seidel)."""
    variable_a: str
    variable_b: str
    temporary: str
    line: int = 0


# ──────────────────────────────────────────────
# 3.  Data-Flow граф (DFG)
# ──────────────────────────────────────────────

@dataclass(slots=True)
class DataFlowNode:
    """Узел в графе потока данных: одно обращение к памяти."""
    variable: str
    access: MemoryAccess
    loop_id: str
    statement_index: int
    defs: list[DataFlowNode] = field(default_factory=list)    # что определяет
    uses: list[DataFlowNode] = field(default_factory=list)    # что использует


@dataclass(slots=True)
class DataFlowGraph:
    """Полный граф потока данных для функции."""
    nodes: list[DataFlowNode] = field(default_factory=list)
    dependences: list[Dependence] = field(default_factory=list)
    pointer_swaps: list[PointerSwap] = field(default_factory=list)
    # Map: variable_name → list of nodes that define it
    defs_per_variable: dict[str, list[DataFlowNode]] = field(default_factory=dict)
    # Map: variable_name → list of nodes that use it
    uses_per_variable: dict[str, list[DataFlowNode]] = field(default_factory=dict)

    def has_loop_carried_dependence(self, loop_id: str) -> bool:
        """Есть ли loop-carried dependence для данного цикла?"""
        return any(
            d.is_loop_carried and (
                (d.source_access and d.source_access.variable in
                 self._variables_in_loop(loop_id))
            )
            for d in self.dependences
        )

    def has_pointer_swap(self) -> bool:
        return len(self.pointer_swaps) > 0

    def _variables_in_loop(self, loop_id: str) -> set[str]:
        return set()


# ──────────────────────────────────────────────
# 4.  Паттерны циклов (известные вычислительные шаблоны)
# ──────────────────────────────────────────────

class LoopPattern(Enum):
    """Известные вычислительные паттерны."""
    UNKNOWN = 0
    DAXPY = 1                      # y = a*x + y
    SAXPY = 2                      # float DAXPY
    COPY = 3                       # a = b
    FILL = 4                       # a = const
    SCAL = 5                       # a = a * alpha
    DOT_PRODUCT = 6                # sum = a[i] * b[i]
    SUM_REDUCTION = 7              # sum += a[i]
    MAX_REDUCTION = 8              # max = max(max, a[i])
    MIN_REDUCTION = 9              # min = min(min, a[i])
    MATRIX_MULTIPLY = 10           # C = A * B
    MATRIX_VECTOR = 11             # y = A * x
    STENCIL_1D = 12                # 1D stencil (a[i-1]+a[i]+a[i+1])
    STENCIL_2D_5PT = 13            # 2D 5-pt stencil (Jacobi style)
    STENCIL_2D_9PT = 14            # 2D 9-pt stencil
    CONVOLUTION_1D = 15            # conv1d
    CONVOLUTION_2D = 16            # conv2d
    JACOBI_2D = 17                 # Jacobi 2D + pointer swap
    GAUSS_SEIDEL = 18              # Gauss-Seidel (in-place, not parallel)
    HISTOGRAM = 19                 # hist[b[i]]++
    PREFIX_SUM = 20                # scan operation
    RECURRENCE = 21                # a[i] = a[i-1] * b[i] + c[i]
    TRIANGULAR_SOLVE = 22          # back/forward substitution
    TRANSPOSE = 23                 # matrix transpose
    COMPARE_BLEND = 24             # if (a[i] > b[i]) c[i] = a[i] else c[i] = b[i]
    UNKNOWN_PATTERN = 99


# ──────────────────────────────────────────────
# 5.  Архитектуры SIMD
# ──────────────────────────────────────────────

@dataclass(slots=True)
class SIMDTypeInfo:
    vector_type: str       # "__m256d"
    elements: int          # 4
    load_suffix: str       # "_pd"
    store_suffix: str      # "_pd" (usually same as load)
    arith_suffix: str      # "_pd"  / "_epi32"
    set_suffix: str        # "_pd"  for set1
    mask_type: str = ""    # "__mmask8" for AVX-512
    has_mask: bool = False


@dataclass(slots=True)
class SIMDArchitecture:
    """Описание одной SIMD-архитектуры."""
    name: str                        # "x86-AVX2"
    vector_bits: int                 # 256
    feature_flag: str                # "avx2"
    types: dict[str, SIMDTypeInfo] = field(default_factory=dict)
    supports_gather: bool = False
    supports_scatter: bool = False   # AVX-512 only
    supports_fma: bool = False
    supports_masking: bool = False

    def vector_length(self, dtype: str) -> int:
        """Количество элементов данного типа в векторе."""
        info = self.types.get(dtype)
        return info.elements if info else 1


# ──────────────────────────────────────────────
# 6.  Стратегии векторизации (результат вывода)
# ──────────────────────────────────────────────

class StrategyAction(Enum):
    ADD_PRAGMA = auto()              # Вставить директиву (#pragma)
    REWRITE_INTRINSICS = auto()      # Заменить на intrinsic-код
    REWRITE_TEMPLATE = auto()        # Заменить на шаблон
    LOOP_TILE = auto()               # Разбить на блоки (tiling)
    LOOP_FUSE = auto()               # Слить два цикла
    LOOP_FISSION = auto()            # Разделить цикл
    LOOP_PEEL = auto()               # Отщипнуть итерации
    LOOP_UNROLL = auto()             # Развернуть
    HOIST_INVARIANT = auto()         # Вынести инвариант
    ADD_REDUCTION = auto()           # Добавить reduction clause
    ADD_ALIGNMENT = auto()           # Добавить aligned
    ADD_RESTRICT = auto()            # Добавить __restrict
    PARALLELIZE = auto()             # Добавить parallel for
    OUTER_PARALLEL = auto()          # outer parallel + inner for
    RUNTIME_CHECK = auto()           # Добавить проверку на лету
    NONE = auto()                    # Ничего не делать


@dataclass(slots=True)
class StrategyProposal:
    """Предложение одной стратегии с обоснованием."""
    action: StrategyAction = StrategyAction.NONE
    pattern: LoopPattern = LoopPattern.UNKNOWN
    loop_id: str = ""
    confidence: float = 0.0      # 0.0 = guess, 1.0 = proven
    # Для code generation
    pragma_text: str = ""
    intrinsic_code: str = ""
    template_code: str = ""
    # Обоснование
    reasoning: str = ""
    # Какие архитектуры поддерживаются
    architectures: list[str] = field(default_factory=list)
    # Прошёл ли верификацию
    verified: bool = False


# ──────────────────────────────────────────────
# 7.  Факты для inference engine
# ──────────────────────────────────────────────

@dataclass(slots=True)
class Fact:
    """Один факт в рабочей памяти inference engine."""
    fact_type: str       # "loop_exists", "has_swap", "is_sequential", ...
    attributes: dict[str, object] = field(default_factory=dict)
    confidence: float = 1.0


@dataclass(slots=True)
class RuleCondition:
    """Условие правила: набор фактов, которые должны быть истинны."""
    fact_type: str
    constraints: dict[str, object] = field(default_factory=dict)


@dataclass(slots=True)
class KnowledgeRule:
    """Правило в базе знаний."""
    id: str
    name: str
    description: str
    category: str                       # "pragma", "simd", "loop", "parallel", ...
    conditions: list[RuleCondition] = field(default_factory=list)
    negative_conditions: list[RuleCondition] = field(default_factory=list)
    action: StrategyAction = StrategyAction.NONE
    priority: int = 10                  # lower = higher priority
    # Параметры действия
    action_params: dict[str, object] = field(default_factory=dict)
    # Архитектуры, для которых применимо
    architectures: list[str] = field(default_factory=list)
    # Применимые паттерны
    patterns: list[LoopPattern] = field(default_factory=list)
