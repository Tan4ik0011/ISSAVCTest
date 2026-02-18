import clang.cindex
from models import AnalysisIssue, HPCMetric


class BaseStrategy:
    def get_node_code(self, node):
        try:
            extent = node.extent
            with open(extent.start.file.name, 'rb') as f:
                f.seek(extent.start.offset)
                return f.read(extent.end.offset - extent.start.offset).decode('utf-8', errors='ignore')
        except:
            return ""


class HPCMetricStrategy(BaseStrategy):
    """Сбор HPC метрик: паттерны доступа, шаг, LDA, смещение."""

    def _get_array_name(self, subscript_node):
        """Извлекает имя массива из узла индексации."""
        try:
            base = list(subscript_node.get_children())[0]
            if base.kind == clang.cindex.CursorKind.DECL_REF_EXPR:
                return base.spelling
        except:
            pass
        return "array"

    def _analyze_index_expression(self, expr_node, loop_var):
        """
        Анализирует выражение индекса, рекурсивно обходя бинарные операторы.
        Возвращает (coeff, offset, type):
            coeff: коэффициент при loop_var (строка) или None,
            offset: константная часть (строка),
            type: 'ok' (линейное выражение), 'random' (нелинейное), 'offset' (нет loop_var).
        """
        if expr_node.kind == clang.cindex.CursorKind.BINARY_OPERATOR:
            # Получаем токены оператора, чтобы понять операцию
            tokens = list(expr_node.get_tokens())
            op_spelling = tokens[0].spelling if tokens else ''
            children = list(expr_node.get_children())
            if len(children) != 2:
                return None, '0', 'random'
            left, right = children

            if op_spelling == '+':
                left_res = self._analyze_index_expression(left, loop_var)
                right_res = self._analyze_index_expression(right, loop_var)
                # Суммируем коэффициенты и оффсеты
                coeff = None
                offset = '0'
                ltype = 'random'
                rtype = 'random'
                if left_res:
                    coeff_l, offset_l, ltype = left_res
                if right_res:
                    coeff_r, offset_r, rtype = right_res

                if ltype == 'random' or rtype == 'random':
                    return None, '0', 'random'

                # Собираем коэффициенты (должен быть только один ненулевой)
                coeff_parts = []
                if coeff_l and coeff_l != '0':
                    coeff_parts.append(coeff_l)
                if coeff_r and coeff_r != '0':
                    coeff_parts.append(coeff_r)
                if len(coeff_parts) == 1:
                    coeff = coeff_parts[0]
                elif len(coeff_parts) > 1:
                    # Случай a*var + b*var - не обрабатываем пока как случайный
                    return None, '0', 'random'

                # Собираем оффсеты
                off_l = int(offset_l) if offset_l and offset_l != '0' else 0
                off_r = int(offset_r) if offset_r and offset_r != '0' else 0
                offset = str(off_l + off_r)

                return coeff, offset, 'ok'

            elif op_spelling == '*':
                left_res = self._analyze_index_expression(left, loop_var)
                right_res = self._analyze_index_expression(right, loop_var)
                # Ожидаем, что одна часть - переменная цикла, другая - константа или идентификатор
                if left_res and right_res:
                    coeff_l, offset_l, ltype = left_res
                    coeff_r, offset_r, rtype = right_res

                    # Проверяем, что offset'ы нулевые (иначе не линейно)
                    if offset_l != '0' or offset_r != '0':
                        return None, '0', 'random'

                    # Определяем, какая часть содержит переменную цикла
                    if ltype == 'ok' and coeff_l is not None and coeff_l != '0':
                        # left содержит переменную, right - множитель
                        if rtype == 'ok' and coeff_r is None:  # константа
                            return coeff_r, '0', 'ok'
                        elif rtype == 'ok' and coeff_r is not None:
                            # умножение двух не-констант - нелинейно
                            return None, '0', 'random'
                    elif rtype == 'ok' and coeff_r is not None and coeff_r != '0':
                        if ltype == 'ok' and coeff_l is None:
                            return coeff_l, '0', 'ok'
                        else:
                            return None, '0', 'random'
                return None, '0', 'random'

            else:
                # Другие операторы пока игнорируем
                return None, '0', 'random'

        elif expr_node.kind == clang.cindex.CursorKind.DECL_REF_EXPR:
            name = expr_node.spelling
            if name == loop_var:
                return '1', '0', 'ok'
            else:
                # Другая переменная - считаем константой (на самом деле может быть не константой, но для упрощения)
                return None, '0', 'ok'  # coeff=None означает, что это не переменная цикла

        elif expr_node.kind == clang.cindex.CursorKind.INTEGER_LITERAL:
            value = list(expr_node.get_tokens())[0].spelling
            return None, value, 'ok'

        elif expr_node.kind == clang.cindex.CursorKind.UNEXPOSED_EXPR:
            # Может быть оберткой, пробуем зайти в детей
            children = list(expr_node.get_children())
            if children:
                return self._analyze_index_expression(children[0], loop_var)
            return None, '0', 'random'

        # В остальных случаях считаем случайным доступом
        return None, '0', 'random'

    def _process_subscript(self, node, loop_var, line, is_inner, metrics_dict):
        """Обрабатывает одно обращение к массиву, добавляет метрики в словарь."""
        array_name = self._get_array_name(node)
        index_node = list(node.get_children())[1]
        coeff, offset, ptype = self._analyze_index_expression(index_node, loop_var)

        if ptype == 'random':
            pattern = 'random'
        elif ptype == 'ok':
            # Определяем, есть ли переменная цикла
            if coeff is None:
                # Доступ с константным индексом (вне цикла) - пропускаем?
                return
            if coeff == '1':
                pattern = 'sequential'
            else:
                pattern = 'strided'
        else:  # 'offset' — нет переменной цикла, пропускаем для этого цикла
            return

        # Основная метрика паттерна доступа
        desc = f"stride={coeff}" + (f", offset={offset}" if offset != '0' else "")
        key = f"access_{line}_{array_name}_{pattern}"
        if key not in metrics_dict:
            metrics_dict[key] = HPCMetric(
                f"Паттерн доступа ({array_name})",
                pattern,
                desc,
                line,
                f"Цикл по {loop_var}"
            )

        # Метрика шага (stride)
        if coeff and coeff != '1':
            stride_name = "Шаг внутри блока" if is_inner else "Шаг между блоками"
            key_stride = f"{stride_name}_{line}_{array_name}"
            if key_stride not in metrics_dict:
                metrics_dict[key_stride] = HPCMetric(
                    stride_name, coeff, desc, line, f"Цикл по {loop_var}"
                )

        # Метрика ведущей размерности (LDA) — если coeff - идентификатор (не число)
        if coeff and not coeff.isdigit():
            key_lda = f"LDA_{line}_{array_name}"
            if key_lda not in metrics_dict:
                metrics_dict[key_lda] = HPCMetric(
                    "Ведущая размерность", coeff, "LDA", line, f"Массив {array_name}"
                )

        # Метрика смещения (offset)
        if offset and offset != '0':
            key_offset = f"offset_{line}_{array_name}"
            if key_offset not in metrics_dict:
                metrics_dict[key_offset] = HPCMetric(
                    "Смещение блока", offset, "Offset", line, f"Цикл по {loop_var}"
                )

    def check(self, node):
        metrics_dict = {}

        if node.kind == clang.cindex.CursorKind.FOR_STMT:
            line = node.location.line

            # 1. Извлекаем имя итератора и шаг итерации (инкремент)
            iterator_name = ""
            step_val = "1"
            try:
                init_child = list(node.get_children())[0]
                tokens = list(init_child.get_tokens())
                if len(tokens) > 1:
                    iterator_name = tokens[1].spelling
            except:
                pass

            # Анализ шага из токенов цикла (для метрики "Шаг итерации")
            node_tokens = [t.spelling for t in node.get_tokens()]
            if "+=" in node_tokens:
                idx = node_tokens.index("+=")
                if idx + 1 < len(node_tokens):
                    step_val = node_tokens[idx + 1]
            elif "++" in node_tokens:
                step_val = "1"

            # Добавляем метрику шага итерации
            ctx = f"Цикл по {iterator_name}" if iterator_name else "Цикл"
            metrics_dict["Шаг итерации"] = HPCMetric(
                "Шаг итерации", step_val, "Инкремент цикла", line, ctx
            )

            # Определяем вложенность: является ли данный цикл самым внутренним
            def has_inner_loops(n):
                for child in n.get_children():
                    if child.kind == clang.cindex.CursorKind.FOR_STMT:
                        return True
                    if has_inner_loops(child):
                        return True
                return False

            is_inner = not has_inner_loops(node)

            # Рекурсивный обход потомков для поиска обращений к массивам
            def traverse_children(parent):
                for child in parent.get_children():
                    if child.kind == clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
                        self._process_subscript(
                            child,
                            loop_var=iterator_name,
                            line=line,
                            is_inner=is_inner,
                            metrics_dict=metrics_dict
                        )
                    traverse_children(child)

            traverse_children(node)

        # Проверка выравнивания (только если это вызов функции)
        if node.kind == clang.cindex.CursorKind.CALL_EXPR:
            name = node.spelling
            if name in ["aligned_alloc", "posix_memalign", "_mm_malloc"]:
                metrics_dict["Выравнивание"] = HPCMetric(
                    "Выравнивание", "64-byte", "aligned_alloc",
                    node.location.line, "Память"
                )

        return list(metrics_dict.values())



