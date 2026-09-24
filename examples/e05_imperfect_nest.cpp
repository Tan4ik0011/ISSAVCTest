// ──────────────────────────────────────────────────────────────────────────────
// e05_imperfect_nest — сложность 5
// Imperfect nest: между внешним и внутренним циклом есть statement.
// collapse НЕ применим — внутренний цикл должен получить simd или parallel for.
//
// Особенность: наша система НЕ детектирует imperfect nest как collapse-кандидат,
// но может повесить parallel for на внешний цикл и ivdep на внутренний.
// Проблема: parallel for на 1D с небольшим числом итераций может быть вреден.
// ──────────────────────────────────────────────────────────────────────────────

void imperfect(double* a, const double* b, const double* c,
               int width, int height) {
    for (int i = 0; i < height; i++) {
        double scale = (i % 2 == 0) ? 1.0 : -1.0;  // мешает perfect nest
        for (int j = 0; j < width; j++) {
            a[i * width + j] = b[i * width + j] + scale * c[i * width + j];
        }
    }
}
