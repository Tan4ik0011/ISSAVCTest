// ──────────────────────────────────────────────────────────────────────────────
// e06_blend_branch — сложность 5
// Branching: if/else внутри цикла. Анализатор видит независимые итерации,
// но parallel for даст оверхед > выигрыш. Ожидание: ivdep, НЕ parallel for.
//
// Баг-фак: до недавнего фикса PAR_FOR_01 вешал parallel for на этот цикл.
// Сейчас has_branching блокирует PAR_FOR_01 — проверяем, что блокировка работает.
// ──────────────────────────────────────────────────────────────────────────────

void blend(const double* __restrict cond,
           const double* __restrict a,
           const double* __restrict b,
           double* __restrict c,
           int n) {
    for (int i = 0; i < n; i++) {
        if (cond[i] > 0.0) {
            c[i] = a[i];
        } else {
            c[i] = b[i];
        }
    }
}
