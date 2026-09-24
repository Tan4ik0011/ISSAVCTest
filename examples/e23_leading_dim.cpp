// ──────────────────────────────────────────────────────────────────────────────
// e23_leading_dim — сложность 7
// Матричное умножение с ведущей размерностью LDA.
// Ожидание: PRAGMA_ALI03 (padding leading dim), ALI_SCORE01.
// Сейчас LDA не детектится в a[i*LDA+k] — k не induction_var, а часть сложного index_expr.
// ──────────────────────────────────────────────────────────────────────────────

void matmul_ld(const double* __restrict a, const double* __restrict b,
               double* __restrict c, int N, int LDA) {
    for (int i = 0; i < N; i++)
        for (int j = 0; j < N; j++) {
            double sum = 0.0;
            for (int k = 0; k < N; k++)
                sum += a[i * LDA + k] * b[k * LDA + j];
            c[i * LDA + j] = sum;
        }
}
