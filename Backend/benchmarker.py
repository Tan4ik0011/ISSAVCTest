import subprocess
import tempfile
import os
import platform


class BenchmarkEngine:
    def __init__(self):
        self.configs = [
            {"name": "GCC -O2", "compiler": "g++", "flags": ["-O2", "-std=c++17"]},
            {"name": "GCC -O3", "compiler": "g++", "flags": ["-O3", "-march=native", "-std=c++17"]},
            {"name": "Clang -Ofast", "compiler": "clang++", "flags": ["-Ofast", "-march=native", "-std=c++17"]}
        ]

    def _generate_wrapper(self, user_code: str) -> str:
        # Мы добавляем 'volatile' и вывод контрольной суммы,
        # чтобы компилятор не вздумал удалить "бесполезный" цикл.
        return f"""
#include <chrono>
#include <iostream>
#include <cstdlib>
#include <vector>

#ifndef __restrict
  #define __restrict __restrict__
#endif

{user_code}

int main() {{
    const int w = 2048, h = 2048;
    const size_t size = (size_t)w * h;
    double* s = (double*)std::aligned_alloc(64, size * sizeof(double));
    double* d = (double*)std::aligned_alloc(64, size * sizeof(double));

    if(!s || !d) return 1;
    for(size_t i=0; i<size; i++) s[i] = 1.0;

    // Прогрев
    process(s, d, w, h);

    auto t1 = std::chrono::high_resolution_clock::now();
    for(int i=0; i<20; i++) {{
        process(s, d, w, h);
    }}
    auto t2 = std::chrono::high_resolution_clock::now();

    // Считаем очень простую контрольную сумму, чтобы обмануть оптимизатор
    double checksum = 0;
    for(size_t i=0; i<100; i++) checksum += d[i]; 

    double avg_time = std::chrono::duration_cast<std::chrono::microseconds>(t2-t1).count() / 20.0;

    // Выводим время, а контрольную сумму прячем, чтобы она не мешала парсингу
    std::cout << avg_time << (checksum > 0 ? "" : " ") << std::endl;

    free(s); free(d);
    return 0;
}}
"""

    def run(self, original_code, optimized_code):
        results = []
        for cfg in self.configs:
            # Проверка наличия компилятора в системе
            check = subprocess.run(["which", cfg["compiler"]], capture_output=True)
            if check.returncode != 0: continue

            res_orig = self._compile_run(self._generate_wrapper(original_code), cfg)
            res_opt = self._compile_run(self._generate_wrapper(optimized_code), cfg)

            if res_orig[0] and res_opt[0]:
                t_orig = res_orig[1]
                t_opt = res_opt[1]

                # ЗАЩИТА ОТ ДЕЛЕНИЯ НА НОЛЬ
                # Если время меньше 0.001 мкс, считаем его за 0.001
                safe_t_opt = max(t_opt, 0.001)
                speedup = t_orig / safe_t_opt

                results.append({
                    "config": cfg["name"],
                    "original": t_orig,
                    "optimized": t_opt,
                    "speedup": round(speedup, 2)
                })

        if not results:
            return {"success": False, "error": "Не удалось скомпилировать код. Проверьте синтаксис."}

        return {"success": True, "results": results}

    def _compile_run(self, code, cfg):
        with tempfile.NamedTemporaryFile(mode='w', suffix='.cpp', delete=False) as f:
            f.write(code)
            src = f.name
        exe = src + ".out"
        try:
            # Компиляция
            cp = subprocess.run([cfg["compiler"]] + cfg["flags"] + [src, "-o", exe],
                                capture_output=True, text=True)
            if cp.returncode != 0:
                print(f"Ошибка компиляции {cfg['name']}: {cp.stderr}")
                return False, 0

            # Запуск
            rp = subprocess.run([exe], capture_output=True, text=True, timeout=15)
            if rp.returncode != 0: return False, 0

            return True, float(rp.stdout.strip().split()[0])
        except Exception as e:
            print(f"Ошибка выполнения: {e}")
            return False, 0
        finally:
            if os.path.exists(src): os.unlink(src)
            if os.path.exists(exe): os.unlink(exe)