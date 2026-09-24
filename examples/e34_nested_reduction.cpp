// ──────────────────────────────────────────────────────────────────────────────
// e34_nested_reduction — сложность 6
// Двойная редукция: внешний цикл parallel, внутренний reduction.
// Ожидание: PRAGMA_OMP04 на внутренний + возможно parallel for на внешний,
// но collapse не применим (не perfect nest — внутренний обнуляет частичную сумму).
// ──────────────────────────────────────────────────────────────────────────────

double nested_sum(const double* a, int rows, int cols) {
    double total = 0.0;
    for (int i = 0; i < rows; i++) {
        double row_sum = 0.0;
        for (int j = 0; j < cols; j++) {
            row_sum += a[i * cols + j];
        }
        total += row_sum;
    }
    return total;
}
