// ──────────────────────────────────────────────────────────────────────────────
// e08_aos_particles — сложность 6
// AoS-доступ: particles[i].x += dt * particles[i].vx
// Ожидание: AOS_SOA01 diagnostic + рекомендация SoA.
//
// Наша AoS-детекция ищет MEMBER_REF_EXPR под ARRAY_SUBSCRIPT_EXPR.
// struct_size вычисляется через sizeof-like эвристики в libclang.
// Если libclang не даёт size — struct_size = None и AoS не триггерит.
// ──────────────────────────────────────────────────────────────────────────────

struct Particle {
    float x, y, z;
    float vx, vy, vz;
};

void update_particles(struct Particle* particles, float dt, int n) {
    for (int i = 0; i < n; i++) {
        particles[i].x += dt * particles[i].vx;
        particles[i].y += dt * particles[i].vy;
        particles[i].z += dt * particles[i].vz;
    }
}