class MemoryAlignmentStrategy(BaseStrategy):
    def check(self, node):
        if node.kind == clang.cindex.CursorKind.CXX_NEW_EXPR:
            return [AnalysisIssue(
                node.location.line, "MEM01", "Выравнивание: DEFAULT",
                "Оператор 'new' не гарантирует выравнивание 64-байта для AVX-512.",
                "MEDIUM",
                recommendation="Использовать std::aligned_alloc.",
                fix_type="alignment"       # <--- важно
            )]
        return []


class PointerAliasingStrategy(BaseStrategy):
    def check(self, node):
        if node.kind == clang.cindex.CursorKind.FUNCTION_DECL:
            params = [n for n in node.get_children() if n.kind == clang.cindex.CursorKind.PARM_DECL]
            pointers = [p for p in params if p.type.kind == clang.cindex.TypeKind.POINTER]
            if len(pointers) > 1:
                return [AnalysisIssue(
                    node.location.line, "PERF01", "Риск Pointer Aliasing",
                    f"Функция имеет {len(pointers)} указателя. Компилятор может запретить векторизацию.",
                    "HIGH",
                    recommendation="Добавьте ключевое слово __restrict к параметрам.",
                    fix_type="restrict"    # <--- важно
                )]
        return []


class LoopStrideStrategy(BaseStrategy):
    def check(self, node):
        if node.kind == clang.cindex.CursorKind.FOR_STMT:
            code_before = self.get_node_code(node)
            if "pragma" not in code_before:
                return [AnalysisIssue(
                    node.location.line, "SIMD01", "Цикл без SIMD подсказки",
                    "Компилятор может не векторизовать этот цикл автоматически.",
                    "MEDIUM",
                    recommendation="Добавьте #pragma omp simd.",
                    fix_type="simd_hint"   # <--- важно
                )]
        return []


class RowAccessStrategy(BaseStrategy):
    def check(self, node):
        if node.kind == clang.cindex.CursorKind.FOR_STMT:
            has_inner = False
            for child in node.walk_preorder():
                if child != node and child.kind == clang.cindex.CursorKind.FOR_STMT:
                    has_inner = True
                    break
            if has_inner:
                return [AnalysisIssue(
                    node.location.line, "OPT01", "Возможна оптимизация строк",
                    "Обнаружен вложенный цикл. Доступ к матрице можно ускорить через локальные указатели строк.",
                    "HIGH",
                    fix_type="row_pointer_opt"  # <--- важно
                )]
        return []


class MatrixAccessStrategy(BaseStrategy):
    """Анализ сложности расчета индекса массива"""

    def check(self, node):
        if node.kind == clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
            code = self.get_node_code(node)
            if "*" in code and ("+" in code or "-" in code):
                return [AnalysisIssue(
                    node.location.line, "MEM02", "Сложный расчет индекса",
                    "Вычисление адреса (y*W + x) внутри цикла создает лишнюю нагрузку на ALU.",
                    "LOW",
                    recommendation="Вынесите расчет адреса строки за внутренний цикл."
                )]
        return []