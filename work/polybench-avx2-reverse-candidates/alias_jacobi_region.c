#include <immintrin.h>
#include <stdint.h>
/**
 * This version is stamped on May 10, 2016
 *
 * Contact:
 *   Louis-Noel Pouchet <pouchet.ohio-state.edu>
 *   Tomofumi Yuki <tomofumi.yuki.fr>
 *
 * Web address: http://polybench.sourceforge.net
 */
/* jacobi-1d.c: this file is part of PolyBench/C */

#include <stdio.h>
#include <unistd.h>
#include <string.h>
#include <math.h>

/* Include polybench common header. */
#include <polybench.h>

/* Include benchmark-specific header. */
#include "jacobi-1d.h"


/* Array initialization. */
static
void init_array (int n,
		 DATA_TYPE POLYBENCH_1D(A,N,n),
		 DATA_TYPE POLYBENCH_1D(B,N,n))
{
  int i;

  for (i = 0; i < n; i++)
      {
	A[i] = ((DATA_TYPE) i+ 2) / n;
	B[i] = ((DATA_TYPE) i+ 3) / n;
      }
}


/* DCE code. Must scan the entire live-out data.
   Can be used also to check the correctness of the output. */
static
void print_array(int n,
		 DATA_TYPE POLYBENCH_1D(A,N,n))

{
  int i;

  POLYBENCH_DUMP_START;
  POLYBENCH_DUMP_BEGIN("A");
  for (i = 0; i < n; i++)
    {
      if (i % 20 == 0) fprintf(POLYBENCH_DUMP_TARGET, "\n");
      fprintf(POLYBENCH_DUMP_TARGET, DATA_PRINTF_MODIFIER, A[i]);
    }
  POLYBENCH_DUMP_END("A");
  POLYBENCH_DUMP_FINISH;
}


/* Main computational kernel. The whole function will be timed,
   including the call and return. */
static
void kernel_jacobi_1d(int tsteps,
			    int n,
			    DATA_TYPE POLYBENCH_1D(A,N,n),
			    DATA_TYPE POLYBENCH_1D(B,N,n))
{
  int t, i;

#pragma scop
  for (t = 0; t < _PB_TSTEPS; t++)
    {
      {
          /* ISSAVCT_POLYBENCH_CANDIDATE_V1_0 */
          const uintptr_t _issavct_0_A_begin = (uintptr_t)(const void*)(A);
          const uintptr_t _issavct_0_A_end = _issavct_0_A_begin + sizeof(double) * ((2000));
          const uintptr_t _issavct_0_B_begin = (uintptr_t)(const void*)(B);
          const uintptr_t _issavct_0_B_end = _issavct_0_B_begin + sizeof(double) * ((2000));
          const int _issavct_no_overlap_0 =
      #if defined(ISSAVCT_FORCE_ALIAS_FALLBACK)
              0;
      #else
              ((_issavct_0_A_end <= _issavct_0_B_begin) || (_issavct_0_B_end <= _issavct_0_A_begin));
      #endif
          if (_issavct_no_overlap_0) {
              {
                  int i = 1;
              #if defined(__AVX2__)
                  if (__builtin_cpu_supports("avx2")) {
                      for (; i + 3 < _PB_N - 1; i += 4) {
                          const __m256d v_left = _mm256_loadu_pd(&A[i - 1]);
                          const __m256d v_center = _mm256_loadu_pd(&A[i]);
                          const __m256d v_right = _mm256_loadu_pd(&A[i + 1]);
                          const __m256d v_sum = _mm256_add_pd(
                              _mm256_add_pd(v_left, v_center), v_right);
                          const __m256d v_result = _mm256_mul_pd(
                              _mm256_set1_pd((double)(0.33333)), v_sum);
                          _mm256_storeu_pd(&B[i], v_result);
                      }
                  }
              #endif
                  for (; i < _PB_N - 1; ++i) {
                      B[i] = 0.33333 * (A[i-1] + A[i] + A[i + 1]);
                  }
              }
          } else {
              /* ISSAVCT_ALIAS_FALLBACK_PATH */
              for (i = 1; i < _PB_N - 1; i++)
              	B[i] = 0.33333 * (A[i-1] + A[i] + A[i + 1]);
          }
      };
      {
          /* ISSAVCT_POLYBENCH_CANDIDATE_V1_1 */
          const uintptr_t _issavct_1_A_begin = (uintptr_t)(const void*)(A);
          const uintptr_t _issavct_1_A_end = _issavct_1_A_begin + sizeof(double) * ((2000));
          const uintptr_t _issavct_1_B_begin = (uintptr_t)(const void*)(B);
          const uintptr_t _issavct_1_B_end = _issavct_1_B_begin + sizeof(double) * ((2000));
          const int _issavct_no_overlap_1 =
      #if defined(ISSAVCT_FORCE_ALIAS_FALLBACK)
              0;
      #else
              ((_issavct_1_A_end <= _issavct_1_B_begin) || (_issavct_1_B_end <= _issavct_1_A_begin));
      #endif
          if (_issavct_no_overlap_1) {
              {
                  int i = 1;
              #if defined(__AVX2__)
                  if (__builtin_cpu_supports("avx2")) {
                      for (; i + 3 < _PB_N - 1; i += 4) {
                          const __m256d v_left = _mm256_loadu_pd(&B[i - 1]);
                          const __m256d v_center = _mm256_loadu_pd(&B[i]);
                          const __m256d v_right = _mm256_loadu_pd(&B[i + 1]);
                          const __m256d v_sum = _mm256_add_pd(
                              _mm256_add_pd(v_left, v_center), v_right);
                          const __m256d v_result = _mm256_mul_pd(
                              _mm256_set1_pd((double)(0.33333)), v_sum);
                          _mm256_storeu_pd(&A[i], v_result);
                      }
                  }
              #endif
                  for (; i < _PB_N - 1; ++i) {
                      A[i] = 0.33333 * (B[i-1] + B[i] + B[i + 1]);
                  }
              }
          } else {
              /* ISSAVCT_ALIAS_FALLBACK_PATH */
              for (i = 1; i < _PB_N - 1; i++)
              	A[i] = 0.33333 * (B[i-1] + B[i] + B[i + 1]);
          }
      };
    }
#pragma endscop

}


int main(int argc, char** argv)
{
  /* Retrieve problem size. */
  int n = N;
  int tsteps = TSTEPS;

  /* Variable declaration/allocation. */
  POLYBENCH_1D_ARRAY_DECL(A, DATA_TYPE, N, n);
  POLYBENCH_1D_ARRAY_DECL(B, DATA_TYPE, N, n);


  /* Initialize array(s). */
  init_array (n, POLYBENCH_ARRAY(A), POLYBENCH_ARRAY(B));

  /* Start timer. */
  polybench_start_instruments;

  /* Run kernel. */
  kernel_jacobi_1d(tsteps, n, POLYBENCH_ARRAY(A), POLYBENCH_ARRAY(B));

  /* Stop and print timer. */
  polybench_stop_instruments;
  polybench_print_instruments;

  /* Prevent dead-code elimination. All live-out data must be printed
     by the function call in argument. */
  polybench_prevent_dce(print_array(n, POLYBENCH_ARRAY(A)));

  /* Be clean. */
  POLYBENCH_FREE_ARRAY(A);
  POLYBENCH_FREE_ARRAY(B);

  return 0;
}
