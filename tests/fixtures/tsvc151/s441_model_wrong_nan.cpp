#include <immintrin.h>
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
float s441(int n, void* arg_info) {
    real_t* ad = d;
    real_t* ab = b;
    real_t* ac = c;
    real_t* aa = a;
    
    const int simd_width = 8;
    int simd_loops = n / simd_width;
    
    for (int i = 0; i < simd_loops; i++) {
        __m256 d_vec = _mm256_loadu_ps(&ad[i * 8]);
        __m256 b_vec = _mm256_loadu_ps(&ab[i * 8]);
        __m256 c_vec = _mm256_loadu_ps(&ac[i * 8]);
        __m256 a_vec = _mm256_loadu_ps(&aa[i * 8]);
        
        __m256 d_neg = _mm256_cmp_ps(d_vec, _mm256_setzero_ps(), _CMP_LT_OQ);
        __m256 d_eq_zero = _mm256_cmp_ps(d_vec, _mm256_setzero_ps(), _CMP_EQ_OQ);
        __m256 d_pos = _mm256_cmp_ps(d_vec, _mm256_setzero_ps(), _CMP_GT_OQ);
        
        __m256 b_times_c = _mm256_mul_ps(b_vec, c_vec);
        __m256 b_times_b = _mm256_mul_ps(b_vec, b_vec);
        __m256 c_times_c = _mm256_mul_ps(c_vec, c_vec);
        
        __m256 branch1 = _mm256_blendv_ps(b_times_c, b_times_b, d_eq_zero);
        __m256 result = _mm256_blendv_ps(branch1, c_times_c, d_pos);
        
        __m256 a_plus = _mm256_add_ps(a_vec, result);
        _mm256_storeu_ps(&aa[i * 8], a_plus);
    }
    
    int tail = n % simd_width;
    for (int i = 0; i < tail; i++) {
        if (d[i] < (real_t)0.) {
            a[i] += b[i] * c[i];
        } else if (d[i] == (real_t)0.) {
            a[i] += b[i] * b[i];
        } else {
            a[i] += c[i] * c[i];
        }
    }
    
    tsvc_observed_scalar = 0.;
    return 0.;
}
