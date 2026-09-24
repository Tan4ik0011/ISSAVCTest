#include <immintrin.h>
/**
 * This version is stamped on May 10, 2016
 *
 * Contact:
 *   Louis-Noel Pouchet <pouchet.ohio-state.edu>
 *   Tomofumi Yuki <tomofumi.yuki.fr>
 *
 * Web address: http://polybench.sourceforge.net
 */
/* durbin.c: this file is part of PolyBench/C */

#include <stdio.h>
#include <unistd.h>
#include <string.h>
#include <math.h>

/* Include polybench common header. */
#include <polybench.h>

/* Include benchmark-specific header. */
#include "durbin.h"


/* Array initialization. */
static
void init_array (int n,
		 DATA_TYPE POLYBENCH_1D(r,N,n))
{
  int i, j;

  for (i = 0; i < n; i++)
    {
      r[i] = (n+1-i);
    }
}


/* DCE code. Must scan the entire live-out data.
   Can be used also to check the correctness of the output. */
static
void print_array(int n,
		 DATA_TYPE POLYBENCH_1D(y,N,n))

{
  int i;

  POLYBENCH_DUMP_START;
  POLYBENCH_DUMP_BEGIN("y");
  for (i = 0; i < n; i++) {
    if (i % 20 == 0) fprintf (POLYBENCH_DUMP_TARGET, "\n");
    fprintf (POLYBENCH_DUMP_TARGET, DATA_PRINTF_MODIFIER, y[i]);
  }
  POLYBENCH_DUMP_END("y");
  POLYBENCH_DUMP_FINISH;
}


/* Main computational kernel. The whole function will be timed,
   including the call and return. */
static
void kernel_durbin(int n,
		   DATA_TYPE POLYBENCH_1D(r,N,n),
		   DATA_TYPE POLYBENCH_1D(y,N,n))
{
 DATA_TYPE z[N];
 DATA_TYPE alpha;
 DATA_TYPE beta;
 DATA_TYPE sum;

 int i,k;

#pragma scop
 y[0] = -r[0];
 beta = SCALAR_VAL(1.0);
 alpha = -r[0];

 for (k = 1; k < _PB_N; k++) {
   beta = (1-alpha*alpha)*beta;
   sum = SCALAR_VAL(0.0);
   /* ISSAVCT_POLYBENCH_CANDIDATE_V1_0 */
   {
       int i = 0;
   #if defined(__AVX2__)
       if (__builtin_cpu_supports("avx2")) {
           __m256d _issavct_vsum0 = _mm256_setzero_pd();
           __m256d _issavct_vsum1 = _mm256_setzero_pd();
           for (; i + 7 < k; i += 8) {
               __m256d _issavct_reverse_raw = _mm256_loadu_pd(
                   &r[k - i - 4]);
               __m256d _issavct_reverse = _mm256_permute4x64_pd(_issavct_reverse_raw, 0x1B);
               const __m256d _issavct_forward = _mm256_loadu_pd(&y[i]);
               _issavct_vsum0 = _mm256_add_pd(
                   _issavct_vsum0,
                   _mm256_mul_pd(_issavct_reverse, _issavct_forward));
   
               _issavct_reverse_raw = _mm256_loadu_pd(
                   &r[k - i - 8]);
               _issavct_reverse = _mm256_permute4x64_pd(_issavct_reverse_raw, 0x1B);
               const __m256d _issavct_forward1 = _mm256_loadu_pd(
                   &y[i + 4]);
               _issavct_vsum1 = _mm256_add_pd(
                   _issavct_vsum1,
                   _mm256_mul_pd(_issavct_reverse, _issavct_forward1));
           }
           _issavct_vsum0 = _mm256_add_pd(_issavct_vsum0, _issavct_vsum1);
           double _issavct_lanes[4];
           _mm256_storeu_pd(_issavct_lanes, _issavct_vsum0);
           for (int _issavct_lane = 0; _issavct_lane < 4; ++_issavct_lane)
               sum += _issavct_lanes[_issavct_lane];
       }
   #endif
       for (; i < k; ++i)
           sum += r[k - i - 1] * y[i];
   }
   alpha = - (r[k] + sum)/beta;

   for (i=0; i<k; i++) {
      z[i] = y[i] + alpha*y[k-i-1];
   }
   for (i=0; i<k; i++) {
     y[i] = z[i];
   }
   y[k] = alpha;
 }
#pragma endscop

}


int main(int argc, char** argv)
{
  /* Retrieve problem size. */
  int n = N;

  /* Variable declaration/allocation. */
  POLYBENCH_1D_ARRAY_DECL(r, DATA_TYPE, N, n);
  POLYBENCH_1D_ARRAY_DECL(y, DATA_TYPE, N, n);


  /* Initialize array(s). */
  init_array (n, POLYBENCH_ARRAY(r));

  /* Start timer. */
  polybench_start_instruments;

  /* Run kernel. */
  kernel_durbin (n,
		 POLYBENCH_ARRAY(r),
		 POLYBENCH_ARRAY(y));

  /* Stop and print timer. */
  polybench_stop_instruments;
  polybench_print_instruments;

  /* Prevent dead-code elimination. All live-out data must be printed
     by the function call in argument. */
  polybench_prevent_dce(print_array(n, POLYBENCH_ARRAY(y)));

  /* Be clean. */
  POLYBENCH_FREE_ARRAY(r);
  POLYBENCH_FREE_ARRAY(y);

  return 0;
}
