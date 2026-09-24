// ──────────────────────────────────────────────────────────────────────────────
// e12_tiled_2d — сложность 9
// Ручной tiling + выравнивание + ведущая размерность.
// Комбинация: has_aligned_access + tile_footprint_warning + leading_dim_misalignment
//
// Ожидание:
//   PRAGMA_SIMD_ALI01 — simd с aligned(v:64)
//   LOOP_CACHE01 — tile footprint warning
//   PRAGMA_ALI03 — padding ведущей размерности
//
// Сложность: tile_size должен детектироваться через inner_step/first_block_offset,
// ведущая размерность — через LDA в индексном выражении.
// ──────────────────────────────────────────────────────────────────────────────

void matmul_tiled(const double* __restrict a, const double* __restrict b,
                  double* __restrict c, int N, int LDA) {
    const int TS = 64;  // tile size
    for (int ti = 0; ti < N; ti += TS) {
        for (int tj = 0; tj < N; tj += TS) {
            for (int tk = 0; tk < N; tk += TS) {
                for (int i = ti; i < ti + TS && i < N; i++) {
                    for (int j = tj; j < tj + TS && j < N; j++) {
                        double sum = 0.0;
                        for (int k = tk; k < tk + TS && k < N; k++) {
                            sum += a[i * LDA + k] * b[k * LDA + j];
                        }
                        c[i * LDA + j] += sum;
                    }
                }
            }
        }
    }
}
