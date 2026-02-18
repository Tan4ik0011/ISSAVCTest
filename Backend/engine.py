import clang.cindex
import platform
import os
import re
import subprocess
import tempfile
import time
from typing import List, Optional, Tuple
from models import HPCMetric, AnalysisIssue
from strategies import (MemoryAlignmentStrategy, LoopStrideStrategy,
                        MatrixAccessStrategy, PointerAliasingStrategy,
                        RowAccessStrategy, HPCMetricStrategy)


def setup_clang():
    """Настройка путей к библиотеке libclang в зависимости от ОС"""
    if platform.system() == "Windows":
        path = r'C:\Program Files\LLVM\bin'
        if os.path.exists(path):
            clang.cindex.Config.set_library_path(path)
    else:
        lib_file = '/usr/lib/llvm-14/lib/libclang.so'
        if os.path.exists(lib_file):
            clang.cindex.Config.set_library_file(lib_file)


setup_clang()


# ----------------------------------------------------------------------
# Базовый класс для правил оптимизации
# ----------------------------------------------------------------------
class OptimizationRule:
    """Базовое правило оптимизации. Каждое правило отвечает за один тип исправления."""

    def __init__(self, fix_type: str, description: str = ""):
        self.fix_type = fix_type
        self.description = description

    def applies_to(self, issues: List[AnalysisIssue]) -> bool:
        """Проверяет, есть ли среди issues хотя бы одно с нужным fix_type."""
        return any(i.fix_type == self.fix_type for i in issues)

    def apply(self, code: str, issues: List[AnalysisIssue]) -> str:
        """Применяет оптимизацию к коду. Должен быть переопределён в наследниках."""
        return code


# ----------------------------------------------------------------------
# Конкретные правила уровня GREEN
# ----------------------------------------------------------------------
class SimdHintRule(OptimizationRule):
    """Вставляет #pragma omp simd перед циклами без pragma."""

    def __init__(self):
        super().__init__(fix_type="simd_hint", description="Добавление SIMD-прагмы")

    def apply(self, code: str, issues: List[AnalysisIssue]) -> str:
        if not self.applies_to(issues):
            return code

        lines = code.splitlines(keepends=True)
        new_lines = []
        i = 0
        while i < len(lines):
            line = lines[i]
            if '#pragma' in line:
                new_lines.append(line)
                i += 1
                continue

            if re.match(r'\s*for\s*\(', line):
                if i > 0 and '#pragma' in lines[i-1]:
                    new_lines.append(line)
                else:
                    new_lines.append('#pragma omp simd\n')
                    new_lines.append(line)
            else:
                new_lines.append(line)
            i += 1
        return ''.join(new_lines)


class RestrictPointerRule(OptimizationRule):
    """Добавляет __restrict к параметрам-указателям в объявлениях функций."""

    def __init__(self):
        super().__init__(fix_type="restrict", description="Добавление __restrict к указателям")

    def apply(self, code: str, issues: List[AnalysisIssue]) -> str:
        if not self.applies_to(issues):
            return code

        pattern = r'(double\s*\*\s*)(?!__restrict\b)(\w+)'
        replacement = r'\1__restrict \2'
        return re.sub(pattern, replacement, code)


class AlignedAllocRule(OptimizationRule):
    """Заменяет new double[N] на выровненное выделение через aligned_alloc."""

    def __init__(self):
        super().__init__(fix_type="alignment", description="Замена new на aligned_alloc")

    def apply(self, code: str, issues: List[AnalysisIssue]) -> str:
        if not self.applies_to(issues):
            return code

        pattern = r'new\s+double\[(.*?)\]'
        replacement = r'(double*)std::aligned_alloc(64, sizeof(double)*(\1))'
        if '#include <cstdlib>' not in code and '#include <stdlib.h>' not in code:
            code = '#include <cstdlib>\n' + code
        return re.sub(pattern, replacement, code)


