struct Particle {
    float x;
    float y;
    float vx;
    float vy;
};

void update_particles_small_dt(Particle* particles, int n, float dt) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        particles[i].x += particles[i].vx * dt;
        particles[i].y += particles[i].vy * dt;
    }
// EVAL_LOOP_END
}
