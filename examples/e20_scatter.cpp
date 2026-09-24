// ──────────────────────────────────────────────────────────────────────────────
// e20_scatter — сложность 8
// Scatter: a[idx[i]] = v[i]
// Непрямой индекс — data_flow не видит dependence.
// Ожидание: PAR_NO_03 (atomics), но сейчас false positive DEP_SAFE01.
// ──────────────────────────────────────────────────────────────────────────────

void scatter(double* a, const int* idx, const double* v, int n) {
    for (int i = 0; i < n; i++) {
        a[idx[i]] = v[i];
    }
}
