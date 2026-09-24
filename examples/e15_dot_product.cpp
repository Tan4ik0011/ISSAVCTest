// ──────────────────────────────────────────────────────────────────────────────
// e15_dot_product — сложность 3
// Dot product: sum += a[i] * b[i]
// Паттерн: dot_product, reduction(+:sum)
// ──────────────────────────────────────────────────────────────────────────────

double dot_product(const double* a, const double* b, int n) {
    double sum = 0.0;
    for (int i = 0; i < n; i++) {
        sum += a[i] * b[i];
    }
    return sum;
}
