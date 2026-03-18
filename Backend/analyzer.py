import clang.cindex
import platform
import os
from models import HPCMetric, AnalysisIssue
from optimizer import OptimizerEngine
# Импортируем все стратегии
from strategies import (
    MemoryAlignmentStrategy, LoopStrideStrategy,
    MatrixAccessStrategy, PointerAliasingStrategy,
    RowAccessStrategy, HPCMetricStrategy, DataDependencyStrategy
)


def setup_clang():
    if platform.system() == "Windows":
        path = r'C:\Program Files\LLVM\bin'
        if os.path.exists(path): clang.cindex.Config.set_library_path(path)
    else:
        # Для Docker (Debian/Ubuntu)
        lib = '/usr/lib/llvm-14/lib/libclang.so'
        if os.path.exists(lib): clang.cindex.Config.set_library_file(lib)


setup_clang()


class AnalyzerEngine:
    def __init__(self, repo):
        self.repo = repo
        self.strategies = [
            HPCMetricStrategy(),
            MemoryAlignmentStrategy(),
            LoopStrideStrategy(),
            MatrixAccessStrategy(),
            PointerAliasingStrategy(),
            RowAccessStrategy(),
            DataDependencyStrategy()
        ]
        self.optimizer = OptimizerEngine()

    def analyze(self, filename):
        target_file = os.path.abspath(filename)
        index = clang.cindex.Index.create()
        tu = index.parse(filename, args=['-std=c++17'])

        issues = []
        hpc_metrics = []

        def traverse(node):
            if node.location.file and os.path.abspath(node.location.file.name) == target_file:
                for strategy in self.strategies:
                    found = strategy.check(node)  # Вот тут вызывается метод check
                    if found:
                        if isinstance(found[0], HPCMetric):
                            hpc_metrics.extend(found)
                        else:
                            issues.extend(found)
            for child in node.get_children():
                traverse(child)

        traverse(tu.cursor)

        with open(filename, 'r', encoding='utf-8-sig') as f:
            original_code = f.read()

        fixed_code = self.optimizer.optimize(original_code, issues)
        self.repo.save_session(issues, hpc_metrics, fixed_code)

        return issues, hpc_metrics, fixed_code, "Оптимизация завершена"