class RowPointerOptRule(OptimizationRule):
    """Оптимизация доступа к строкам матрицы через локальные указатели."""

    def __init__(self):
        super().__init__(fix_type="row_pointer_opt", description="Оптимизация указателей строк")

    def apply(self, code: str, issues: List[AnalysisIssue]) -> str:
        if not self.applies_to(issues):
            return code

        pattern = r'(for\s*\(\s*int\s+y\s*=\s*\w+;\s*y\s*<\s*[^;]+;\s*y\+\+\s*\)\s*\{)\s*(for\s*\(\s*int\s+x\s*=\s*\w+;\s*x\s*<\s*[^;]+;\s*x\+\+\s*\)\s*\{)'
        replacement = (
            r'\1\n'
            r'    const double* __restrict src_row = &source[y * width];\n'
            r'    double* __restrict dst_row = &dest[y * width];\n'
            r'    \2'
        )
        code = re.sub(pattern, replacement, code)
        code = code.replace("source[y * width + x]", "src_row[x]")
        code = code.replace("dest[y * width + x]", "dst_row[x]")
        return code


# ----------------------------------------------------------------------
# Движок оптимизации, управляющий правилами
# ----------------------------------------------------------------------
class OptimizerEngine:
    """Применяет набор правил оптимизации к исходному коду."""

    def __init__(self, rules: Optional[List[OptimizationRule]] = None):
        if rules is None:
            self.rules = [
                SimdHintRule(),
                RestrictPointerRule(),
                AlignedAllocRule(),
                RowPointerOptRule(),
            ]
        else:
            self.rules = rules

    def optimize(self, code: str, issues: List[AnalysisIssue]) -> str:
        """Последовательно применяет все правила к коду."""
        fixed = code
        for rule in self.rules:
            if rule.applies_to(issues):
                fixed = rule.apply(fixed, issues)
        return fixed


# ----------------------------------------------------------------------
# Основной анализатор (с использованием OptimizerEngine)
# ----------------------------------------------------------------------
class AnalyzerEngine:
    """Основной класс анализатора."""

    def __init__(self, repo):
        self.repo = repo
        self.strategies = [
            HPCMetricStrategy(),
            MemoryAlignmentStrategy(),
            LoopStrideStrategy(),
            MatrixAccessStrategy(),
            PointerAliasingStrategy(),
            RowAccessStrategy()
        ]
        self.optimizer = OptimizerEngine()

    def analyze(self, filename):
        target_file = os.path.abspath(filename)
        index = clang.cindex.Index.create()

        # Парсим файл с поддержкой C++17
        tu = index.parse(filename, args=['-std=c++17'])

        issues = []      # список AnalysisIssue
        hpc_metrics = [] # список HPCMetric

        def traverse(node):
            if node.location.file and os.path.abspath(node.location.file.name) == target_file:
                for strategy in self.strategies:
                    found = strategy.check(node)
                    if found:
                        if isinstance(found[0], HPCMetric):
                            hpc_metrics.extend(found)
                        else:
                            issues.extend(found)
            for child in node.get_children():
                traverse(child)

        traverse(tu.cursor)

        # Читаем исходный код для последующей оптимизации
        with open(filename, 'r', encoding='utf-8-sig') as f:
            original_code = f.read()

        # Применяем оптимизации (GREEN правила)
        fixed_code = self.optimizer.optimize(original_code, issues)

        # Простейшая генерация diff (для отчёта)
        diff = f"Применены оптимизации: {', '.join(set(i.fix_type for i in issues if i.fix_type))}" if issues else "Нет изменений"

        # Сохраняем результаты
        self.repo.save_session(issues, hpc_metrics, fixed_code)

        return issues, hpc_metrics, fixed_code, diff


