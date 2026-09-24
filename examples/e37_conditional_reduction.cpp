// ──────────────────────────────────────────────────────────────────────────────
// e37_conditional_reduction — сложность 6
// Reduction с условием: sum += (a[i] > 0) ? a[i] : 0
// Паттерн: conditional sum reduction.
// Ожидание: PRAGMA_OMP04 с reduction(+:sum).
// ──────────────────────────────────────────────────────────────────────────────

double positive_sum(const double* a, int n) {
    double sum = 0.0;
    for (int i = 0; i < n; i++) {
        if (a[i] > 0.0) {
            sum += a[i];
        }
    }
    return sum;
}
