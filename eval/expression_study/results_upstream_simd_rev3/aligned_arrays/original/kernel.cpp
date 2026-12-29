// Identical minimal compile shim for the pinned upstream TSVC s319 inner loop.
using real_t = float;
#define LEN_1D 32000
alignas(32) real_t a[LEN_1D], b[LEN_1D], c[LEN_1D], d[LEN_1D], e[LEN_1D];
real_t tsvc_observed_scalar;
real_t s319() {
    real_t sum;
    sum = 0.;
for (int i = 0; i < LEN_1D; i++) {
            a[i] = c[i] + d[i];
            sum += a[i];
            b[i] = c[i] + e[i];
            sum += b[i];
        }
    tsvc_observed_scalar = sum;
    return sum;
}
