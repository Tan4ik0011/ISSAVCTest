"""LoopIRExtractor — преобразует libclang AST → LoopIR.

Использует существующий SourceContext и analyze_affine_expression
из source.py, но строит структурированное представление (FunctionIR,
LoopInfo, MemoryAccessInfo) вместо списка плоских замечаний.
"""

from __future__ import annotations

import re
from pathlib import Path

import clang.cindex

from ..source import SourceContext, analyze_affine_expression
from .ir import (
    AccessPatternKind,
    AccessType,
    AffineIndex,
    AoSInfo,
    Bound,
    ExpressionNode,
    ExpressionSummary,
    FunctionIR,
    LoopInfo,
    LoopIR,
    LoopKind,
    LoopShape,
    MemoryAccessInfo,
    MemoryRegionInfo,
    MemoryRegionKind,
    ScalarUpdateInfo,
    ScalarUseInfo,
    Signature,
)


class LoopIRExtractor:
    """Извлекает LoopIR из libclang AST.

    Usage:
        extractor = LoopIRExtractor(source_path)
        loop_ir = extractor.extract()
    """

    def __init__(
        self, source_path: str | Path, *, extra_args: list[str] | None = None
    ):
        self.source_path = Path(source_path).resolve()
        self.extra_args = list(extra_args or [])
        self.context = SourceContext(self.source_path)
        self._loop_counter: int = 0
        self._current_aligned_pointers: dict[str, int] = {}
        self._current_memory_regions: dict[str, MemoryRegionInfo] = {}
        self._aos_seen: set[tuple[str, str, bool]] = set()
        self._aos_collected: list[AoSInfo] = []
        self._statement_counters: dict[str, int] = {}

    def _build_args(self) -> list[str]:
        """Собрать аргументы clang: язык, стандарт, include-пути."""
        ext = self.source_path.suffix.lower()
        lang = "c++" if ext in (".cpp", ".cc", ".cxx", ".hpp") else "c"
        std = "-std=c++17" if lang == "c++" else "-std=c99"

        args = ["-x", lang, std, "-w"]

        # Include-путь до директории исходника (для "header.h" стиля)
        src_dir = self.source_path.parent
        args.extend(["-I", str(src_dir)])

        # PolyBench: проверим, есть ли utilities/polybench.h выше по дереву
        if ext in (".c", ".cpp", ".cc"):
            needle = src_dir
            for _ in range(6):  # максимум 6 уровней вверх
                candidate = needle / "utilities"
                if (candidate / "polybench.h").exists():
                    args.extend(["-I", str(candidate)])
                    break
                parent = needle.parent
                if parent == needle:
                    break
                needle = parent

        args.extend(self.extra_args)
        return args

    def extract(self) -> LoopIR | None:
        """Главная точка входа: парсит файл и возвращает LoopIR."""
        try:
            index = clang.cindex.Index.create()
            tu = index.parse(
                str(self.source_path),
                args=self._build_args(),
                options=(
                    clang.cindex.TranslationUnit.PARSE_DETAILED_PROCESSING_RECORD
                ),
            )
        except clang.cindex.LibclangError:
            return None

        if not tu.cursor:
            return None

        loop_ir = LoopIR(source_text=self.context.text)

        # Обходим функции верхнего уровня, включая прозрачные C++-контексты.
        # Шаблоны и namespace раньше молча исчезали из LoopIR, хотя их тело
        # описывается теми же FOR_STMT и не требует приближений при извлечении.
        def visit(children):
            for child in children:
                if child.kind in {
                    clang.cindex.CursorKind.NAMESPACE,
                    clang.cindex.CursorKind.LINKAGE_SPEC,
                }:
                    visit(child.get_children())
                    continue
                if (
                    child.kind
                    in {
                        clang.cindex.CursorKind.FUNCTION_DECL,
                        clang.cindex.CursorKind.FUNCTION_TEMPLATE,
                    }
                    and self._cursor_is_from_source_file(child)
                ):
                    func_ir = self._extract_function(child)
                    if func_ir:
                        loop_ir.functions[func_ir.signature.name] = func_ir

        visit(tu.cursor.get_children())

        # Мета-информация о файле
        loop_ir.has_restrict = bool(
            re.search(r'\b(?:__restrict__|__restrict|restrict)\b', self.context.text)
        )
        loop_ir.has_openmp_pragma = "#pragma omp" in self.context.text
        loop_ir.has_alignas = "alignas" in self.context.text or "__attribute__((aligned" in self.context.text
        loop_ir.has_assume_aligned = (
            "__builtin_assume_aligned" in self.context.text
            or "__assume_aligned" in self.context.text
        )

        # Token-based #pragma → for linking (Item 3)
        self._find_pragma_for_loops(tu, loop_ir)

        return loop_ir

    def _cursor_is_from_source_file(self, cursor: clang.cindex.Cursor) -> bool:
        """Exclude declarations imported from system and project headers.

        A translation unit cursor exposes every declaration reached through
        includes.  Treating those declarations as functions of the analyzed
        file makes call-graph construction quadratic on real applications and
        can also associate header coordinates with the wrong SourceContext.
        """
        location_file = cursor.location.file
        if location_file is None:
            return False
        try:
            return Path(location_file.name).resolve() == self.source_path
        except (OSError, RuntimeError, ValueError):
            return False

    # ── AST pragma analysis ──────────────────────────────────────────

    def _find_pragma_for_loops(
        self,
        tu: clang.cindex.TranslationUnit,
        loop_ir: LoopIR,
    ) -> None:
        """Token-based #pragma → for association, replaces text-based 3-line scan.

        Uses libclang token stream to find all #pragma directives and links
        each to the ensuing for-statement.  Handles:
          - Comments between #pragma and for
          - `#pragma omp parallel for` (the for-keyword on the pragma line
            is part of the directive, not the target loop)
          - Multi-line pragmas
        """
        try:
            tokens = list(tu.cursor.get_tokens())
        except Exception:
            return

        from clang.cindex import TokenKind

        i = 0
        while i < len(tokens):
            t = tokens[i]
            if t.kind == TokenKind.PUNCTUATION and t.spelling == '#':
                if i + 1 < len(tokens) and tokens[i + 1].kind == TokenKind.IDENTIFIER and tokens[i + 1].spelling == 'pragma':
                    pragma_line = t.location.line
                    pragma_start = i
                    # Сканируем до for на ДРУГОЙ строке (прагма может содержать for:
                    # #pragma omp parallel for — for на той же строке, это не target)
                    j = i + 2
                    while j < len(tokens):
                        tj = tokens[j]
                        if tj.kind == TokenKind.KEYWORD and tj.spelling == 'for' and tj.location.line != pragma_line:
                            # Токены от `#` до этого for — текст прагмы
                            pragma_tokens = tokens[pragma_start:j]
                            # Пропускаем комментарии между прагмой и for
                            pragma_text_parts = []
                            for pt in pragma_tokens:
                                if pt.kind != TokenKind.COMMENT:
                                    pragma_text_parts.append(pt.spelling)
                            pragma_text = ' '.join(pragma_text_parts)
                            # Убираем начальный `# `
                            pragma_text = pragma_text.replace('# ', '#')

                            # Ищем цикл с совпадающей строкой
                            for func in loop_ir.functions.values():
                                for loop in func.loops:
                                    if loop.line == tj.location.line:
                                        loop.existing_pragma = pragma_text
                                        break
                            i = j
                            break
                        j += 1
            i += 1

    # ── extraction helpers ──────────────────────────────────────────

    def _extract_function(self, node: clang.cindex.Cursor) -> FunctionIR | None:
        """Извлечь FunctionIR из CursorKind.FUNCTION_DECL."""
        sig_and_align = self._extract_signature(node)
        if sig_and_align is None:
            return None
        sig, param_alignments, memory_regions = sig_and_align

        func_ir = FunctionIR(
            signature=sig,
            source_text=self.context.code(node),
            aligned_pointers=param_alignments,
            memory_regions=memory_regions,
        )

        # Сохраняем выровненные указатели для детекции first_element_offset
        self._current_aligned_pointers = dict(param_alignments)
        self._current_memory_regions = dict(memory_regions)

        for child in node.get_children():
            self._extract_loops(child, func_ir, parent_id=None)

        # Парсим __builtin_assume_aligned в теле этой функции
        ftext = self.context.code(node)
        for m in re.finditer(
            r'__builtin_assume_aligned\s*\(\s*(\w+)\s*,\s*(\d+)', ftext
        ):
            func_ir.aligned_pointers[m.group(1)] = int(m.group(2))
        for m in re.finditer(
            r'__assume_aligned\s*\(\s*(\w+)\s*,\s*(\d+)', ftext
        ):
            func_ir.aligned_pointers[m.group(1)] = int(m.group(2))
        # align_value из __attribute__((align_value(N))) на параметрах
        sig_text = self.context.code(node)
        for m in re.finditer(
            r'__attribute__\s*\(\s*\(\s*align_value\s*\(\s*(\d+)\s*\)\s*\)\s*\)',
            sig_text
        ):
            # Не знаем имя параметра — не парсим
            pass
            # Ищем имя указателя справа от атрибута (в пределах этой функции)
            after = sig_text[m.end():]
            ptr_m = re.search(r'\b(\w+)\s*(?:,|\))', after)
            if ptr_m:
                func_ir.aligned_pointers[ptr_m.group(1)] = int(m.group(1))

        # aligned_alloc / posix_memalign в теле функции
        for m in re.finditer(
            r'(?:aligned_alloc|posix_memalign)\s*\(', ftext
        ):
            # Парсим аргументы: aligned_alloc(alignment, size) или posix_memalign(&ptr, alignment, size)
            args_text = ftext[m.end():]
            # Ищем первое число (alignment)
            al_m = re.search(r'\s*(\d+)', args_text)
            if al_m and int(al_m.group(1)) > 0:
                # Для aligned_alloc возвращаемый указатель присваивается переменной
                assign_before = ftext[:m.end()].strip()
                assign_m = re.search(r'(\w+)\s*=\s*(?:\(\s*\w+\s*\*\s*\))?\s*aligned_alloc', assign_before)
                if assign_m:
                    func_ir.aligned_pointers[assign_m.group(1)] = int(al_m.group(1))

        # Построить индекс
        for loop in func_ir.loops:
            func_ir.loop_map[loop.id] = loop
            self._index_nested(loop, func_ir)

        # Вычислить tile_dims для всех tiled-циклов
        self._compute_tile_dims(func_ir)

        # aligned_alloc / posix_memalign / _mm_malloc в теле функции
        for m in re.finditer(
            r'(?:aligned_alloc|posix_memalign|_mm_malloc)\s*\(', ftext
        ):
            args_text = ftext[m.end():]
            # Ищем первое число (alignment)
            al_m = re.search(r'\s*(\d+)', args_text)
            if al_m and int(al_m.group(1)) > 0:
                # Для aligned_alloc/_mm_malloc возвращаемый указатель присваивается переменной
                assign_before = ftext[:m.end()].strip()
                # Совпадаем: ptr = aligned_alloc(...) или ptr = _mm_malloc(...)
                assign_m = re.search(r'(\w+)\s*=\s*(?:\(\s*\w+\s*\*\s*\))?\s*(?:aligned_alloc|_mm_malloc)', assign_before)
                if assign_m:
                    func_ir.aligned_pointers[assign_m.group(1)] = int(al_m.group(1))
                # Для posix_memalign: posix_memalign(&ptr, alignment, size)
                posix_m = re.search(r'posix_memalign\s*\(\s*&\s*(\w+)', ftext[m.start():m.end()+50])
                if posix_m:
                    func_ir.aligned_pointers[posix_m.group(1)] = int(al_m.group(1))

        # После body-level детекции выравнивания обновляем first_element_offset
        self._current_aligned_pointers = dict(func_ir.aligned_pointers)
        self._update_first_element_offsets(func_ir)
        func_ir.memory_regions = dict(self._current_memory_regions)

        # Копируем AoS-информацию в func_ir
        if self._aos_collected:
            func_ir.aos_accesses = list(self._aos_collected)
            self._aos_collected.clear()
            self._aos_seen.clear()

        return func_ir

    def _index_nested(self, loop: LoopInfo, func_ir: FunctionIR) -> None:
        for child in loop.nested:
            func_ir.loop_map[child.id] = child
            self._index_nested(child, func_ir)

    def _extract_signature(
        self, node: clang.cindex.Cursor
    ):
        """Извлечь сигнатуру из объявления функции + выравнивание параметров."""
        name = node.spelling
        if not name:
            return None

        # Парсим возвращаемый тип
        return_type = "void"
        try:
            return_type = node.result_type.spelling or "void"
        except Exception:
            pass

        # Парсим параметры + выравнивание
        pointers: list[tuple[str, str]] = []
        ints: list[tuple[str, str]] = []
        floats: list[tuple[str, str]] = []
        others: list[tuple[str, str]] = []
        param_alignments: dict[str, int] = {}  # имя параметра -> alignment
        memory_regions: dict[str, MemoryRegionInfo] = {}

        for child in node.get_children():
            if child.kind != clang.cindex.CursorKind.PARM_DECL:
                continue
            ptype = child.type.spelling or ""
            pname = child.spelling or ""
            if not pname:
                continue

            try:
                param_text = self.context.code(child)
            except Exception:
                param_text = ptype
            dimensions = tuple(
                item.strip()
                for item in re.findall(r"\[\s*([^\]]+)\s*\]", ptype or param_text)
                if item.strip()
            )

            # Pointer and C array parameters.  Function parameters declared as
            # T a[N][M] decay to pointers even when libclang spells the type as
            # an array rather than with an explicit '*'.
            if "*" in ptype or "[" in ptype or "[" in param_text:
                base = re.split(r"[\[*]", ptype, maxsplit=1)[0].strip(" ()")
                is_restrict = bool(
                    re.search(r'\b(?:__restrict__|__restrict|restrict)\b', ptype)
                    or re.search(r'\b(?:__restrict__|__restrict|restrict)\b', param_text)
                )
                is_const = "const" in ptype.split("*", 1)[0].split()
                is_volatile_param = "volatile" in ptype.split("*", 1)[0].split()
                base = re.sub(r'\b(?:const|__restrict|volatile|restrict)\s*', '', base).strip()
                if not base:
                    base = child.type.get_canonical().spelling or "double"
                pointers.append((base, pname))
                memory_regions[pname] = MemoryRegionInfo(
                    name=pname,
                    kind=MemoryRegionKind.POINTER_PARAM,
                    dtype=base,
                    is_pointer=True,
                    is_restrict=is_restrict,
                    is_const=is_const,
                    is_volatile=is_volatile_param,
                    extent_expr=",".join(dimensions),
                    dimensions=dimensions,
                    element_size=self._element_size(base),
                    line=child.location.line,
                )

                # Выравнивание параметра: alignas(N) или __attribute__((aligned(N)))
                try:
                    param_text = self.context.code(child)
                    # alignas(N)
                    am = re.search(r'alignas\s*\(\s*(\d+)\s*\)', param_text)
                    if am:
                        param_alignments[pname] = int(am.group(1))
                    else:
                        # __attribute__((aligned(N)))
                        am = re.search(r'__attribute__\s*\(\s*\(\s*aligned\s*\(\s*(\d+)\s*\)\s*\)\s*\)', param_text)
                        if am:
                            param_alignments[pname] = int(am.group(1))
                        else:
                            # __attribute__((align_value(N)))
                            am = re.search(r'__attribute__\s*\(\s*\(\s*align_value\s*\(\s*(\d+)\s*\)\s*\)\s*\)', param_text)
                            if am:
                                param_alignments[pname] = int(am.group(1))
                except Exception:
                    pass
            elif any(kw in ptype for kw in ("int", "short", "long", "size_t", "unsigned",
                                             "int8_t", "int16_t", "int32_t", "int64_t",
                                             "uint8_t", "uint16_t", "uint32_t", "uint64_t",
                                             "char", "bool")):
                ints.append(("int", pname))
            elif any(kw in ptype for kw in ("double", "float")):
                floats.append((ptype, pname))
            else:
                others.append((ptype, pname))

        return Signature(
            name=name,
            return_type=return_type,
            pointers=pointers,
            ints=ints,
            floats=floats,
            others=others,
        ), param_alignments, memory_regions

    def _extract_loops(
        self,
        node: clang.cindex.Cursor,
        func_ir: FunctionIR,
        parent_id: str | None,
    ) -> None:
        """Рекурсивно извлечь LoopInfo из AST."""
        if node.kind == clang.cindex.CursorKind.FOR_STMT:
            loop = self._extract_for_loop(node, func_ir, parent_id)
            if loop:
                func_ir.loops.append(loop)
                # Рекурсивно извлекаем все уровни вложенных циклов
                self._extract_nested_loops(node, loop, func_ir)
                # Классифицируем форму цикла (после заполнения nested)
                self._classify_shape(loop)
                # Рекурсивная классификация всех вложенных циклов
                stack = list(loop.nested)
                while stack:
                    n = stack.pop()
                    self._classify_shape(n)
                    stack.extend(n.nested)
                # _detect_tiling для ВСЕХ циклов во вложенности (не только внешнего)
                tiling_stack = [loop]
                while tiling_stack:
                    tl = tiling_stack.pop()
                    self._detect_tiling(tl)
                    tiling_stack.extend(tl.nested)
        else:
            if node.kind == clang.cindex.CursorKind.VAR_DECL:
                self._register_local_memory_region(node)
            for child in node.get_children():
                self._extract_loops(child, func_ir, parent_id)

    def _extract_nested_loops(
        self,
        node: clang.cindex.Cursor,
        parent_loop: LoopInfo,
        func_ir: FunctionIR,
    ) -> None:
        """Рекурсивно извлечь вложенные циклы всех уровней."""
        for child in node.get_children():
            if child.kind == clang.cindex.CursorKind.COMPOUND_STMT:
                for stmt in child.get_children():
                    if stmt.kind == clang.cindex.CursorKind.FOR_STMT:
                        nested_loop = self._extract_for_loop(
                            stmt, func_ir, parent_loop.id
                        )
                        if nested_loop:
                            parent_loop.nested.append(nested_loop)
                            # Рекурсивно ищем циклы внутри найденного
                            self._extract_nested_loops(stmt, nested_loop, func_ir)
            elif child.kind == clang.cindex.CursorKind.FOR_STMT:
                # Brace-less for: for(...) for(...) — тело внешнего цикла НЕ обёрнуто в { }
                nested_loop = self._extract_for_loop(
                    child, func_ir, parent_loop.id
                )
                if nested_loop:
                    parent_loop.nested.append(nested_loop)
                    self._extract_nested_loops(child, nested_loop, func_ir)

    def _extract_for_loop(
        self,
        node: clang.cindex.Cursor,
        func_ir: FunctionIR,
        parent_id: str | None,
    ) -> LoopInfo | None:
        """Извлечь LoopInfo из CursorKind.FOR_STMT."""
        self._loop_counter += 1
        loop_id = f"{self.source_path.name}:{node.location.line}:{node.location.column}"

        # Индукционная переменная
        induction_var = self.context.loop_variable(node)
        if not induction_var:
            return None

        # Границы
        lower, upper, step = self._extract_bounds(node, induction_var)

        loop = LoopInfo(
            id=loop_id,
            kind=LoopKind.FOR,
            induction_var=induction_var,
            lower=lower,
            upper=upper,
            step=step,
            parent_id=parent_id,
            line=node.location.line,
            col=node.location.column,
            source_text=self.context.code(node),
        )
        self._statement_counters[loop.id] = 0

        # Извлекаем обращения к памяти
        self._extract_memory_accesses(node, loop, induction_var)

        return loop

    def _extract_bounds(
        self, node: clang.cindex.Cursor, induction_var: str
    ) -> tuple[Bound | None, Bound | None, int]:
        """Извлечь нижнюю/верхнюю границу и шаг из for-цикла."""
        text = self.context.code(node)
        step = 1

        try:
            # Парсим header: for (init; condition; increment)
            # Ищем шаг: i++, i += 4, i = i + 4, i += BLOCK
            inc_match = re.search(
                rf'{re.escape(induction_var)}\s*(\+=|=)\s*'
                rf'{re.escape(induction_var)}\s*\+\s*(\d+)',
                text,
            )
            if inc_match:
                step = int(inc_match.group(2))

            if not inc_match:
                inc_match = re.search(
                    rf'{re.escape(induction_var)}\s*\+=\s*(\d+)',
                    text,
                )
                if inc_match:
                    step = int(inc_match.group(1))

            # Шаг через переменную (не число): ti += BLOCK, ti = ti + TS
            if not inc_match:
                inc_match = re.search(
                    rf'{re.escape(induction_var)}\s*\+=\s*(\w+)',
                    text,
                )
                if inc_match:
                    var_name = inc_match.group(1)
                    resolved = self._resolve_const_int(var_name, node)
                    step = resolved if resolved is not None else 2

            if not inc_match:
                inc_match = re.search(
                    rf'{re.escape(induction_var)}\s*=\s*{re.escape(induction_var)}\s*\+\s*(\w+)',
                    text,
                )
                if inc_match:
                    var_name = inc_match.group(1)
                    resolved = self._resolve_const_int(var_name, node)
                    step = resolved if resolved is not None else 2

            inc_match2 = re.search(
                rf'{re.escape(induction_var)}\+\+',
                text,
            )
            if inc_match2:
                step = 1

            # Ищем условие: i < N, i <= N-1
            cond_match = re.search(
                rf'{re.escape(induction_var)}\s*(<|<=)\s*([^;)]+)',
                text,
            )
            if cond_match:
                op = cond_match.group(1)
                upper_expr = cond_match.group(2).strip()
                upper = Bound(
                    expr=upper_expr,
                    is_inclusive=(op == "<="),
                )
            else:
                upper = None

            # Ищем инициализацию: int i = 0, i = 1
            init_match = re.search(
                rf'{re.escape(induction_var)}\s*=\s*([^;]+)',
                text,
            )
            if init_match:
                lower_expr = init_match.group(1).strip()
                lower = Bound(expr=lower_expr, is_inclusive=True)
            else:
                lower = None

            return lower, upper, step
        except Exception:
            return None, None, 1

    def _extract_memory_accesses(
        self,
        node: clang.cindex.Cursor,
        loop: LoopInfo,
        induction_var: str,
    ) -> None:
        """Извлечь обращения к памяти из тела цикла."""
        seen: set[tuple[str, str, bool]] = set()

        walked = False
        for child in node.get_children():
            if child.kind == clang.cindex.CursorKind.COMPOUND_STMT:
                self._walk_for_accesses(
                    child, loop, induction_var, seen
                )
                walked = True
        # Brace-less for: тело — не COMPOUND_STMT, а одиночный оператор или for
        if not walked:
            body = list(node.get_children())[-1] if list(node.get_children()) else None
            if body and body.kind != clang.cindex.CursorKind.FOR_STMT:
                # Только если тело НЕ вложенный for (его access'ы обработает
                # вложенный цикл самостоятельно)
                self._walk_for_accesses(body, loop, induction_var, seen)

    # -- helpers для определения оператора бинарного выражения --
    @staticmethod
    def _op_is_assignment(text: str) -> bool:
        """Проверить, является ли текст бинарного оператора присваиванием =."""
        return bool(re.search(r'(?<![<>=!])=(?!=)', text))

    @staticmethod
    def _op_is_compound_assign(text: str) -> bool:
        """Проверить, является ли текст compound-присваиванием (+=, -=, ...)."""
        return bool(re.search(r'[-+*/%&|^]=(?!=)', text))

    _AST_OPERATORS = {
        "=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=",
        "+", "-", "*", "/", "%", "<", ">", "<=", ">=", "==", "!=",
        "&&", "||", "&", "|", "^", "++", "--", "?", ":",
    }
    _IGNORED_CALLS = {
        "__builtin_assume_aligned",
        "__assume_aligned",
        "__builtin_prefetch",
        "assume_aligned",
        "min",
        "max",
        "fmin",
        "fmax",
    }

    @staticmethod
    def _append_unique(items: list[str], value: str) -> None:
        if value and value not in items:
            items.append(value)

    def _token_spellings(self, node: clang.cindex.Cursor) -> list[str]:
        try:
            return [token.spelling for token in node.get_tokens()]
        except Exception:
            return []

    def _array_name_from_subscript(self, node: clang.cindex.Cursor) -> str:
        children = list(node.get_children())
        if not children:
            return ""
        base = self._unwrap_expr(children[0])
        if base.kind == clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
            return self._array_name_from_subscript(base)
        return base.spelling or ""

    def _scalar_name(self, node: clang.cindex.Cursor) -> str:
        node = self._unwrap_expr(node)
        if node.kind == clang.cindex.CursorKind.DECL_REF_EXPR:
            return node.spelling or ""
        if node.spelling:
            return node.spelling
        text = self.context.code(node).strip()
        return text if text.isidentifier() else ""

    def _operator_from_tokens(self, node: clang.cindex.Cursor) -> str:
        tokens = self._token_spellings(node)
        for op in ("+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "++", "--", "="):
            if op in tokens:
                return op
        for token in tokens:
            if token in self._AST_OPERATORS:
                return token
        return ""

    def _binary_operator(self, node: clang.cindex.Cursor) -> str:
        """Return the operator for a libclang binary node using source ranges."""
        return self.context.binary_operator(node) or self._operator_from_tokens(node)

    def _expression_node(self, node: clang.cindex.Cursor | None) -> ExpressionNode | None:
        """Build a tree-shaped expression IR node from a libclang cursor."""
        if node is None:
            return None

        raw = self.context.code(node).strip()
        cur = self._unwrap_expr(node)
        if cur is not node:
            nested = self._expression_node(cur)
            if nested and raw:
                nested.text = raw
            return nested

        kind = cur.kind
        children = list(cur.get_children())
        child_nodes = [
            item for item in (self._expression_node(child) for child in children)
            if item is not None
        ]

        if kind == clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
            return ExpressionNode(
                kind="subscript",
                text=raw,
                spelling=self._array_name_from_subscript(cur),
                children=child_nodes,
            )

        if kind == clang.cindex.CursorKind.CALL_EXPR:
            name = cur.spelling or ""
            if not name:
                name = raw.split("(", 1)[0].split("::")[-1].strip()
            return ExpressionNode(
                kind="call",
                text=raw,
                spelling=name,
                children=child_nodes,
            )

        if kind == clang.cindex.CursorKind.DECL_REF_EXPR:
            return ExpressionNode(kind="identifier", text=raw, spelling=cur.spelling or raw)

        if kind == clang.cindex.CursorKind.INTEGER_LITERAL:
            return ExpressionNode(kind="integer", text=raw, spelling=raw)

        if kind == clang.cindex.CursorKind.FLOATING_LITERAL:
            return ExpressionNode(kind="floating", text=raw, spelling=raw)

        if kind == clang.cindex.CursorKind.STRING_LITERAL:
            return ExpressionNode(kind="string", text=raw, spelling=raw)

        if kind == clang.cindex.CursorKind.CHARACTER_LITERAL:
            return ExpressionNode(kind="character", text=raw, spelling=raw)

        if kind == clang.cindex.CursorKind.CXX_BOOL_LITERAL_EXPR:
            return ExpressionNode(kind="boolean", text=raw, spelling=raw)

        if kind == clang.cindex.CursorKind.MEMBER_REF_EXPR:
            return ExpressionNode(
                kind="member",
                text=raw,
                spelling=cur.spelling or "",
                children=child_nodes,
            )

        if kind == clang.cindex.CursorKind.UNARY_OPERATOR:
            return ExpressionNode(
                kind="unary",
                text=raw,
                operator=self._operator_from_tokens(cur),
                children=child_nodes,
            )

        if kind == clang.cindex.CursorKind.BINARY_OPERATOR:
            return ExpressionNode(
                kind="binary",
                text=raw,
                operator=self._binary_operator(cur),
                children=child_nodes,
            )

        if kind == clang.cindex.CursorKind.COMPOUND_ASSIGNMENT_OPERATOR:
            return ExpressionNode(
                kind="compound_assignment",
                text=raw,
                operator=self._operator_from_tokens(cur),
                children=child_nodes,
            )

        if kind == clang.cindex.CursorKind.CONDITIONAL_OPERATOR:
            return ExpressionNode(
                kind="conditional",
                text=raw,
                operator="?:",
                children=child_nodes,
            )

        if kind == clang.cindex.CursorKind.PAREN_EXPR and len(child_nodes) == 1:
            child_nodes[0].text = raw or child_nodes[0].text
            return child_nodes[0]

        return ExpressionNode(
            kind=kind.name.lower(),
            text=raw,
            spelling=cur.spelling or "",
            operator=self._operator_from_tokens(cur),
            children=child_nodes,
        )

    @staticmethod
    def _walk_expression(node: ExpressionNode | None):
        if node is None:
            return
        stack = [node]
        while stack:
            cur = stack.pop()
            yield cur
            stack.extend(reversed(cur.children))

    @staticmethod
    def _parse_int_literal(value: str) -> int | None:
        try:
            return int(value.strip(), 0)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _element_size(dtype: str) -> int:
        clean = re.sub(r'\b(?:const|volatile|restrict|__restrict__|__restrict)\b', '', dtype or "")
        clean = clean.replace("*", "").strip()
        if clean in {"double", "int64_t", "uint64_t", "long long"}:
            return 8
        if clean in {"float", "int", "unsigned", "unsigned int", "int32_t", "uint32_t"}:
            return 4
        if clean in {"short", "short int", "int16_t", "uint16_t"}:
            return 2
        if clean in {"char", "unsigned char", "int8_t", "uint8_t", "bool"}:
            return 1
        if "double" in clean or "64_t" in clean:
            return 8
        if "float" in clean or "int" in clean:
            return 4
        return 8

    @classmethod
    def _clean_dtype(cls, dtype: str) -> str:
        clean = re.sub(r'\[[^\]]*\]', '', dtype or "")
        clean = re.sub(r'\b(?:const|volatile|restrict|__restrict__|__restrict)\b', '', clean)
        clean = clean.replace("*", "").strip()
        return clean or "double"

    @staticmethod
    def _is_zero_expr(value: str) -> bool:
        return value.strip() in {"", "0", "+0", "-0"}

    @staticmethod
    def _is_one_expr(value: str) -> bool:
        return value.strip() in {"1", "+1"}

    @classmethod
    def _format_product(cls, left: str, right: str) -> str:
        left = left.strip()
        right = right.strip()
        if cls._is_zero_expr(left) or cls._is_zero_expr(right):
            return "0"
        if cls._is_one_expr(left):
            return right
        if cls._is_one_expr(right):
            return left
        left_int = cls._parse_int_literal(left)
        right_int = cls._parse_int_literal(right)
        if left_int is not None and right_int is not None:
            return str(left_int * right_int)
        return f"{left} * {right}"

    @classmethod
    def _format_sum(cls, parts: list[str]) -> str:
        result: list[str] = []
        const_total = 0
        for part in parts:
            item = part.strip()
            if not item or cls._is_zero_expr(item):
                continue
            parsed = cls._parse_int_literal(item)
            if parsed is not None:
                const_total += parsed
            else:
                result.append(item)
        if const_total:
            result.append(str(const_total))
        if not result:
            return "0"
        text = result[0]
        for item in result[1:]:
            if item.startswith("-"):
                text += f" - {item[1:].strip()}"
            else:
                text += f" + {item}"
        return text

    @classmethod
    def _negate_expr(cls, value: str) -> str:
        value = value.strip()
        if cls._is_zero_expr(value):
            return "0"
        parsed = cls._parse_int_literal(value)
        if parsed is not None:
            return str(-parsed)
        if value.startswith("-"):
            return value[1:].strip()
        return f"-({value})"

    @classmethod
    def _format_affine_normalized(cls, induction_var: str, coefficient: str, offset: str) -> str:
        pieces: list[str] = []
        coeff = coefficient.strip()
        off = offset.strip()
        if induction_var and not cls._is_zero_expr(coeff):
            if cls._is_one_expr(coeff):
                pieces.append(induction_var)
            elif coeff == "-1":
                pieces.append(f"-{induction_var}")
            else:
                pieces.append(cls._format_product(coeff, induction_var))
        if not cls._is_zero_expr(off):
            pieces.append(off)
        return cls._format_sum(pieces)

    def _normalize_affine_index(
        self,
        node: clang.cindex.Cursor | None,
        induction_var: str,
    ) -> AffineIndex:
        raw = self.context.code(node).strip() if node is not None else ""
        root = self._expression_node(node)
        has_indirect = any(item.kind == "subscript" for item in self._walk_expression(root))
        operators = [
            item.operator for item in self._walk_expression(root)
            if item.operator
        ]
        calls = [item.spelling for item in self._walk_expression(root) if item.kind == "call"]
        non_affine_op = any(op in {"/", "%", "^", "<<", ">>"} for op in operators)
        reason = ""

        coefficient = "0"
        offset = "0"
        valid = False
        try:
            if node is not None:
                affine = analyze_affine_expression(
                    self._unwrap_expr(node), induction_var, self.context
                )
                coefficient = affine.coefficient
                offset = affine.offset
                valid = affine.valid
        except Exception:
            valid = False

        constant = self._parse_int_literal(offset) if self._parse_int_literal(coefficient) == 0 else None
        has_non_affine = has_indirect or non_affine_op or bool(calls) or not valid
        if has_indirect:
            reason = "indirect_index"
        elif non_affine_op:
            reason = "non_affine_operator"
        elif calls:
            reason = "call_in_index"
        elif not valid:
            reason = "not_affine"

        normalized = (
            self._format_affine_normalized(induction_var, coefficient, offset)
            if valid and not has_non_affine
            else " ".join(raw.split())
        )
        depends_on_loop = bool(induction_var) and not self._is_zero_expr(coefficient)
        terms: dict[str, str] = {}
        if depends_on_loop:
            terms[induction_var] = coefficient

        return AffineIndex(
            raw=raw,
            normalized=normalized,
            induction_var=induction_var,
            coefficient=coefficient,
            offset=offset,
            terms=terms,
            constant=constant,
            is_affine=valid and not has_non_affine,
            depends_on_loop=depends_on_loop,
            has_indirect=has_indirect,
            has_non_affine=has_non_affine,
            reason=reason,
        )

    def _expression_summary(
        self,
        node: clang.cindex.Cursor | None,
        induction_var: str = "",
    ) -> ExpressionSummary:
        if node is None:
            return ExpressionSummary()

        summary = ExpressionSummary(
            text=self.context.code(node).strip(),
            root=self._expression_node(node),
        )
        if induction_var:
            summary.affine = self._normalize_affine_index(node, induction_var)

        def visit(cur: clang.cindex.Cursor) -> None:
            kind = cur.kind
            if kind == clang.cindex.CursorKind.DECL_REF_EXPR:
                self._append_unique(summary.identifiers, cur.spelling or "")
            elif kind == clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
                self._append_unique(summary.arrays, self._array_name_from_subscript(cur))
            elif kind == clang.cindex.CursorKind.CALL_EXPR:
                name = cur.spelling or ""
                if not name:
                    text = self.context.code(cur).strip()
                    name = text.split("(", 1)[0].split("::")[-1].strip()
                self._append_unique(summary.calls, name)
            elif kind == clang.cindex.CursorKind.CONDITIONAL_OPERATOR:
                summary.has_conditional = True

            for token in self._token_spellings(cur):
                if token in self._AST_OPERATORS:
                    self._append_unique(summary.operators, token)

            for child in cur.get_children():
                visit(child)

        visit(node)
        return summary

    def _record_function_call(self, loop: LoopInfo, node: clang.cindex.Cursor) -> None:
        name = node.spelling or ""
        if not name:
            text = self.context.code(node).strip()
            name = text.split("(", 1)[0].split("::")[-1].strip()
        if not name or name in self._IGNORED_CALLS:
            return
        self._append_unique(loop.function_calls, name)

    def _next_statement_idx(self, loop: LoopInfo) -> int:
        current = self._statement_counters.get(loop.id, 0) + 1
        self._statement_counters[loop.id] = current
        return current

    @staticmethod
    def _scalar_identifiers(summary: ExpressionSummary, loop: LoopInfo) -> list[str]:
        skip = set(summary.arrays)
        skip.add(loop.induction_var)
        result: list[str] = []
        for name in summary.identifiers:
            if not name or name in skip:
                continue
            if name not in result:
                result.append(name)
        return result

    def _record_scalar_uses(
        self,
        loop: LoopInfo,
        summary: ExpressionSummary,
        role: str,
        statement_idx: int,
        line: int,
    ) -> list[str]:
        used = self._scalar_identifiers(summary, loop)
        for name in used:
            loop.scalar_uses.append(
                ScalarUseInfo(
                    variable=name,
                    role=role,
                    expression=summary,
                    statement_idx=statement_idx,
                    version=loop.scalar_versions.get(name),
                    line=line,
                )
            )
        return used

    def _record_memory_rhs_scalar_uses(
        self,
        loop: LoopInfo,
        rhs_node: clang.cindex.Cursor | None,
        statement_idx: int,
        line: int,
        induction_var: str,
    ) -> None:
        if rhs_node is None:
            return
        summary = self._expression_summary(rhs_node, induction_var)
        self._record_scalar_uses(
            loop, summary, "memory_write_rhs", statement_idx, line
        )

    def _assign_statement_idx(
        self,
        loop: LoopInfo,
        info: MemoryAccessInfo,
        statement_idx: int | None = None,
    ) -> int:
        idx = statement_idx if statement_idx is not None else self._next_statement_idx(loop)
        info.statement_idx = idx
        self._annotate_access_range(loop, info)
        return idx

    def _register_local_memory_region(self, node: clang.cindex.Cursor) -> None:
        name = node.spelling or ""
        if not name:
            return
        try:
            type_name = node.type.spelling or ""
        except Exception:
            type_name = ""
        type_kind = getattr(getattr(node, "type", None), "kind", None)
        kind_name = getattr(type_kind, "name", "")
        is_array = "[" in type_name or "ARRAY" in kind_name
        is_pointer = "*" in type_name
        if not is_array and not is_pointer:
            return

        region_kind = (
            MemoryRegionKind.LOCAL_BUFFER if is_array else MemoryRegionKind.UNKNOWN
        )
        extent_expr = ""
        match = re.search(r'\[([^\]]*)\]', type_name)
        if match:
            extent_expr = match.group(1).strip()
        elif is_array:
            tokens = self._token_spellings(node)
            for pos, token in enumerate(tokens):
                if token == "[" and pos + 1 < len(tokens):
                    extent_expr = tokens[pos + 1]
                    break

        dtype = self._clean_dtype(type_name)
        self._current_memory_regions[name] = MemoryRegionInfo(
            name=name,
            kind=region_kind,
            dtype=dtype,
            is_pointer=is_pointer,
            is_restrict=False,
            is_const="const" in type_name.split(),
            is_volatile="volatile" in type_name.split(),
            extent_expr=extent_expr,
            element_size=self._element_size(dtype),
            line=node.location.line,
        )

    def _annotate_memory_region(self, info: MemoryAccessInfo) -> None:
        base_name = (info.variable or "").split(".", 1)[0]
        region = self._current_memory_regions.get(base_name)
        if region is None:
            region = MemoryRegionInfo(
                name=base_name or info.variable,
                kind=MemoryRegionKind.UNKNOWN,
                dtype=info.dtype,
                element_size=self._element_size(info.dtype),
                line=info.line,
            )
            if base_name:
                self._current_memory_regions.setdefault(base_name, region)
        info.memory_region = region.name
        info.region_kind = region.kind
        info.element_offset = info.normalized_index or info.index_expr
        info.region_extent = region.extent_expr
        info.region_dimensions = region.dimensions

    def _annotate_access_range(self, loop: LoopInfo, info: MemoryAccessInfo) -> None:
        self._annotate_memory_region(info)
        affine = info.affine
        if affine is None or not affine.is_affine or not affine.depends_on_loop:
            return
        coeff = self._parse_int_literal(affine.terms.get(loop.induction_var, ""))
        offset = self._parse_int_literal(affine.offset)
        lower = self._parse_int_literal(loop.lower.expr) if loop.lower else None
        upper = self._parse_int_literal(loop.upper.expr) if loop.upper else None
        if coeff is None or offset is None:
            symbolic_reverse = self._prove_symbolic_reverse_range(
                loop, affine, coeff
            )
            if symbolic_reverse is not None:
                info.offset_range = symbolic_reverse
                info.index_range_proven = True
                info.index_range_proof = "affine_reverse_exclusive_bound"
            return
        if lower is None or upper is None:
            upper_expr = loop.upper.expr if loop.upper else loop.induction_var
            upper_offset = offset
            if loop.upper and not loop.upper.is_inclusive:
                upper_offset = offset - coeff
            info.offset_range = (
                self._format_affine_bound(
                    coeff,
                    loop.lower.expr if loop.lower else loop.induction_var,
                    offset,
                ),
                self._format_affine_bound(
                    coeff,
                    upper_expr,
                    upper_offset,
                ),
            )
            info.index_range_proven = True
            info.index_range_proof = "affine_loop_bounds"
            return
        if loop.upper and not loop.upper.is_inclusive:
            upper -= 1
        candidates = [coeff * lower + offset, coeff * upper + offset]
        lo, hi = min(candidates), max(candidates)
        info.offset_range = (str(lo), str(hi))
        info.index_range_proven = True
        info.index_range_proof = "affine_constant_bounds"
        elem_size = self._element_size(info.dtype)
        info.byte_offset_range = (lo * elem_size, hi * elem_size)

    @classmethod
    def _prove_symbolic_reverse_range(
        cls,
        loop: LoopInfo,
        affine: AffineIndex,
        coefficient: int | None,
    ) -> tuple[str, str] | None:
        """Prove ``upper - iv - 1`` over ``0 <= iv < upper``.

        This bounded rule deliberately avoids a general symbolic solver.  It
        accepts only the canonical reverse traversal whose endpoints can be
        derived exactly from the loop header.
        """
        if coefficient != -1 or loop.lower is None or loop.upper is None:
            return None
        if loop.upper.is_inclusive:
            return None
        if cls._parse_int_literal(loop.lower.expr) != 0:
            return None
        compact_offset = cls._compact_expr(affine.offset)
        compact_upper = cls._compact_expr(loop.upper.expr)
        if compact_offset not in {f"{compact_upper}-1", f"-1+{compact_upper}"}:
            return None
        return "0", f"{loop.upper.expr.strip()} - 1"

    @classmethod
    def _format_affine_bound(cls, coeff: int, bound: str, offset: int) -> str:
        bound_int = cls._parse_int_literal(bound)
        if bound_int is not None:
            return str(coeff * bound_int + offset)
        base = cls._format_product(str(coeff), bound)
        if offset == 0:
            return base
        if offset < 0:
            return f"{base} - {abs(offset)}"
        return cls._format_sum([base, str(offset)])

    @staticmethod
    def _compact_expr(text: str) -> str:
        return "".join(ch for ch in text if not ch.isspace() and ch not in "()")

    def _classify_min_max_update(
        self,
        target: str,
        rhs: ExpressionSummary,
        condition: ExpressionSummary | None,
    ) -> str:
        calls = {c.split("::")[-1] for c in rhs.calls}
        if "max" in calls or "fmax" in calls:
            return "max"
        if "min" in calls or "fmin" in calls:
            return "min"

        conditional_op = self._classify_conditional_min_max(target, rhs.root)
        if conditional_op:
            return conditional_op

        probe = condition.text if condition else rhs.text
        if not target or not probe:
            return ""
        compact = self._compact_expr(probe)
        if f"{target}>" in compact or f"<{target}" in compact:
            return "min"
        if f"{target}<" in compact or f">{target}" in compact:
            return "max"
        return ""

    def _classify_conditional_min_max(
        self,
        target: str,
        node: ExpressionNode | None,
    ) -> str:
        if not target or node is None or node.kind != "conditional" or len(node.children) < 3:
            return ""
        condition, true_expr, false_expr = node.children[:3]
        true_has_target = self._expr_contains_identifier(true_expr, target)
        false_has_target = self._expr_contains_identifier(false_expr, target)
        if true_has_target == false_has_target:
            return ""

        compact = self._compact_expr(condition.text)
        target_is_less = f"{target}<" in compact or f">{target}" in compact
        target_is_greater = f"{target}>" in compact or f"<{target}" in compact
        if true_has_target:
            if target_is_less:
                return "min"
            if target_is_greater:
                return "max"
        if false_has_target:
            if target_is_less:
                return "max"
            if target_is_greater:
                return "min"
        return ""

    @classmethod
    def _expr_contains_identifier(
        cls, node: ExpressionNode | None, target: str
    ) -> bool:
        return any(
            item.kind == "identifier" and item.spelling == target
            for item in cls._walk_expression(node)
        )

    @classmethod
    def _expr_reduction_operator(
        cls, node: ExpressionNode | None, target: str
    ) -> str:
        """Detect assignment-style scalar reductions: s = s + x, s = x * s."""
        if node is None:
            return ""
        for item in cls._walk_expression(node):
            if item.kind != "binary" or item.operator not in {"+", "-", "*", "&", "|", "^"}:
                continue
            if len(item.children) < 2:
                continue
            left_has = cls._expr_contains_identifier(item.children[0], target)
            right_has = cls._expr_contains_identifier(item.children[1], target)
            if left_has == right_has:
                continue
            if item.operator == "-":
                return "+" if left_has else ""
            return item.operator
        return ""

    def _classify_scalar_reduction_op(
        self,
        target: str,
        operator: str,
        rhs: ExpressionSummary,
        min_max_op: str,
    ) -> str:
        if min_max_op:
            return min_max_op
        if operator in {"+=", "-="}:
            return "+"
        if operator in {"*=", "&=", "|=", "^="}:
            return operator[0]
        if operator == "=" and self._expr_contains_identifier(rhs.root, target):
            return self._expr_reduction_operator(rhs.root, target)
        return ""

    def _add_scalar_update(
        self,
        loop: LoopInfo,
        target: str,
        operator: str,
        rhs_node: clang.cindex.Cursor | None,
        condition: ExpressionSummary | None,
        line: int,
        induction_var: str,
        statement_idx: int | None = None,
    ) -> None:
        if not target or target == induction_var:
            return
        rhs = self._expression_summary(rhs_node, induction_var)
        min_max_op = self._classify_min_max_update(target, rhs, condition)
        idx = statement_idx if statement_idx is not None else self._next_statement_idx(loop)
        previous_version = loop.scalar_versions.get(target)
        version = (previous_version or 0) + 1
        rhs_uses = self._record_scalar_uses(loop, rhs, "rhs", idx, line)
        condition_uses: list[str] = []
        if condition:
            condition_uses = self._record_scalar_uses(
                loop, condition, "condition", idx, line
            )
        uses = list(dict.fromkeys(rhs_uses + condition_uses))
        reduction_op = self._classify_scalar_reduction_op(
            target, operator, rhs, min_max_op
        )
        reads_previous = (
            target in uses
            or operator in {"+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "++", "--"}
            or bool(min_max_op and condition and target in condition_uses)
        )
        loop.scalar_versions[target] = version
        loop.scalar_updates.append(
            ScalarUpdateInfo(
                target=target,
                operator=operator,
                rhs=rhs,
                condition=condition,
                min_max_op=min_max_op,
                reduction_op=reduction_op,
                uses=uses,
                statement_idx=idx,
                version=version,
                previous_version=previous_version,
                reads_previous_value=reads_previous,
                is_reduction_candidate=bool(reduction_op and reads_previous),
                line=line,
            )
        )

    # ----------------------------------------------------------------

    def _walk_for_accesses(
        self,
        node: clang.cindex.Cursor,
        loop: LoopInfo,
        induction_var: str,
        seen: set[tuple[str, str, bool]],
        condition: ExpressionSummary | None = None,
    ) -> None:
        """Рекурсивно обойти тело цикла и собрать обращения к памяти."""
        if node.kind == clang.cindex.CursorKind.FOR_STMT:
            children = list(node.get_children())
            body = children[-1] if children else None
            if body is not None:
                self._walk_for_accesses(body, loop, induction_var, seen, condition)
            return

        if node.kind == clang.cindex.CursorKind.IF_STMT:
            loop.has_branching = True
            children = list(node.get_children())
            guard = (
                self._expression_summary(children[0], induction_var)
                if children else condition
            )
            for child in children[1:]:
                self._walk_for_accesses(child, loop, induction_var, seen, guard)
            return

        if node.kind == clang.cindex.CursorKind.CONDITIONAL_OPERATOR:
            loop.has_branching = True
            loop.has_conditional_operator = True

        if node.kind in (
            clang.cindex.CursorKind.RETURN_STMT,
            clang.cindex.CursorKind.BREAK_STMT,
        ):
            loop.has_early_exit = True

        if node.kind == clang.cindex.CursorKind.CALL_EXPR:
            self._record_function_call(loop, node)

        if node.kind == clang.cindex.CursorKind.VAR_DECL:
            children = list(node.get_children())
            var_name = node.spelling or ""
            type_name = node.type.spelling or ""
            self._register_local_memory_region(node)
            is_scalar = var_name and "*" not in type_name and "[" not in type_name
            if is_scalar and var_name != induction_var and children:
                self._add_scalar_update(
                    loop,
                    var_name,
                    "=",
                    children[-1],
                    condition,
                    node.location.line,
                    induction_var,
                )
            for child in children:
                self._walk_for_accesses(child, loop, induction_var, seen, condition)
            return

        if node.kind == clang.cindex.CursorKind.UNARY_OPERATOR:
            c = list(node.get_children())
            op = self._operator_from_tokens(node)
            if op in ("++", "--") and c:
                target = self._unwrap_expr(c[0])
                if target.kind == clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
                    info = self._analyze_array_access(target, induction_var)
                    if info:
                        info.access_type = AccessType.READ_WRITE
                        if info.pattern == AccessPatternKind.GATHER:
                            info.pattern = AccessPatternKind.SCATTER
                        self._assign_statement_idx(loop, info)
                        key = (info.variable, info.index_expr, True)
                        if key not in seen:
                            seen.add(key)
                            loop.memory_accesses.append(info)
                    target_children = list(target.get_children())
                    if len(target_children) >= 2:
                        self._walk_for_accesses(
                            target_children[1], loop, induction_var, seen, condition
                        )
                    return
                scalar = self._scalar_name(target)
                self._add_scalar_update(
                    loop, scalar, op, None, condition, node.location.line, induction_var
                )
            for child in c:
                self._walk_for_accesses(child, loop, induction_var, seen, condition)
            return

        # Если сам узел — обращение к массиву, обрабатываем сразу
        if node.kind == clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
            info = self._analyze_array_access(node, induction_var)
            if info:
                self._assign_statement_idx(loop, info)
                key = (info.variable, info.index_expr, info.access_type == AccessType.WRITE)
                if key not in seen:
                    seen.add(key)
                    loop.memory_accesses.append(info)
            return

        # AoS: arr[i].field — MEMBER_REF_EXPR с ARRAY_SUBSCRIPT_EXPR как base
        if node.kind == clang.cindex.CursorKind.MEMBER_REF_EXPR:
            children = list(node.get_children())
            if children and children[0].kind == clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
                # arr[i].field — детектируем AoS
                self._detect_aos_access(node, loop, induction_var)
            # Всё равно рекурсивно обходим для вложенных доступов
            for child in children:
                self._walk_for_accesses(child, loop, induction_var, seen, condition)
            return

        # Brace-less for body: node сам является COMPOUND_ASSIGNMENT (a[i] += expr)
        if node.kind == clang.cindex.CursorKind.COMPOUND_ASSIGNMENT_OPERATOR:
            c = list(node.get_children())
            if len(c) >= 1 and c[0].kind == clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
                info = self._analyze_array_access(c[0], induction_var)
                if info:
                    stmt_idx = self._assign_statement_idx(loop, info)
                    info.access_type = AccessType.READ_WRITE
                    info.pattern = (
                        AccessPatternKind.SCATTER
                        if info.pattern == AccessPatternKind.GATHER
                        else info.pattern
                    )
                    self._record_memory_rhs_scalar_uses(
                        loop,
                        c[1] if len(c) > 1 else None,
                        stmt_idx,
                        node.location.line,
                        induction_var,
                    )
                    key = (info.variable, info.index_expr, True)
                    if key not in seen:
                        seen.add(key)
                        loop.memory_accesses.append(info)
            elif len(c) >= 2 and c[0].kind not in (
                clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR,
                clang.cindex.CursorKind.MEMBER_REF_EXPR,
            ):
                var_name = c[0].spelling or ""
                if var_name and var_name != induction_var:
                    self._add_scalar_update(
                        loop,
                        var_name,
                        self._operator_from_tokens(node),
                        c[1],
                        condition,
                        node.location.line,
                        induction_var,
                    )
                    rhs_text = self.context.code(c[1]).strip() if c[1] else ""
                    if rhs_text:
                        # Skip zero/negative numeric strides; accept symbolic
                        try:
                            k = int(rhs_text)
                            if k <= 0:
                                raise ValueError
                        except ValueError:
                            pass
                        loop.stride_accesses[var_name] = rhs_text
            for c_child in c:
                self._walk_for_accesses(c_child, loop, induction_var, seen, condition)
            return

        # Brace-less for body: node сам является BINARY_OPERATOR (a[i] = expr)
        if node.kind == clang.cindex.CursorKind.BINARY_OPERATOR:
            c = list(node.get_children())
            text = self.context.code(node).strip()
            if self._op_is_assignment(text):
                if len(c) >= 1 and c[0].kind == clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
                    info = self._analyze_array_access(c[0], induction_var)
                    if info:
                        stmt_idx = self._assign_statement_idx(loop, info)
                        info.access_type = AccessType.WRITE
                        self._record_memory_rhs_scalar_uses(
                            loop,
                            c[1] if len(c) > 1 else None,
                            stmt_idx,
                            node.location.line,
                            induction_var,
                        )
                        key = (info.variable, info.index_expr, True)
                        if key not in seen:
                            seen.add(key)
                            loop.memory_accesses.append(info)
                for cc in c[1:]:
                    self._walk_for_accesses(cc, loop, induction_var, seen, condition)
                if len(c) >= 1 and c[0].kind != clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
                    self._add_scalar_update(
                        loop,
                        self._scalar_name(c[0]),
                        self._operator_from_tokens(node),
                        c[1] if len(c) > 1 else None,
                        condition,
                        node.location.line,
                        induction_var,
                    )
                    self._walk_for_accesses(c[0], loop, induction_var, seen, condition)
            else:
                for cc in c:
                    self._walk_for_accesses(cc, loop, induction_var, seen, condition)
            return

        for child in node.get_children():
            if child.kind == clang.cindex.CursorKind.COMPOUND_ASSIGNMENT_OPERATOR:
                # a[i] += expr → LHS = READ_WRITE; ptr += K → stride
                c = list(child.get_children())
                if len(c) >= 1 and c[0].kind == clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
                    info = self._analyze_array_access(c[0], induction_var)
                    if info:
                        stmt_idx = self._assign_statement_idx(loop, info)
                        info.access_type = AccessType.READ_WRITE
                        info.pattern = (
                            AccessPatternKind.SCATTER
                            if info.pattern == AccessPatternKind.GATHER
                            else info.pattern
                        )
                        self._record_memory_rhs_scalar_uses(
                            loop,
                            c[1] if len(c) > 1 else None,
                            stmt_idx,
                            child.location.line,
                            induction_var,
                        )
                        key = (info.variable, info.index_expr, True)
                        if key not in seen:
                            seen.add(key)
                            loop.memory_accesses.append(info)
                elif len(c) >= 2 and c[0].kind not in (
                    clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR,
                    clang.cindex.CursorKind.MEMBER_REF_EXPR,
                ):
                    # ptr += K — детектируем stride pointer-chasing
                    var_name = c[0].spelling or ""
                    if var_name and var_name != induction_var:
                        self._add_scalar_update(
                            loop,
                            var_name,
                            self._operator_from_tokens(child),
                            c[1],
                            condition,
                            child.location.line,
                            induction_var,
                        )
                        rhs_text = self.context.code(c[1]).strip() if c[1] else ""
                        if rhs_text:
                            try:
                                k = int(rhs_text)
                                if k <= 0:
                                    raise ValueError
                            except ValueError:
                                pass
                            loop.stride_accesses[var_name] = rhs_text
                for c_child in c:
                    self._walk_for_accesses(c_child, loop, induction_var, seen, condition)
            elif child.kind == clang.cindex.CursorKind.BINARY_OPERATOR:
                # Бинарный оператор: = vs + - * /
                c = list(child.get_children())
                text = self.context.code(child).strip()
                if self._op_is_assignment(text):
                    # Присваивание = : LHS — write, RHS — read
                    if len(c) >= 1 and c[0].kind == clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
                        info = self._analyze_array_access(c[0], induction_var)
                        if info:
                            stmt_idx = self._assign_statement_idx(loop, info)
                            info.access_type = AccessType.WRITE
                            self._record_memory_rhs_scalar_uses(
                                loop,
                                c[1] if len(c) > 1 else None,
                                stmt_idx,
                                child.location.line,
                                induction_var,
                            )
                            key = (info.variable, info.index_expr, True)
                            if key not in seen:
                                seen.add(key)
                                loop.memory_accesses.append(info)
                    for cc in c[1:]:
                        self._walk_for_accesses(cc, loop, induction_var, seen, condition)
                    if len(c) >= 1 and c[0].kind != clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
                        # LHS не массив, но может содержать вложенные обращения
                        self._add_scalar_update(
                            loop,
                            self._scalar_name(c[0]),
                            self._operator_from_tokens(child),
                            c[1] if len(c) > 1 else None,
                            condition,
                            child.location.line,
                            induction_var,
                        )
                        self._walk_for_accesses(c[0], loop, induction_var, seen, condition)
                else:
                    # Арифметический оператор — обходим все потомки
                    for cc in c:
                        self._walk_for_accesses(cc, loop, induction_var, seen, condition)
            elif child.kind == clang.cindex.CursorKind.CALL_EXPR:
                self._record_function_call(loop, child)
                for cc in child.get_children():
                    self._walk_for_accesses(cc, loop, induction_var, seen, condition)
            else:
                # Все остальные узлы — рекурсивно ищем вложения
                self._walk_for_accesses(child, loop, induction_var, seen, condition)

    @staticmethod
    def _unwrap_expr(node: clang.cindex.Cursor) -> clang.cindex.Cursor:
        """Снять UNEXPOSED_EXPR обёртки, которые libclang добавляет из-за макросов."""
        while node.kind == clang.cindex.CursorKind.UNEXPOSED_EXPR:
            children = list(node.get_children())
            node = children[0] if children else node
        return node

    def _analyze_array_access(
        self,
        node: clang.cindex.Cursor,
        induction_var: str,
    ) -> MemoryAccessInfo | None:
        """Анализ одного подвыражения вида arr[index] или arr[idx1][idx2]."""
        # Flatten a[i][j][k] into base=a, indices=[i,j,k].  The previous
        # two-level special case lost the base name and first dimension for 3D.
        idx_nodes: list[clang.cindex.Cursor] = []
        current = node
        while current.kind == clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
            current_children = list(current.get_children())
            if len(current_children) < 2:
                return None
            idx_nodes.append(current_children[1])
            current = self._unwrap_expr(current_children[0])
        idx_nodes.reverse()
        var_name = current.spelling or "unknown"
        idx_text = ", ".join(
            self.context.code(item).strip() for item in idx_nodes
        )
        if var_name.startswith("_"):
            return None

        # Определяем тип доступа (read/write)
        # WRITE определяется на уровне _walk_for_accesses (parent-based)
        access_type = AccessType.READ
        parent = node.semantic_parent
        if parent is not None:
            # fallback — если semantic_parent доступен
            parent_children = list(parent.get_children())
            is_first_child = bool(parent_children and parent_children[0] == node)
            parent_text = self.context.code(parent).strip()
            if parent.kind == clang.cindex.CursorKind.COMPOUND_ASSIGNMENT_OPERATOR:
                if is_first_child:
                    access_type = AccessType.WRITE
            elif parent.kind == clang.cindex.CursorKind.BINARY_OPERATOR:
                if is_first_child and self._op_is_assignment(parent_text):
                    access_type = AccessType.WRITE

        # Определяем тип данных
        dtype = "double"
        is_volatile = False
        try:
            dtype = node.type.spelling or "double"
            dtype = re.sub(r'\s*\*+$', '', dtype).strip()
            if 'volatile' in dtype:
                is_volatile = True
                dtype = re.sub(r'\bvolatile\s*', '', dtype).strip()
            dtype = re.sub(r'^const\s+', '', dtype).strip()
        except Exception:
            pass

        # Определяем паттерн доступа
        pattern, stride, leading_dim = self._classify_access(
            idx_text, induction_var
        )
        index_operators: list[str] = []
        index_affines: list[AffineIndex] = []
        for idx_cursor in idx_nodes:
            summary = self._expression_summary(idx_cursor, induction_var)
            if summary.affine:
                index_affines.append(summary.affine)
            for op in summary.operators:
                self._append_unique(index_operators, op)
        normalized_index = ", ".join(
            affine.normalized for affine in index_affines
        )
        affine = next(
            (item for item in index_affines if item.depends_on_loop),
            index_affines[0] if len(index_affines) == 1 else None,
        )
        is_affine_index = bool(index_affines) and all(
            item.is_affine for item in index_affines
        )
        has_indirect_index = any(item.has_indirect for item in index_affines)
        has_non_affine_index = any(item.has_non_affine for item in index_affines)

        if len(index_affines) > 1:
            region = self._current_memory_regions.get(var_name)
            pattern, stride, leading_dim = self._classify_multidimensional_access(
                index_affines,
                induction_var,
                tuple(getattr(region, "dimensions", ())),
            )
        elif len(index_affines) == 1 and index_affines[0].is_affine:
            index_affine = index_affines[0]
            if not index_affine.depends_on_loop:
                pattern, stride, leading_dim = AccessPatternKind.INVARIANT, None, None
            else:
                coefficient = self._parse_int_literal(index_affine.coefficient)
                if coefficient is not None and abs(coefficient) == 1:
                    pattern, stride, leading_dim = (
                        AccessPatternKind.SEQUENTIAL, coefficient, leading_dim
                    )
                elif coefficient is not None:
                    pattern, stride, leading_dim = (
                        AccessPatternKind.CONSTANT_STRIDE, coefficient, None
                    )

        if has_indirect_index and pattern not in (
            AccessPatternKind.GATHER,
            AccessPatternKind.SCATTER,
        ):
            pattern = AccessPatternKind.GATHER

        if leading_dim is None:
            for item in index_affines:
                coeff = item.coefficient.strip()
                if (
                    item.depends_on_loop
                    and coeff
                    and coeff not in {"0", "1", "+1", "-1"}
                    and self._parse_int_literal(coeff) is None
                ):
                    leading_dim = coeff.strip("()")
                    break

        # Alignment по умолчанию: по типу данных
        default_alignment = {"double": 8, "float": 4, "int": 4,
                             "long": 8, "short": 2, "char": 1}
        alignment = default_alignment.get(dtype, 0)

        # Выравнивание первого элемента
        # Вычисляем offset из индексного выражения: константа N → N * sizeof(dtype),
        # iv ± N → ±N * sizeof(dtype), iv или "0" → 0, иначе неизвестно (None)
        first_element_offset: int | None = None
        if idx_text.strip() == "0":
            first_element_offset = 0
        else:
            const_offset = None
            if affine and affine.is_affine:
                const_offset = self._parse_int_literal(affine.offset)
            if const_offset is None:
                const_offset = self._extract_const_index_offset(idx_text, induction_var)
            if const_offset is not None:
                elem_size = {"double": 8, "float": 4, "int": 4,
                             "long": 8, "short": 2, "char": 1}.get(dtype, 8)
                first_element_offset = const_offset * elem_size

        info = MemoryAccessInfo(
            variable=var_name,
            index_expr=idx_text,
            access_type=access_type,
            pattern=pattern,
            stride=stride,
            leading_dim=leading_dim,
            index_operators=index_operators,
            normalized_index=normalized_index,
            affine=affine,
            index_affines=index_affines,
            is_affine_index=is_affine_index,
            has_indirect_index=has_indirect_index,
            has_non_affine_index=has_non_affine_index,
            alignment=alignment or None,
            first_element_offset=first_element_offset,
            dtype=dtype,
            is_volatile=is_volatile,
            line=node.location.line,
        )
        self._annotate_memory_region(info)
        return info

    def _detect_aos_access(
        self,
        node: clang.cindex.Cursor,
        loop: LoopInfo,
        induction_var: str,
    ) -> None:
        """Детектировать AoS-доступ: arr[index].field.
        В libclang MEMBER_REF_EXPR имеет:
          .spelling = имя поля (x)
          .children[0] = ARRAY_SUBSCRIPT_EXPR (particles[i])
          .referenced = FIELD_DECL (содержит тип struct)
        """
        children = list(node.get_children())
        if not children:
            return
        arr_node = children[0]  # ARRAY_SUBSCRIPT_EXPR

        arr_children = list(arr_node.get_children())
        if not arr_children:
            return
        array_name = arr_children[0].spelling or "unknown"
        field_name = node.spelling or ""

        struct_name = ""
        struct_size: int | None = None
        try:
            # Получаем struct type через referenced field declaration
            refd = node.referenced
            if refd and refd.kind == clang.cindex.CursorKind.FIELD_DECL:
                parent_type = refd.semantic_parent.type
                if parent_type:
                    struct_name = parent_type.spelling or ""
                    try:
                        struct_size = parent_type.get_size()
                    except Exception:
                        pass
        except Exception:
            pass

        if not field_name or not struct_name:
            return

        # Добавляем как обращение к памяти (для совместимости с DFG/pattern matcher)
        info = self._analyze_array_access(arr_node, induction_var)
        if info:
            info.variable = f"{array_name}.{field_name}"
            info.leading_dim = struct_name
            if struct_size and struct_size > 0:
                info.stride = struct_size
                info.pattern = AccessPatternKind.CONSTANT_STRIDE if struct_size > 1 else AccessPatternKind.SEQUENTIAL
            key = (info.variable, info.index_expr, info.access_type == AccessType.WRITE)
            if key not in self._aos_seen:
                self._aos_seen.add(key)
                loop.memory_accesses.append(info)

        aos = AoSInfo(
            array_name=array_name,
            field_name=field_name,
            struct_name=struct_name,
            struct_size=struct_size,
            line=node.location.line,
        )
        self._aos_collected.append(aos)

    def _update_first_element_offsets(self, func_ir: FunctionIR) -> None:
        """Обновить first_element_offset после body-level детекции выравнивания.
        Вызывается после парсинга __builtin_assume_aligned / aligned_alloc,
        когда func_ir.aligned_pointers уже содержит все известные выравнивания."""
        aligned = func_ir.aligned_pointers
        for loop in func_ir.loops:
            self._update_access_offsets(loop, aligned)
            # Пересчитываем first_block_offset для tiled-циклов, т.к.
            # он мог быть вычислен в _detect_tiling до body-level парсинга
            self._update_block_offsets(loop)

    def _update_access_offsets(
        self, loop: LoopInfo, aligned: dict[str, int]
    ) -> None:
        """Рекурсивно обновить first_element_offset в цикле и его вложенных циклах.
        Если переменная есть в aligned, вычисляем offset из индексного выражения
        (не затираем ненулевой offset, если индекс содержит смещение от iv)."""
        for acc in loop.memory_accesses:
            if acc.variable in aligned:
                const_off = None
                if acc.affine and acc.affine.is_affine:
                    const_off = self._parse_int_literal(acc.affine.offset)
                if const_off is None:
                    const_off = self._extract_const_index_offset(
                        acc.index_expr, loop.induction_var
                    )
                if const_off is not None and const_off != 0:
                    elem_size = {"double": 8, "float": 4, "int": 4,
                                 "long": 8, "short": 2, "char": 1}.get(acc.dtype, 8)
                    acc.first_element_offset = const_off * elem_size
                elif acc.first_element_offset is None:
                    acc.first_element_offset = 0
        for child in loop.nested:
            self._update_access_offsets(child, aligned)

    def _update_block_offsets(self, loop: LoopInfo) -> None:
        """Рекурсивно пересчитать first_block_offset для tiled-циклов
        после body-level детекции выравнивания."""
        for child in loop.nested:
            if child.is_tiled:
                offsets = [
                    acc.first_element_offset
                    for acc in child.memory_accesses
                    if acc.first_element_offset is not None
                ]
                child.first_block_offset = min(offsets) if offsets else None
            self._update_block_offsets(child)

    _LEADING_DIM_NAMES = {"lda", "ldb", "ldc", "ld", "ld1", "ld2",
                          "pitch", "width", "height", "rows", "cols",
                          "stride", "N", "M", "K", "L", "nx", "ny", "nz"}

    def _find_leading_dim(self, idx: str, induction_var: str = "") -> str | None:
        """Найти имя ведущей размерности в индексном выражении.
        Сначала точное совпадение регистра (приоритет заглавных),
        затем регистронезависимый поиск для lowercase имён.
        Исключаем переменную цикла — она может совпадать по букве."""
        skip = induction_var.lower()
        # Сортируем: сначала длинные имена (чтобы не было lda→ld), затем по алфавиту
        sorted_names = sorted(self._LEADING_DIM_NAMES,
                              key=lambda n: (-len(n), n))
        for name in sorted_names:
            if name.lower() == skip:
                continue
            pattern = rf'\b{re.escape(name)}\b'
            # 1-й проход: точное совпадение регистра (заглавные)
            if re.search(pattern, idx):
                return name
        for name in sorted_names:
            if name.lower() == skip:
                continue
            pattern = rf'\b{re.escape(name)}\b'
            # 2-й проход: регистронезависимо (для lowercase имён в коде)
            if re.search(pattern, idx, re.IGNORECASE):
                return name
        return None

    @staticmethod
    def _extract_const_index_offset(idx: str, induction_var: str = "") -> int | None:
        """Извлечь константное смещение индекса относительно переменной цикла.
        Примеры:
          '5'       → 5     (литерал)
          'i + 3'   → 3     (iv + K)
          '3 + i'   → 3     (K + iv)
          'i - 2'   → -2    (iv - K)
          'i'       → 0     (просто iv)
          'i * M + j' → None  (сложное выражение)
        """
        s = idx.strip()
        # Чистый литерал
        if re.fullmatch(r'\d+', s):
            return int(s)
        # iv ± K
        iv = re.escape(induction_var)
        m = re.fullmatch(rf'{iv}\s*\+\s*(\d+)', s)
        if m:
            return int(m.group(1))
        m = re.fullmatch(rf'(\d+)\s*\+\s*{iv}', s)
        if m:
            return int(m.group(1))
        m = re.fullmatch(rf'{iv}\s*\-\s*(\d+)', s)
        if m:
            return -int(m.group(1))
        # Только iv (без смещения)
        if re.fullmatch(rf'{iv}', s):
            return 0
        return None

    def _classify_access(
        self, index_expr: str, induction_var: str
    ) -> tuple[AccessPatternKind, int | None, str | None]:
        """Классифицировать паттерн доступа по индексному выражению.

        Returns:
            (pattern, stride, leading_dim)
        """
        idx = index_expr

        # Инвариант: не содержит переменную цикла
        if induction_var not in idx:
            return AccessPatternKind.INVARIANT, None, None

        # Последовательный: a[i]
        if idx.strip() == induction_var:
            return AccessPatternKind.SEQUENTIAL, 1, None

        # Фиксированный stride: a[i+1], a[i-1], a[4*i]
        m = re.match(
            rf'^{re.escape(induction_var)}\s*([+-])\s*(\d+)\s*$', idx
        )
        if m:
            sign = 1 if m.group(1) == "+" else -1
            return AccessPatternKind.SEQUENTIAL, sign * int(m.group(2)), None

        # Константный страйд: a[i*N]
        m = re.match(
            rf'^(\d+)\s*\*\s*{re.escape(induction_var)}\s*$', idx
        )
        if m:
            return AccessPatternKind.CONSTANT_STRIDE, int(m.group(1)), None

        m = re.match(
            rf'{re.escape(induction_var)}\s*\*\s*(\d+)\s*$', idx
        )
        if m:
            return AccessPatternKind.CONSTANT_STRIDE, int(m.group(1)), None

        # 2D-доступ с ведущей размерностью: a[i*lda + j], a[j + i*width]
        leading_dim = self._find_leading_dim(idx, induction_var)
        if induction_var in idx:
            # Пытаемся извлечь страйд (множитель перед induction_var)
            stride_match = re.search(
                rf'{re.escape(induction_var)}\s*\*\s*(\d+)', idx
            )
            if stride_match:
                ld_val = stride_match.group(1)
                if not leading_dim:
                    leading_dim = ld_val  # литерал как ведущая размерность
                return AccessPatternKind.CONSTANT_STRIDE, int(ld_val), leading_dim
            # Если страйд — переменная (i*lda), stride остаётся неизвестным
            if leading_dim:
                return AccessPatternKind.VARIABLE_STRIDE, None, leading_dim

        # Gather/Scatter: a[b[i]]
        if re.search(r'\w+\s*\[', idx):
            return AccessPatternKind.GATHER, None, None

        # Переменный stride: a[width*i]
        if "*" in idx and induction_var in idx:
            return AccessPatternKind.VARIABLE_STRIDE, None, None

        # Сложное выражение (2D индекс: y*width+x)
        if induction_var in idx:
            return AccessPatternKind.VARIABLE_STRIDE, None, None

        return AccessPatternKind.UNKNOWN, None, None

    def _classify_multidimensional_access(
        self,
        indices: list[AffineIndex],
        induction_var: str,
        dimensions: tuple[str, ...],
    ) -> tuple[AccessPatternKind, int | None, str | None]:
        """Classify a row-major multidimensional access for one loop level.

        For ``A[i][k]`` in the ``k`` loop the last index gives stride 1.  For
        ``B[k][j]`` the varying row index gives a stride equal to the trailing
        extent.  Symbolic extents remain variable until a later proof resolves
        them; numeric PolyBench dimensions become constant strides.
        """
        dependent = [
            (position, item)
            for position, item in enumerate(indices)
            if item.depends_on_loop
        ]
        if not dependent:
            return AccessPatternKind.INVARIANT, None, None
        if any(not item.is_affine or item.has_indirect for _, item in dependent):
            return AccessPatternKind.GATHER, None, None

        terms: list[str] = []
        numeric_stride = 0
        fully_numeric = True
        rank = len(indices)
        # A pointer-to-array type can omit the first extent.  Align known
        # extents to the trailing dimensions because those determine strides.
        padded_dimensions = ("",) * max(0, rank - len(dimensions)) + dimensions
        for position, item in dependent:
            coefficient_text = item.coefficient.strip() or "1"
            coefficient = self._parse_int_literal(coefficient_text)
            trailing = tuple(dim for dim in padded_dimensions[position + 1:] if dim)
            factor_text = " * ".join(trailing) if trailing else "1"
            factors = [self._parse_int_literal(dim) for dim in trailing]
            if coefficient is not None and all(value is not None for value in factors):
                factor = 1
                for value in factors:
                    factor *= int(value)
                numeric_stride += coefficient * factor
            else:
                fully_numeric = False
            term = factor_text
            if coefficient_text not in {"1", "+1"}:
                term = f"({coefficient_text}) * ({factor_text})"
            terms.append(term)

        leading_dimension = " + ".join(terms) if terms else None
        if fully_numeric:
            if abs(numeric_stride) == 1:
                block_stride = padded_dimensions[-1] if padded_dimensions else None
                return AccessPatternKind.SEQUENTIAL, numeric_stride, block_stride or None
            return AccessPatternKind.CONSTANT_STRIDE, numeric_stride, leading_dimension
        return AccessPatternKind.VARIABLE_STRIDE, None, leading_dimension

    def _is_perfect_nest(self, loop: LoopInfo) -> bool:
        """Проверить, что тело цикла состоит ТОЛЬКО из вложенных циклов
        (нет операторов между заголовками)."""
        text = loop.source_text

        # Находим конец заголовка for (...)
        header_end = text.find(')')
        if header_end < 0:
            return False

        after_header = text[header_end + 1:].lstrip()
        if not after_header:
            return False

        if after_header[0] == '{':
            # Есть скобки — проверяем, что между { и } только вложенные циклы
            close = text.rfind('}')
            if close < 0 or close <= header_end:
                return False

            body = after_header[1:]  # после '{'
            body_close = body.rfind('}')
            if body_close < 0:
                return False
            body = body[:body_close]

            # Ищем первое for в теле
            for_start = body.find('for')
            if for_start < 0:
                return False

            # Между { и первым for не должно быть операторов
            if body[:for_start].strip():
                return False

            # После последнего вложенного цикла до } не должно быть операторов
            last_close = body.rfind('}')
            if last_close < 0:
                return False

            return not body[last_close + 1:].strip()
        else:
            # Без скобок: тело — один оператор, должен быть for
            return after_header.startswith('for')

        # Есть скобки — проверяем, что между { и } только вложенные циклы
        close = text.rfind('}')
        if close < 0 or close <= brace:
            return False

        body = text[brace + 1:close]

        # Ищем первое for в теле
        for_start = body.find('for')
        if for_start < 0:
            return False

        # Между { и первым for не должно быть операторов
        if body[:for_start].strip():
            return False

        # После последнего вложенного цикла до } не должно быть операторов
        # Идём с конца: последняя } в теле — это закрывающая скобка последнего цикла
        last_close = body.rfind('}')
        if last_close < 0:
            return False

        return not body[last_close + 1:].strip()

    def _detect_tiling(self, loop: LoopInfo) -> None:
        """Определить tiling-паттерны: внешний цикл с шагом > 1
        или цикл с верхней границей вида N/TS.
        Ищет tile-bound циклы во всей вложенности, не только в nested[0]."""
        if not loop.nested:
            return

        tile_size: int | None = None

        # Вариант 1: явный шаг (step > 1)
        if loop.step > 1:
            tile_size = loop.step

        # Вариант 2: деление в верхней границе: j < bn/4 (step=1, tile=4)
        if tile_size is None and loop.upper:
            div_m = re.search(r'/\s*(\d+)', loop.upper.expr)
            if div_m:
                ts = int(div_m.group(1))
                if ts > 1:
                    tile_size = ts

        if tile_size is None:
            return

        loop.is_tiled = True
        loop.tile_size = tile_size

        # Ищем все вложенные циклы (поиск в глубину), bound-зависимые от внешнего
        def _find_tiled_inners(cur: LoopInfo) -> list[LoopInfo]:
            result = []
            for inner in cur.nested:
                iv = loop.induction_var
                uses_outer_iv = False
                if inner.lower and iv in inner.lower.expr:
                    uses_outer_iv = True
                if inner.upper and iv in inner.upper.expr:
                    uses_outer_iv = True
                if inner.upper and re.search(
                    rf'\bmin\s*\(\s*{re.escape(iv)}\s*\+\s*\d+', inner.upper.expr
                ):
                    uses_outer_iv = True
                    tile_m = re.search(rf'{re.escape(iv)}\s*\+\s*(\d+)', inner.upper.expr)
                    if tile_m:
                        loop.tile_size = int(tile_m.group(1))
                if uses_outer_iv:
                    result.append(inner)
                else:
                    result.extend(_find_tiled_inners(inner))
            return result

        for inner in _find_tiled_inners(loop):
                inner.is_tiled = True
                inner.tile_size = loop.tile_size
                # Шаг итерации внутри блока = шаг внутреннего цикла
                inner.inner_step = inner.step

                # Смещение первого блока: минимальное first_element_offset
                # среди всех обращений внутреннего цикла
                offsets = [
                    acc.first_element_offset
                    for acc in inner.memory_accesses
                    if acc.first_element_offset is not None
                ]
                if offsets:
                    inner.first_block_offset = min(offsets)

        # Если не нашли bound-зависимых внутренних, помечаем nested[0] как тайловый
        if not _find_tiled_inners(loop) and loop.nested:
            for inner in loop.nested:
                inner.is_tiled = True
                inner.tile_size = tile_size
                inner.inner_step = inner.step

        # Сохраняем шаг вложенного как inner_step внешнего цикла
        if loop.nested:
            loop.inner_step = loop.nested[0].inner_step or loop.nested[0].step

    def _compute_tile_dims(self, func_ir: FunctionIR) -> None:
        """Для всех помеченных is_tiled циклов подсчитать tile_dims
        (число тайловых размерностей) путём обхода parent chain."""
        for loop in func_ir.loops:
            self._assign_tile_dims(loop, func_ir.loop_map)

    def _assign_tile_dims(self, loop: LoopInfo, loop_map: dict[str, LoopInfo]) -> None:
        """Рекурсивно: tile_dims = число tile-outer размерностей (step>1 + is_tiled)
        среди предков + self если сам tile-outer."""
        for child in loop.nested:
            self._assign_tile_dims(child, loop_map)
        if not loop.is_tiled:
            return
        # Считаем только tile-outer циклы (step > 1), а не внутренние tiled-циклы
        depth = 1 if loop.step > 1 else 0
        pid = loop.parent_id
        while pid:
            parent = loop_map.get(pid)
            if parent and parent.is_tiled and parent.step > 1:
                depth += 1
            pid = parent.parent_id if parent else None
        loop.tile_dims = max(depth, 1)

    def _resolve_const_int(self, var_name: str, node: clang.cindex.Cursor) -> int | None:
        """Попытаться разрешить константное значение переменной (const int / #define).
        Ищет в исходном файле."""
        try:
            # Читаем исходный файл напрямую
            if node and hasattr(node, 'location') and node.location and node.location.file:
                src_path = Path(str(node.location.file.name))
                if src_path.exists():
                    file_text = src_path.read_text(encoding='utf-8', errors='replace')
                else:
                    return None
            else:
                return None

            # const int TS = 512;  (или constexpr, или static const)
            m = re.search(
                rf'(?:const|constexpr|static\s+const)\s+int\s+{re.escape(var_name)}\s*=\s*(\d+)',
                file_text,
            )
            if m:
                return int(m.group(1))

            # #define TS 512
            m = re.search(
                rf'#define\s+{re.escape(var_name)}\s+(\d+)',
                file_text,
            )
            if m:
                return int(m.group(1))

            # enum { TS = 512 }; или TS=512 в любом контексте
            m = re.search(
                rf'{re.escape(var_name)}\s*=\s*(\d+)',
                file_text,
            )
            if m:
                return int(m.group(1))
        except Exception:
            pass
        return None

    def _classify_shape(self, loop: LoopInfo) -> None:
        """Определить форму цикла (1D/2D/3D/triangular) по вложенности.
        Циклы с шагом > 1 считаются tiling-циклами и не классифицируются
        как perfect nest (collapse неприменим)."""
        nested = loop.nested
        if not nested:
            loop.shape = LoopShape.ONE_D
            return

        if len(nested) == 1:
            inner = nested[0]

            # Tiling-циклы не могут быть collapsed
            if loop.step > 1:
                loop.shape = LoopShape.ONE_D
                return

            if inner.upper and loop.upper:
                # Проверка на треугольный цикл
                if inner.induction_var in (loop.upper.expr if loop.upper else ""):
                    loop.shape = LoopShape.TRIANGULAR
                elif self._is_perfect_nest(loop):
                    loop.shape = LoopShape.TWO_D_PERFECT
                else:
                    loop.shape = LoopShape.TWO_D_IMPERFECT
            else:
                loop.shape = LoopShape.TWO_D_IMPERFECT

            # Проверка на вложенный 3D
            if inner.nested:
                if loop.step > 1:
                    loop.shape = LoopShape.ONE_D  # tiling-цикл, не collapse
                elif self._is_perfect_nest(loop):
                    loop.shape = LoopShape.THREE_D_PERFECT
                else:
                    loop.shape = LoopShape.THREE_D_IMPERFECT
        elif len(nested) >= 2:
            loop.shape = LoopShape.THREE_D_IMPERFECT
