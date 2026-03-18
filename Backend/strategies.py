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


class DataDependencyStrategy(BaseStrategy):
    """
    Анализирует зависимости по данным внутри цикла (RAW, WAR, WAW).
    """

    def __init__(self):
        self.accesses = {}

    def _get_info(self, node):
        try:
            children = list(node.get_children())
            array_name = children[0].spelling
            index_code = self.get_node_code(children[1])
            return array_name, index_code
        except:
            return None, None

    def check(self, node):
        if node.kind != clang.cindex.CursorKind.FOR_STMT:
            return []

        self.accesses = {}
        issues = []

        def find_accesses(curr, mode="R"):
            if curr.kind == clang.cindex.CursorKind.BINARY_OPERATOR:
                tokens = list(curr.get_tokens())
                op = tokens[0].spelling if tokens else ""
                if op == "=":
                    children = list(curr.get_children())
                    find_accesses(children[0], mode="W")
                    find_accesses(children[1], mode="R")
                    return

            if curr.kind == clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
                arr, idx = self._get_info(curr)
                if arr:
                    if arr not in self.accesses: self.accesses[arr] = []
                    self.accesses[arr].append({'idx': idx, 'mode': mode, 'line': curr.location.line})

            for child in curr.get_children():
                find_accesses(child, mode)

        body_list = list(node.get_children())
        if not body_list: return []
        body = body_list[-1]
        find_accesses(body)

        for arr, info in self.accesses.items():
            writes = [i for i in info if i['mode'] == "W"]
            reads = [i for i in info if i['mode'] == "R"]
            for w in writes:
                for r in reads:
                    if w['idx'] != r['idx']:
                        issues.append(AnalysisIssue(
                            node.location.line, "DEP01", f"Риск циклической зависимости (RAW) [{arr}]",
                            f"Запись в {arr}[{w['idx']}] и чтение из {arr}[{r['idx']}] могут препятствовать векторизации.",
                            "HIGH",
                            recommendation="Проверьте безопасность Loop-carried dependency."
                        ))
        return issues


class HPCMetricStrategy(BaseStrategy):
    """Сбор HPC метрик: паттерны доступа, шаг, LDA, смещение."""

    def _get_array_name(self, subscript_node):
        try:
            base = list(subscript_node.get_children())[0]
            if base.kind == clang.cindex.CursorKind.DECL_REF_EXPR:
                return base.spelling
        except:
            pass
        return "array"

    def _analyze_index_expression(self, expr_node, loop_var):
        if expr_node.kind == clang.cindex.CursorKind.BINARY_OPERATOR:
            tokens = list(expr_node.get_tokens())
            op_spelling = tokens[0].spelling if tokens else ''
            children = list(expr_node.get_children())
            if len(children) != 2: return None, '0', 'random'
            left, right = children

            if op_spelling == '+':
                l_res = self._analyze_index_expression(left, loop_var)
                r_res = self._analyze_index_expression(right, loop_var)
                if l_res[2] == 'random' or r_res[2] == 'random': return None, '0', 'random'

                coeff = l_res[0] or r_res[0]
                off = str(int(l_res[1]) + int(r_res[1]))
                return coeff, off, 'ok'
            elif op_spelling == '*':
                l_res = self._analyze_index_expression(left, loop_var)
                r_res = self._analyze_index_expression(right, loop_var)
                if l_res[0] and not r_res[0]: return r_res[1], '0', 'ok'
                if r_res[0] and not l_res[0]: return l_res[1], '0', 'ok'
                return None, '0', 'random'

        elif expr_node.kind == clang.cindex.CursorKind.DECL_REF_EXPR:
            return ('1', '0', 'ok') if expr_node.spelling == loop_var else (None, '0', 'ok')
        elif expr_node.kind == clang.cindex.CursorKind.INTEGER_LITERAL:
            val = list(expr_node.get_tokens())[0].spelling
            return None, val, 'ok'

        return None, '0', 'random'

    def _process_subscript(self, node, loop_var, line, is_inner, metrics_dict):
        array_name = self._get_array_name(node)
        children = list(node.get_children())
        if len(children) < 2: return
        index_node = children[1]
        coeff, offset, ptype = self._analyze_index_expression(index_node, loop_var)

        if ptype == 'random' or coeff is None:
            pattern = 'random'
        elif coeff == '1':
            pattern = 'sequential'
        else:
            pattern = 'strided'

        metrics_dict[f"acc_{line}_{array_name}"] = HPCMetric(
            f"Паттерн доступа ({array_name})", pattern, f"stride={coeff}", line, f"Цикл {loop_var}"
        )

    def check(self, node):
        metrics_dict = {}
        if node.kind == clang.cindex.CursorKind.FOR_STMT:
            line = node.location.line
            iterator_name = ""
            try:
                init_child = list(node.get_children())[0]
                tokens = list(init_child.get_tokens())
                if len(tokens) > 1: iterator_name = tokens[1].spelling
            except:
                pass

            def traverse_children(parent):
                for child in parent.get_children():
                    if child.kind == clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
                        self._process_subscript(child, iterator_name, line, True, metrics_dict)
                    traverse_children(child)

            traverse_children(node)

        return list(metrics_dict.values())


class MemoryAlignmentStrategy(BaseStrategy):
    def check(self, node):
        if node.kind == clang.cindex.CursorKind.CXX_NEW_EXPR:
            return [AnalysisIssue(node.location.line, "MEM01", "Выравнивание: DEFAULT", "new не гарантирует 64-байта.",
                                  "MEDIUM", fix_type="alignment")]
        return []


class PointerAliasingStrategy(BaseStrategy):
    def check(self, node):
        if node.kind == clang.cindex.CursorKind.FUNCTION_DECL:
            params = [n for n in node.get_children() if n.kind == clang.cindex.CursorKind.PARM_DECL]
            ptrs = [p for p in params if p.type.kind == clang.cindex.TypeKind.POINTER]
            if len(ptrs) > 1:
                return [AnalysisIssue(node.location.line, "PERF01", "Риск Aliasing", "Добавьте __restrict.", "HIGH",
                                      fix_type="restrict")]
        return []


class LoopStrideStrategy(BaseStrategy):
    def check(self, node):
        if node.kind == clang.cindex.CursorKind.FOR_STMT:
            if "pragma" not in self.get_node_code(node):
                return [AnalysisIssue(node.location.line, "SIMD01", "Цикл без SIMD", "Нет #pragma omp simd.", "MEDIUM",
                                      fix_type="simd_hint")]
        return []


class RowAccessStrategy(BaseStrategy):
    def check(self, node):
        if node.kind == clang.cindex.CursorKind.FOR_STMT:
            if any(c.kind == clang.cindex.CursorKind.FOR_STMT for c in node.walk_preorder() if c != node):
                return [AnalysisIssue(node.location.line, "OPT01", "Оптимизация строк", "Доступ через указатели строк.",
                                      "HIGH", fix_type="row_pointer_opt")]
        return []


class MatrixAccessStrategy(BaseStrategy):
    def check(self, node):
        if node.kind == clang.cindex.CursorKind.ARRAY_SUBSCRIPT_EXPR:
            code = self.get_node_code(node)
            if "*" in code and "+" in code:
                return [AnalysisIssue(node.location.line, "MEM02", "Сложный индекс", "Вынесите расчет y*W.", "LOW")]
        return []