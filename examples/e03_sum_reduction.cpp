// ──────────────────────────────────────────────────────────────────────────────
// e03_sum_reduction — сложность 3
// Reduction: sum += a[i]
// Ожидание: #pragma omp simd reduction(+:sum)  + parallel for reduction(+:sum)
//
// Паттерн-матчер должен детектировать sum_reduction.
// Баг-фак: reduction_vars заполняется для sum, но может не заполняться для
// dot_product / max / min — проверяем базовый случай.
// ──────────────────────────────────────────────────────────────────────────────

double sum_reduction(const double* a, int n) {
    double sum = 0.0;
    for (int i = 0; i < n; i++) {
        sum += a[i];
    }
    return sum;
}
