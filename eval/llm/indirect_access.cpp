void indirect_access(double* out, const double* in, const int* index, int n) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        out[i] = in[index[i]];
    }
// EVAL_LOOP_END
}
