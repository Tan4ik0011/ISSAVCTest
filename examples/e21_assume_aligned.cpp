// ──────────────────────────────────────────────────────────────────────────────
// e21_assume_aligned — сложность 3
// __builtin_assume_aligned → PRAGMA_SIMD_ALI01 (simd с aligned clause).
// Не должно быть PRAGMA_ALI01/ALI02 (has_assume_aligned их блокирует).
// ──────────────────────────────────────────────────────────────────────────────

void aligned_copy(double* __restrict a, const double* __restrict b, int n) {
    __builtin_assume_aligned(a, 64);
    __builtin_assume_aligned(b, 64);
    for (int i = 0; i < n; i++) {
        a[i] = b[i];
    }
}
