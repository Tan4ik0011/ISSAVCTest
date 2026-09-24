// ──────────────────────────────────────────────────────────────────────────────
// e27_soa — сложность 1
// SoA-доступ: a.x[i], a.y[i], a.z[i] — unit stride, trivially vectorizable.
// Не путать с AoS: p[i].x .
// Ожидание: DEP_SAFE01 + PAR_FOR_01
// ──────────────────────────────────────────────────────────────────────────────

void soa_update(float* x, float* y, float* z, float dt, int n) {
    for (int i = 0; i < n; i++) {
        x[i] += dt * y[i];
        y[i] += dt * z[i];
    }
}
