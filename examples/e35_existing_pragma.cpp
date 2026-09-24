// ──────────────────────────────────────────────────────────────────────────────
// e35_existing_pragma — сложность 2
// Уже есть #pragma omp simd. Анализатор не должен добавлять duplicate.
// Ожидание: DEP_SAFE01, но НЕ PAR_FOR_01 (уже есть pragma).
// ──────────────────────────────────────────────────────────────────────────────

void simd_already(double* a, const double* b, int n) {
    #pragma omp simd
    for (int i = 0; i < n; i++) {
        a[i] = b[i];
    }
}
