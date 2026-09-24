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
/* mvt.c: this file is part of PolyBench/C */

#include <stdio.h>
#include <unistd.h>
#include <string.h>
#include <math.h>

/* Include polybench common header. */
#include <polybench.h>

/* Include benchmark-specific header. */
#include "mvt.h"


/* Array initialization. */
static
void init_array(int n,
		DATA_TYPE POLYBENCH_1D(x1,N,n),
		DATA_TYPE POLYBENCH_1D(x2,N,n),
		DATA_TYPE POLYBENCH_1D(y_1,N,n),
		DATA_TYPE POLYBENCH_1D(y_2,N,n),
		DATA_TYPE POLYBENCH_2D(A,N,N,n,n))
{
  int i, j;

  for (i = 0; i < n; i++)
    {
      x1[i] = (DATA_TYPE) (i % n) / n;
      x2[i] = (DATA_TYPE) ((i + 1) % n) / n;
      y_1[i] = (DATA_TYPE) ((i + 3) % n) / n;
      y_2[i] = (DATA_TYPE) ((i + 4) % n) / n;
      for (j = 0; j < n; j++)
	A[i][j] = (DATA_TYPE) (i*j % n) / n;
    }
}


/* DCE code. Must scan the entire live-out data.
   Can be used also to check the correctness of the output. */
static
void print_array(int n,
		 DATA_TYPE POLYBENCH_1D(x1,N,n),
		 DATA_TYPE POLYBENCH_1D(x2,N,n))

{
  int i;

  POLYBENCH_DUMP_START;
  POLYBENCH_DUMP_BEGIN("x1");
  for (i = 0; i < n; i++) {
    if (i % 20 == 0) fprintf (POLYBENCH_DUMP_TARGET, "\n");
    fprintf (POLYBENCH_DUMP_TARGET, DATA_PRINTF_MODIFIER, x1[i]);
  }
  POLYBENCH_DUMP_END("x1");

  POLYBENCH_DUMP_BEGIN("x2");
  for (i = 0; i < n; i++) {
    if (i % 20 == 0) fprintf (POLYBENCH_DUMP_TARGET, "\n");
    fprintf (POLYBENCH_DUMP_TARGET, DATA_PRINTF_MODIFIER, x2[i]);
  }
  POLYBENCH_DUMP_END("x2");
  POLYBENCH_DUMP_FINISH;
}


/* Main computational kernel. The whole function will be timed,
   including the call and return. */
static
void kernel_mvt(int n,
		DATA_TYPE POLYBENCH_1D(x1,N,n),
		DATA_TYPE POLYBENCH_1D(x2,N,n),
		DATA_TYPE POLYBENCH_1D(y_1,N,n),
		DATA_TYPE POLYBENCH_1D(y_2,N,n),
		DATA_TYPE POLYBENCH_2D(A,N,N,n,n))
{
  int i, j;

#pragma scop
  for (i = 0; i < _PB_N; i++)
    {
        /* ISSAVCT_POLYBENCH_CANDIDATE_V1_0 */
        const uintptr_t _issavct_0_A_begin = (uintptr_t)(const void*)(A);
        const uintptr_t _issavct_0_A_end = _issavct_0_A_begin + sizeof(double) * ((2000) * (2000));
        const uintptr_t _issavct_0_x1_begin = (uintptr_t)(const void*)(x1);
        const uintptr_t _issavct_0_x1_end = _issavct_0_x1_begin + sizeof(double) * ((2000));
        const uintptr_t _issavct_0_y_1_begin = (uintptr_t)(const void*)(y_1);
        const uintptr_t _issavct_0_y_1_end = _issavct_0_y_1_begin + sizeof(double) * ((2000));
        const int _issavct_no_overlap_0 =
    #if defined(ISSAVCT_FORCE_ALIAS_FALLBACK)
            0;
    #else
            ((_issavct_0_A_end <= _issavct_0_x1_begin) || (_issavct_0_x1_end <= _issavct_0_A_begin)) &&
        ((_issavct_0_x1_end <= _issavct_0_y_1_begin) || (_issavct_0_y_1_end <= _issavct_0_x1_begin));
    #endif
        if (_issavct_no_overlap_0) {
            {
                double _issavct_acc = x1[i];
                int j = 0;
            #if defined(__AVX2__)
                if (__builtin_cpu_supports("avx2")) {
                    __m256d _issavct_vacc = _mm256_setzero_pd();
                    for (; j + 3 < _PB_N; j += 4) {
                        const __m256d _issavct_va = _mm256_loadu_pd(&A[i][j]);
                        const __m256d _issavct_vb = _mm256_loadu_pd(&y_1[j]);
                        _issavct_vacc = _mm256_add_pd(
                            _issavct_vacc, _mm256_mul_pd(_issavct_va, _issavct_vb));
                    }
                    double _issavct_lanes_j[4];
                    _mm256_storeu_pd(_issavct_lanes_j, _issavct_vacc);
                    for (int _issavct_lane = 0; _issavct_lane < 4; ++_issavct_lane)
                        _issavct_acc += _issavct_lanes_j[_issavct_lane];
                }
            #endif
                for (; j < _PB_N; ++j)
                    _issavct_acc += A[i][j] * y_1[j];
                x1[i] = _issavct_acc;
            }
        } else {
            /* ISSAVCT_ALIAS_FALLBACK_PATH */
            for (j = 0; j < _PB_N; j++)
                  x1[i] = x1[i] + A[i][j] * y_1[j];
        }
    };
  for (i = 0; i < _PB_N; i++)
    for (j = 0; j < _PB_N; j++)
      x2[i] = x2[i] + A[j][i] * y_2[j];
#pragma endscop

}


int main(int argc, char** argv)
{
  /* Retrieve problem size. */
  int n = N;

  /* Variable declaration/allocation. */
  POLYBENCH_2D_ARRAY_DECL(A, DATA_TYPE, N, N, n, n);
  POLYBENCH_1D_ARRAY_DECL(x1, DATA_TYPE, N, n);
  POLYBENCH_1D_ARRAY_DECL(x2, DATA_TYPE, N, n);
  POLYBENCH_1D_ARRAY_DECL(y_1, DATA_TYPE, N, n);
  POLYBENCH_1D_ARRAY_DECL(y_2, DATA_TYPE, N, n);


  /* Initialize array(s). */
  init_array (n,
	      POLYBENCH_ARRAY(x1),
	      POLYBENCH_ARRAY(x2),
	      POLYBENCH_ARRAY(y_1),
	      POLYBENCH_ARRAY(y_2),
	      POLYBENCH_ARRAY(A));

  /* Start timer. */
  polybench_start_instruments;

  /* Run kernel. */
  kernel_mvt (n,
	      POLYBENCH_ARRAY(x1),
	      POLYBENCH_ARRAY(x2),
	      POLYBENCH_ARRAY(y_1),
	      POLYBENCH_ARRAY(y_2),
	      POLYBENCH_ARRAY(A));

  /* Stop and print timer. */
  polybench_stop_instruments;
  polybench_print_instruments;

  /* Prevent dead-code elimination. All live-out data must be printed
     by the function call in argument. */
  polybench_prevent_dce(print_array(n, POLYBENCH_ARRAY(x1), POLYBENCH_ARRAY(x2)));

  /* Be clean. */
  POLYBENCH_FREE_ARRAY(A);
  POLYBENCH_FREE_ARRAY(x1);
  POLYBENCH_FREE_ARRAY(x2);
  POLYBENCH_FREE_ARRAY(y_1);
  POLYBENCH_FREE_ARRAY(y_2);

  return 0;
}
