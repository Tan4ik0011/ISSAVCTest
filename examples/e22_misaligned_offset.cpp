// ──────────────────────────────────────────────────────────────────────────────
// e22_misaligned_offset — сложность 4
// Смещение первого элемента: b[i+1] → first_element_offset = 8.
// Ожидание: PRAGMA_SIMD_ALI02 (simd без aligned), PRAGMA_ALI02 (assume_aligned diagnostic).
// Сейчас нет PRAGMA_SIMD_ALI02 — баг.
// ──────────────────────────────────────────────────────────────────────────────

void odd_offset(double* a, const double* b, int n) {
    for (int i = 0; i < n - 1; i++) {
        a[i] = b[i + 1];
    }
}
