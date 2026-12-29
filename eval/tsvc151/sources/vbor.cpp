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
float vbor(int n, void* arg_info) {
real_t a1, b1, c1, d1, e1, f1;
for (int i = 0; i < LEN_2D; i++) {
            a1 = a[i];
            b1 = b[i];
            c1 = c[i];
            d1 = d[i];
            e1 = e[i];
            f1 = aa[0][i];
            a1 = a1 * b1 * c1 + a1 * b1 * d1 + a1 * b1 * e1 + a1 * b1 * f1 +
                a1 * c1 * d1 + a1 * c1 * e1 + a1 * c1 * f1 + a1 * d1 * e1
                + a1 * d1 * f1 + a1 * e1 * f1;
            b1 = b1 * c1 * d1 + b1 * c1 * e1 + b1 * c1 * f1 + b1 * d1 * e1 +
                b1 * d1 * f1 + b1 * e1 * f1;
            c1 = c1 * d1 * e1 + c1 * d1 * f1 + c1 * e1 * f1;
            d1 = d1 * e1 * f1;
            x[i] = a1 * b1 * c1 * d1;
        }
tsvc_observed_scalar = 0.;
return 0.;
}
