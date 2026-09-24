// ──────────────────────────────────────────────────────────────────────────────
// e28_3d_loop — сложность 5
// 3D perfect nest. collapse(3) возможна.
// Ожидание: PRAGMA_OMP01 (collapse), но collapse(2) а не collapse(3) — надо проверить.
// ──────────────────────────────────────────────────────────────────────────────

void voxel_add(float* a, float* b, int nx, int ny, int nz) {
    for (int i = 0; i < nx; i++)
        for (int j = 0; j < ny; j++)
            for (int k = 0; k < nz; k++) {
                int idx = (i * ny + j) * nz + k;
                a[idx] += b[idx];
            }
}
