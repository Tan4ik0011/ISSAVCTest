import subprocess
import tempfile
import os
import platform


class BenchmarkEngine:
    def __init__(self):
        self.configs = [
            {"name": "GCC -O3", "compiler": "g++", "flags": ["-O3", "-march=native", "-std=c++17"]},
            {"name": "Clang -Ofast", "compiler": "clang++", "flags": ["-Ofast", "-march=native", "-std=c++17"]}
        ]

    def _generate_wrapper(self, user_code: str) -> str:
        """
        Генерирует C++ обертку, которая считает время и прецизионную контрольную сумму.
        """
        return f"""
#include <chrono>
#include <iostream>
#include <cstdlib>
#include <vector>
#include <cmath>
#include <iomanip>

#ifndef __restrict
  #define __restrict __restrict__
#endif

{user_code}

int main() {{
    const int w = 2048, h = 2048;
    const size_t size = (size_t)w * h;

    // Выделение памяти с выравниванием
    double* s = (double*)std::aligned_alloc(64, size * sizeof(double));
    double* d = (double*)std::aligned_alloc(64, size * sizeof(double));

    if(!s || !d) return 1;

    // Инициализация фиксированными данными для повторяемости
    for(size_t i=0; i<size; i++) {{
        s[i] = (double)(i % 100) * 0.1;
        d[i] = 0.0;
    }}

    // 1. Верификационный проход (один раз)
    process(s, d, w, h);

    double checksum = 0.0;
    for(size_t i=0; i<size; i++) {{
        checksum += d[i]; 
    }}

    // 2. Замер производительности (20 итераций)
    auto t1 = std::chrono::high_resolution_clock::now();
    for(int i=0; i<20; i++) {{
        process(s, d, w, h);
    }}
    auto t2 = std::chrono::high_resolution_clock::now();

    double avg_time = std::chrono::duration_cast<std::chrono::microseconds>(t2-t1).count() / 20.0;

    // Вывод: [Время] [Контрольная сумма с высокой точностью]
    std::cout << std::fixed << std::setprecision(10) << avg_time << " " << checksum << std::endl;

    free(s); free(d);
    return 0;
}}
"""

    def run(self, original_code, optimized_code):
        results = []
        validation_failed = False
        epsilon = 1e-7  # Допустимая погрешность для double

        for cfg in self.configs:
            # Проверка наличия компилятора
            check = subprocess.run(["which", cfg["compiler"]], capture_output=True)
            if check.returncode != 0: continue

            # Запуск оригинала и оптимизированной версии
            success_orig, time_orig, check_orig = self._compile_run(self._generate_wrapper(original_code), cfg)
            success_opt, time_opt, check_opt = self._compile_run(self._generate_wrapper(optimized_code), cfg)

            if success_orig and success_opt:
                # ВЕРИФИКАЦИЯ: Сравнение контрольных сумм
                diff = abs(check_orig - check_opt)
                is_valid = diff < epsilon

                if not is_valid:
                    validation_failed = True

                safe_t_opt = max(time_opt, 0.001)
                speedup = time_orig / safe_t_opt

                results.append({
                    "config": cfg["name"],
                    "original": time_orig,
                    "optimized": time_opt,
                    "speedup": round(speedup, 2),
                    "valid": is_valid,
                    "diff": diff
                })

        if not results:
            return {"success": False, "error": "Ошибка компиляции или выполнения."}

        return {
            "success": True,
            "results": results,
            "validation_passed": not validation_failed
        }

    def _compile_run(self, code, cfg):
        with tempfile.NamedTemporaryFile(mode='w', suffix='.cpp', delete=False) as f:
            f.write(code)
            src = f.name
        exe = src + ".out"
        try:
            cp = subprocess.run([cfg["compiler"]] + cfg["flags"] + [src, "-o", exe],
                                capture_output=True, text=True)
            if cp.returncode != 0: return False, 0, 0

            rp = subprocess.run([exe], capture_output=True, text=True, timeout=20)
            if rp.returncode != 0: return False, 0, 0

            # Парсим вывод (время и чексумма)
            parts = rp.stdout.strip().split()
            return True, float(parts[0]), float(parts[1])
        except Exception:
            return False, 0, 0
        finally:
            if os.path.exists(src): os.unlink(src)
            if os.path.exists(exe): os.unlink(exe)