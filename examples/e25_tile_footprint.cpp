// ──────────────────────────────────────────────────────────────────────────────
// e25_tile_footprint — сложность 8
// Ручной tiling с TS=512, 3 массива double.
// tile footprint = 512 * 3 * 8 = 12KB < 32KB (L1) — не должен ворнить.
// Но tile может не детектироваться из-за 4-уровневой вложенности.
// Ожидание: LOOP_CACHE01 если tile детектится; иначе хотя бы DEP_SAFE01.
// ──────────────────────────────────────────────────────────────────────────────

void tile_fp(const double* __restrict a, const double* __restrict b,
             double* __restrict c, int N) {
    const int TS = 512;
    for (int ti = 0; ti < N; ti += TS)
        for (int tj = 0; tj < N; tj += TS)
            for (int i = ti; i < ti + TS && i < N; i++)
                for (int j = tj; j < tj + TS && j < N; j++)
                    c[i * N + j] = a[i * N + j] + b[i * N + j];
}
