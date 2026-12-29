"""LoopIR — Intermediate Representation циклов для формального анализа.

LoopIR — это слой между libclang AST и inference engine. Он:
1. Нормализует структуру циклов (for/while → единый формат)
2. Извлекает аффинные выражения индексов
3. Аннотирует паттерны доступа к памяти
4. Строит граф зависимостей между обращениями
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Optional


class AccessType(Enum):
    READ = auto()
    WRITE = auto()
    READ_WRITE = auto()   # e.g. a[i] += ...
    POINTER_SWAP = auto()


class AccessPatternKind(Enum):
    SEQUENTIAL = 1         # a[i] — stride 1
    CONSTANT_STRIDE = 2    # a[4*i] — фиксированный шаг
    VARIABLE_STRIDE = 3    # a[width*i] — переменный шаг
    GATHER = 4             # a[b[i]] — непрямой read
    SCATTER = 5            # b[a[i]] = ... — непрямой write
    REDUCTION = 6          # a[i] += expr
    INVARIANT = 7          # a[0] — не зависит от индуктора
    RANDOM = 8
    UNKNOWN = 99


class LoopKind(Enum):
    FOR = auto()
    WHILE = auto()
    DO_WHILE = auto()
    RANGE_FOR = auto()


class LoopShape(Enum):
    """Геометрия итерационного пространства."""
    ONE_D = 1
    TWO_D_PERFECT = 2           # идеально вложенный 2D
    TWO_D_IMPERFECT = 3         # неидеально вложенный 2D
    THREE_D_PERFECT = 4
    THREE_D_IMPERFECT = 5
    TRIANGULAR = 6              # границы внутреннего зависят от внешнего
    REDUCTION_LOOP = 7          # scalar reduction (single loop, no nested)
    RECURRENCE = 8              # loop-carried true dependence


class DependenceKind(Enum):
    FLOW = 1           # RAW (true dependence) — must preserve order
    ANTI = 2           # WAR — can reorder
    OUTPUT = 3         # WAW — can merge
    REDUCTION = 4      # +=, *=, min, max — commutative
    INDUCTION = 5      # i = i + step
    CONTROL = 6        # if → branch dependency
    POINTER_SWAP = 7   # tmp = a; a = b; b = tmp
    UNKNOWN = 99


class MemoryRegionKind(Enum):
    """Coarse provenance for memory referenced by a loop access."""
    POINTER_PARAM = "pointer_param"
    LOCAL_BUFFER = "local_buffer"
    GLOBAL = "global"
    UNKNOWN = "unknown"


@dataclass(slots=True)
class MemoryRegionInfo:
    """Memory object/region used by conservative alias analysis."""
    name: str
    kind: MemoryRegionKind = MemoryRegionKind.UNKNOWN
    dtype: str = "double"
    is_pointer: bool = False
    is_restrict: bool = False
    is_const: bool = False
    is_volatile: bool = False
    extent_expr: str = ""
    dimensions: tuple[str, ...] = ()
    element_size: int | None = None
    line: int = 0


@dataclass(slots=True)
class ExpressionNode:
    """Tree-shaped expression IR node extracted from libclang AST."""
    kind: str = "unknown"
    text: str = ""
    spelling: str = ""
    operator: str = ""
    children: list[ExpressionNode] = field(default_factory=list)


@dataclass(slots=True)
class AffineIndex:
    """Normalized index expression relative to one loop induction variable."""
    raw: str = ""
    normalized: str = ""
    induction_var: str = ""
    coefficient: str = "0"
    offset: str = "0"
    terms: dict[str, str] = field(default_factory=dict)
    constant: int | None = None
    is_affine: bool = False
    depends_on_loop: bool = False
    has_indirect: bool = False
    has_non_affine: bool = False
    reason: str = ""


@dataclass(slots=True)
class ExpressionSummary:
    """Compact AST summary for an expression inside a loop."""
    text: str = ""
    root: ExpressionNode | None = None
    affine: AffineIndex | None = None
    identifiers: list[str] = field(default_factory=list)
    arrays: list[str] = field(default_factory=list)
    operators: list[str] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    has_conditional: bool = False


@dataclass(slots=True)
class ScalarUpdateInfo:
    """Scalar assignment/update extracted from AST, e.g. s += a[i]."""
    target: str
    operator: str = ""
    rhs: ExpressionSummary = field(default_factory=ExpressionSummary)
    condition: ExpressionSummary | None = None
    min_max_op: str = ""
    reduction_op: str = ""
    uses: list[str] = field(default_factory=list)
    statement_idx: int = 0
    version: int = 0
    previous_version: int | None = None
    reads_previous_value: bool = False
    is_reduction_candidate: bool = False
    is_true_reduction: bool = False
    escapes_to_memory: bool = False
    blocking_reason: str = ""
    line: int = 0


@dataclass(slots=True)
class ScalarUseInfo:
    """A scalar use in a loop body, enough for SSA-lite def-use checks."""
    variable: str
    role: str = "rhs"  # rhs | condition | memory_write_rhs | memory_index
    expression: ExpressionSummary = field(default_factory=ExpressionSummary)
    statement_idx: int = 0
    version: int | None = None
    line: int = 0


@dataclass(slots=True)
class MemoryAccessInfo:
    """Одно обращение к памяти в цикле."""
    variable: str                    # имя массива
    index_expr: str                  # нормализованное выражение индекса
    access_type: AccessType = AccessType.READ
    pattern: AccessPatternKind = AccessPatternKind.UNKNOWN
    stride: int | None = None
    dtype: str = "double"
    is_volatile: bool = False
    alignment: int | None = None
    first_element_offset: int | None = None  # смещение первого элемента (байты)
    leading_dim: str | None = None  # ведущая размерность (lda, width, ...)
    index_operators: list[str] = field(default_factory=list)
    normalized_index: str = ""
    affine: AffineIndex | None = None
    index_affines: list[AffineIndex] = field(default_factory=list)
    is_affine_index: bool = False
    has_indirect_index: bool = False
    has_non_affine_index: bool = False
    memory_region: str = ""
    region_kind: MemoryRegionKind = MemoryRegionKind.UNKNOWN
    element_offset: str = ""
    offset_range: tuple[str, str] | None = None
    byte_offset_range: tuple[int, int] | None = None
    index_range_proven: bool = False
    index_range_proof: str = ""
    region_extent: str = ""
    region_dimensions: tuple[str, ...] = ()
    statement_idx: int = 0
    line: int = 0


@dataclass(slots=True)
class Bound:
    """Граница цикла."""
    expr: str
    is_inclusive: bool = True


@dataclass(slots=True)
class LoopInfo:
    """Нормализованное представление одного цикла."""
    id: str                           # "file.cpp:12:5"
    kind: LoopKind = LoopKind.FOR
    induction_var: str = ""
    lower: Optional[Bound] = None
    upper: Optional[Bound] = None
    step: int = 1
    shape: LoopShape = LoopShape.ONE_D
    memory_accesses: list[MemoryAccessInfo] = field(default_factory=list)
    nested: list[LoopInfo] = field(default_factory=list)
    parent_id: str | None = None
    line: int = 0
    col: int = 0
    source_text: str = ""
    # Результаты анализа
    is_vectorizable: bool = True
    is_parallelizable: bool = True
    has_loop_carried_dep: bool = False
    has_pointer_swap: bool = False
    pattern_name: str = ""             # "daxpy", "stencil_2d_5pt", ...
    pattern_confidence: float = 0.0
    # Данные паттерна для генерации кода
    reduction_vars: list[str] = field(default_factory=list)
    reduction_op: str = ""
    # Tiling
    is_tiled: bool = False
    tile_size: int | None = None           # шаг между блоками
    tile_dims: int = 1                     # число тайловых размерностей (TS^dims для footprint)
    inner_step: int | None = None          # шаг итерации внутри блока/тайла
    first_block_offset: int | None = None  # смещение первого блока (байты)
    # Pointer-chasing (stride): ptr_var → stride_expr ("4", "lda", "step * channels")
    stride_accesses: dict[str, str] = field(default_factory=dict)
    # AST facts collected from the loop body
    scalar_updates: list[ScalarUpdateInfo] = field(default_factory=list)
    scalar_uses: list[ScalarUseInfo] = field(default_factory=list)
    scalar_versions: dict[str, int] = field(default_factory=dict)
    function_calls: list[str] = field(default_factory=list)
    has_branching: bool = False
    has_early_exit: bool = False
    has_conditional_operator: bool = False
    # Существующая прагма перед циклом (обнаружена через token stream)
    existing_pragma: str | None = None

    def depth(self) -> int:
        d = 1
        p = self.parent_id
        while p:
            d += 1
            # parent_id — строка; для подсчёта глубины считаем вложенность
            parent = p
            # упрощённо: глубина = количество уровней в id через точки
            d = self.id.count(".") + 1 if "." in self.id else 1
            break
        return d

    @property
    def is_perfect_nest(self) -> bool:
        """Идеально вложенный: нет операторов между заголовками."""
        return self.shape in (
            LoopShape.TWO_D_PERFECT,
            LoopShape.THREE_D_PERFECT,
        )


@dataclass(slots=True)
class Signature:
    """Сигнатура функции (извлечено из парсера)."""
    name: str
    return_type: str = "void"
    pointers: list[tuple[str, str]] = field(default_factory=list)  # (type, name)
    ints: list[tuple[str, str]] = field(default_factory=list)
    floats: list[tuple[str, str]] = field(default_factory=list)
    others: list[tuple[str, str]] = field(default_factory=list)

    @property
    def is_2d(self) -> bool:
        names = {p[1] for p in self.ints}
        return "width" in names and "height" in names and "depth" not in names

    @property
    def is_3d(self) -> bool:
        names = {p[1] for p in self.ints}
        return "width" in names and "height" in names and "depth" in names


@dataclass(slots=True)
class AoSInfo:
    """Информация о доступе к структуре массивов (AoS).
    Обнаруживается при arr[index].field — поле внутри struct в массиве."""
    array_name: str                    # имя массива (particles)
    field_name: str                    # поле структуры (x)
    struct_name: str                   # имя типа структуры (Particle)
    struct_size: int | None = None     # размер структуры в байтах
    line: int = 0


@dataclass(slots=True)
class FunctionIR:
    """Полное промежуточное представление одной C++ функции."""
    signature: Signature
    loops: list[LoopInfo] = field(default_factory=list)
    source_text: str = ""
    aligned_pointers: dict[str, int] = field(default_factory=dict)  # имя → alignment в байтах
    memory_regions: dict[str, MemoryRegionInfo] = field(default_factory=dict)
    aos_accesses: list[AoSInfo] = field(default_factory=list)  # AoS-доступы
    # Индекс для быстрого доступа по id
    loop_map: dict[str, LoopInfo] = field(default_factory=dict)

    def get_loop(self, loop_id: str) -> LoopInfo | None:
        return self.loop_map.get(loop_id)


@dataclass(slots=True)
class LoopIR:
    """Корневой контейнер: набор функций + глобальный контекст."""
    functions: dict[str, FunctionIR] = field(default_factory=dict)
    source_text: str = ""
    # Мета-информация
    has_openmp_pragma: bool = False
    has_restrict: bool = False
    has_alignas: bool = False
    has_assume_aligned: bool = False
