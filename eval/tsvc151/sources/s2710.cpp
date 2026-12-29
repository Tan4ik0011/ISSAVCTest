// ISAC_TSVC_CONTEXT_V1: immutable environment; arrays are bound by the runner.
#include <cmath>
using real_t = float;
constexpr int LEN_2D = 256;
int tsvc_n;
real_t tsvc_observed_scalar;
real_t *a, *b, *c, *d, *e, *x;
real_t (*aa)[LEN_2D], (*bb)[LEN_2D], (*cc)[LEN_2D], (*tt)[LEN_2D];
real_t *flat_2d_array;
int *indx;
real_t * __restrict xx;
real_t *yy;
struct tsvc_halt { int code; };
void tsvc_exit(int code) { throw tsvc_halt{code}; }
real_t test(real_t* A){
  real_t s = (real_t)0.0;
  for (int i = 0; i < 4; i++)
    s += A[i];
  return s;
}
real_t f(real_t a, real_t b){
    return a*b;
}
int s471s(void)
{

    return 0;
}
void s151s(real_t a[], real_t b[],  int m)
{
    for (int i = 0; i < tsvc_n-1; i++) {
        a[i] = a[i + m] + b[i];
    }
}
void s152s(real_t a[], real_t b[], real_t c[], int i)
{
    a[i] += b[i] * c[i];
}
// ISAC_TSVC_KERNEL_BEGIN
float s2710(int n, void* arg_info) {
int x = *(int*)arg_info;
for (int i = 0; i < n; i++) {
            if (a[i] > b[i]) {
                a[i] += b[i] * d[i];
                if (n > 10) {
                    c[i] += d[i] * d[i];
                } else {
                    c[i] = d[i] * e[i] + (real_t)1.;
                }
            } else {
                b[i] = a[i] + e[i] * e[i];
                if (x > (real_t)0.) {
                    c[i] = a[i] + d[i] * d[i];
                } else {
                    c[i] += e[i] * e[i];
                }
            }
        }
tsvc_observed_scalar = 0.;
return 0.;
}
