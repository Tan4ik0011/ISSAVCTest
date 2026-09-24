// ──────────────────────────────────────────────────────────────────────────────
// e19_recurrence_dist2 — сложность 6
// Recurrence c distance=2: a[i] = a[i-2] + b[i]
// Должен дать DEP_UNR01 (unroll), НЕ DEP_REC01 (reject).
// ──────────────────────────────────────────────────────────────────────────────

void recurrence_dist2(double* a, const double* b, int n) {
    for (int i = 2; i < n; i++) {
        a[i] = a[i - 2] + b[i];
    }
}
