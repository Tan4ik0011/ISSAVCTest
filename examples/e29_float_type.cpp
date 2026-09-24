// ──────────────────────────────────────────────────────────────────────────────
// e29_float_type — сложность 2
// float вместо double. SIMD ширина ×2 (8 floats vs 4 doubles per 256-bit).
// Ожидание: DEP_SAFE01 + PAR_FOR_01. Alignment по float → 4 байта.
// ──────────────────────────────────────────────────────────────────────────────

void saxpy_float(float* a, const float* b, float c, int n) {
    for (int i = 0; i < n; i++) {
        a[i] = a[i] + b[i] * c;
    }
}
