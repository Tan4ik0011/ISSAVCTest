// ──────────────────────────────────────────────────────────────────────────────
// e04_stencil_2d — сложность 4
// 2D 5pt stencil: b[i][j] = a[i][j] + a[i-1][j] + a[i+1][j] + a[i][j-1] + a[i][j+1]
// Perfect nest, 2D.
// Ожидание: #pragma omp parallel for collapse(2)
// Паттерн-матчер: stencil_2d_5pt
// ──────────────────────────────────────────────────────────────────────────────

void stencil_2d_5pt(const double* __restrict a, double* __restrict b,
                    int width, int height) {
    for (int i = 1; i < height - 1; i++) {
        for (int j = 1; j < width - 1; j++) {
            int idx = i * width + j;
            b[idx] = a[idx] + a[idx - width] + a[idx + width]
                   + a[idx - 1] + a[idx + 1];
        }
    }
}