# ----------------------------------------------------------------------
# Бенчмарк-движок: компилирует и запускает код, измеряет время выполнения
# ----------------------------------------------------------------------
class BenchmarkEngine:
    """Запускает бенчмарк для двух версий кода (исходной и оптимизированной)."""

    def __init__(self, compiler="g++", cflags=None):
        self.compiler = compiler
        self.cflags = cflags or ["-O2", "-march=native", "-std=c++17"]

    def _generate_wrapper(self, user_code: str) -> str:
        """
        Оборачивает пользовательский код в main с замером времени.
        Ожидается, что пользовательский код содержит функцию:
            void process(double* source, double* dest, int width, int height);
        """
        wrapper = f"""
#include <chrono>
#include <iostream>
#include <cstdlib>
#include <cstring>

// --- Пользовательский код ---
{user_code}
// --- Конец пользовательского кода ---

int main() {{
    const int width = 1024;
    const int height = 1024;
    const int size = width * height;

    // Выровненное выделение памяти
    double* source = (double*)aligned_alloc(64, size * sizeof(double));
    double* dest = (double*)aligned_alloc(64, size * sizeof(double));
    if (!source || !dest) {{
        std::cerr << "Ошибка выделения памяти" << std::endl;
        return 1;
    }}

    // Инициализация случайными числами
    for (int i = 0; i < size; i++) {{
        source[i] = rand() / (double)RAND_MAX;
        dest[i] = 0.0;
    }}

    // Прогрев
    process(source, dest, width, height);

    // Замер времени (100 итераций)
    const int iterations = 100;
    auto start = std::chrono::high_resolution_clock::now();
    for (int i = 0; i < iterations; i++) {{
        process(source, dest, width, height);
    }}
    auto end = std::chrono::high_resolution_clock::now();
    auto duration = std::chrono::duration_cast<std::chrono::microseconds>(end - start).count();
    double avg_time = static_cast<double>(duration) / iterations;

    std::cout << avg_time << std::endl;

    free(source);
    free(dest);
    return 0;
}}
"""
        return wrapper

    def _compile_and_run(self, code: str) -> Tuple[bool, float]:
        """
        Компилирует и запускает код, возвращает (успех, среднее время в микросекундах).
        """
        with tempfile.NamedTemporaryFile(mode='w', suffix='.cpp', delete=False, encoding='utf-8') as f:
            f.write(code)
            src_path = f.name

        exe_path = src_path + '.exe' if platform.system() == "Windows" else src_path + '.out'

        try:
            # Компиляция
            cmd = [self.compiler] + self.cflags + [src_path, '-o', exe_path]
            compile_result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if compile_result.returncode != 0:
                print(f"Ошибка компиляции: {compile_result.stderr}")
                return False, 0.0

            # Запуск
            run_result = subprocess.run([exe_path], capture_output=True, text=True, timeout=30)
            if run_result.returncode != 0:
                print(f"Ошибка выполнения: {run_result.stderr}")
                return False, 0.0

            # Парсим вывод (ожидаем одно число)
            try:
                avg_time = float(run_result.stdout.strip())
                return True, avg_time
            except ValueError:
                print(f"Не удалось распарсить время: {run_result.stdout}")
                return False, 0.0

        except subprocess.TimeoutExpired:
            print("Таймаут при компиляции/запуске")
            return False, 0.0
        finally:
            # Удаляем временные файлы
            try:
                os.unlink(src_path)
                if os.path.exists(exe_path):
                    os.unlink(exe_path)
            except:
                pass

    def run(self, original_code: str, optimized_code: str) -> dict:
        """
        Запускает бенчмарк для двух версий кода.
        Возвращает словарь с полями:
            success: bool,
            original_time: float (мкс),
            optimized_time: float (мкс),
            speedup: float,
            error: str (если есть)
        """
        # Оборачиваем код
        original_wrapped = self._generate_wrapper(original_code)
        optimized_wrapped = self._generate_wrapper(optimized_code)

        # Компилируем и запускаем оригинал
        ok_orig, time_orig = self._compile_and_run(original_wrapped)
        if not ok_orig:
            return {"success": False, "error": "Ошибка при бенчмарке исходного кода"}

        # Компилируем и запускаем оптимизированный
        ok_opt, time_opt = self._compile_and_run(optimized_wrapped)
        if not ok_opt:
            return {"success": False, "error": "Ошибка при бенчмарке оптимизированного кода"}

        speedup = time_orig / time_opt if time_opt > 0 else 0.0

        return {
            "success": True,
            "original_time": time_orig,
            "optimized_time": time_opt,
            "speedup": speedup
        }