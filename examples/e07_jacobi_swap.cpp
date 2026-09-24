// ──────────────────────────────────────────────────────────────────────────────
// e07_jacobi_swap — сложность 6
// Pointer swap между итерациями (Jacobi). Анализатор должен детектировать
// has_pointer_swap и выдавать PAR_OUTER_01: outer parallel + inner for + single swap.
//
// Проблема: PAR_OUTER_01 использует pragma_template с трёхуровневой вложенностью.
// На практике рендеринг многострочного шаблона может сломаться.
// ──────────────────────────────────────────────────────────────────────────────

void jacobi_2d(double* a, double* b, int width, int height, int iters) {
    for (int iter = 0; iter < iters; iter++) {
        for (int i = 1; i < height - 1; i++) {
            for (int j = 1; j < width - 1; j++) {
                int idx = i * width + j;
                b[idx] = (a[idx - width] + a[idx + width]
                        + a[idx - 1] + a[idx + 1]) * 0.25;
            }
        }
        double* tmp = a;
        a = b;
        b = tmp;
    }
}
