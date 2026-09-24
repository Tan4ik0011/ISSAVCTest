// ──────────────────────────────────────────────────────────────────────────────
// e13_convolve_fast — сложность 10
// Полный real-world кейс: свёртка с выровненными указателями,
// assume_aligned, предвыборка.
//
// Комбинация всего:
//   - __builtin_assume_aligned → has_assume_aligned → aligned прагмы
//   - Внешний цикл независимый → ivdep
//   - Внутренний reduction → simd reduction(+:sum)
//   - Предвыборка для hiding latency
//   - const kernel_size → compile-time constant → unroll
//
// Самый сложный пример: анализатор должен собрать все факты,
// InferenceEngine — применить несколько правил одновременно,
// Optimizer — не конфликтовать рерайтами.
// ──────────────────────────────────────────────────────────────────────────────

void convolve_fast(const double* __restrict input, double* __restrict output,
                   const double* __restrict kernel, int kernel_size, int N) {
    // Гарантируем выравнивание для SIMD
    __builtin_assume_aligned(input, 64);
    __builtin_assume_aligned(output, 64);
    __builtin_assume_aligned(kernel, 64);

    int half = kernel_size / 2;
    for (int i = half; i < N - half; i++) {
        double sum = 0.0;
        // Компилятор развернёт при малом kernel_size
        #pragma GCC unroll 4
        for (int j = 0; j < kernel_size; j++) {
            sum += input[i - half + j] * kernel[j];
        }
        output[i] = sum;
    }
}
