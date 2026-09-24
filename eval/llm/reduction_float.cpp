float reduction_float(const float* data, int n) {
    float sum = 0.0f;
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        sum += data[i];
    }
// EVAL_LOOP_END
    return sum;
}
