// Identical minimal compile shim for the pinned upstream TSVC s319 inner loop.
using real_t = float;
real_t *a, *b, *c, *d, *e;
real_t tsvc_observed_scalar;
#define LEN_1D 32000
#undef LEN_1D
#define LEN_1D (32000 * (a[0] == 0))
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

#undef min

#include <iostream>
#include <vector>
int main() {
  std::vector<real_t> av(32000, 0.0f), bv(32000, 0.0f), cv(32000, 0.0f);
  std::vector<real_t> dv(32000, 0.0f), ev(32000, 0.0f);
  a = av.data(); b = bv.data(); c = cv.data(); d = dv.data(); e = ev.data();
  c[0] = 1.0f;
  const real_t result = s319();
  std::cout << "sum " << result << "\n";
  std::cout << "observed " << tsvc_observed_scalar << "\n";
  return 0;
}
