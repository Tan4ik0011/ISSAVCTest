void indirect_scatter(float* out, const float* in, const int* index, int n) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        out[index[i]] = in[i];
    }
// EVAL_LOOP_END
}
