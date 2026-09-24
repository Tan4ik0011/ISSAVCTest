// ──────────────────────────────────────────────────────────────────────────────
// e09_convolve — сложность 7
// Sliding-window 1D convolution.
// Внешний цикл — по выходу (независимые итерации), внутренний — reduction.
//
// Ожидание:
//   внешний: #pragma GCC ivdep
//   внутренний: #pragma omp simd reduction(+:sum)
//   + DEP_SAFE01
//
// Проблема: бенчмарк давал 0 итераций (kernel_size == N == 128).
// Теперь kernel_size=5, N=1024 — реальная работа.
// ──────────────────────────────────────────────────────────────────────────────

void convolve(const double* __restrict input, double* __restrict output,
              const double* __restrict kernel, int kernel_size, int N) {
    int half = kernel_size / 2;
    for (int i = half; i < N - half; i++) {
        double sum = 0.0;
        for (int j = 0; j < kernel_size; j++) {
            sum += input[i - half + j] * kernel[j];
        }
        output[i] = sum;
    }
}
