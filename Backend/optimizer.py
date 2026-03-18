import re
from typing import List
from models import AnalysisIssue


class OptimizationRule:
    def __init__(self, fix_type: str, description: str = ""):
        self.fix_type = fix_type
        self.description = description

    def applies_to(self, issues: List[AnalysisIssue]) -> bool:
        return any(i.fix_type == self.fix_type for i in issues)

    def apply(self, code: str, issues: List[AnalysisIssue]) -> str:
        return code


class SimdHintRule(OptimizationRule):
    def __init__(self):
        super().__init__(fix_type="simd_hint", description="Добавление SIMD-прагмы")

    def apply(self, code: str, issues: List[AnalysisIssue]) -> str:
        if not self.applies_to(issues): return code
        lines = code.splitlines(keepends=True)
        new_lines = []
        for i, line in enumerate(lines):
            if re.match(r'\s*for\s*\(', line):
                if i == 0 or '#pragma' not in lines[i - 1]:
                    new_lines.append('    #pragma omp simd\n')
            new_lines.append(line)
        return ''.join(new_lines)


class RestrictPointerRule(OptimizationRule):
    def __init__(self):
        super().__init__(fix_type="restrict", description="Добавление __restrict")

    def apply(self, code: str, issues: List[AnalysisIssue]) -> str:
        if not self.applies_to(issues): return code
        pattern = r'(double\s*\*\s*)(?!__restrict\b)(\w+)'
        return re.sub(pattern, r'\1__restrict \2', code)


class AlignedAllocRule(OptimizationRule):
    def __init__(self):
        super().__init__(fix_type="alignment", description="Выравнивание памяти")

    def apply(self, code: str, issues: List[AnalysisIssue]) -> str:
        if not self.applies_to(issues): return code
        pattern = r'new\s+double\[(.*?)\]'
        replacement = r'(double*)std::aligned_alloc(64, sizeof(double)*(\1))'
        if '#include <cstdlib>' not in code: code = '#include <cstdlib>\n' + code
        return re.sub(pattern, replacement, code)


class RowPointerOptRule(OptimizationRule):
    def __init__(self):
        super().__init__(fix_type="row_pointer_opt", description="Оптимизация строк")

    def apply(self, code: str, issues: List[AnalysisIssue]) -> str:
        if not self.applies_to(issues): return code
        y_loop_pattern = r'(for\s*\([^;]*y[^;]*;[^;]*;[^\)]*\)\s*\{)'
        if not re.search(y_loop_pattern, code): return code

        declarations = r'\1\n        const double* __restrict src_row = &source[y * width];\n        double* __restrict dst_row = &dest[y * width];'
        new_code = re.sub(y_loop_pattern, declarations, code)
        if "src_row =" in new_code:
            new_code = new_code.replace("source[y * width + x]", "src_row[x]")
            new_code = new_code.replace("dest[y * width + x]", "dst_row[x]")
        return new_code


class OptimizerEngine:
    def __init__(self):
        self.rules = [RowPointerOptRule(), RestrictPointerRule(), AlignedAllocRule(), SimdHintRule()]

    def optimize(self, code: str, issues: List[AnalysisIssue]) -> str:
        fixed = code
        for rule in self.rules:
            fixed = rule.apply(fixed, issues)
        return fixed