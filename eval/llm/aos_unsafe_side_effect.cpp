struct Sample {
    float value;
    bool active;
};

extern float observe(float value);

void update_samples(Sample* samples, int n) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        if (samples[i].active) {
            samples[i].value = observe(samples[i].value);
        }
    }
// EVAL_LOOP_END
}
