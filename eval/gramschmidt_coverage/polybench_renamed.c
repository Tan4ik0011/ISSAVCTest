/**
 * This version is stamped on May 10, 2016
 *
 * Contact:
 *   Louis-Noel Pouchet <pouchet.ohio-state.edu>
 *   Tomofumi Yuki <tomofumi.yuki.fr>
 *
 * Web address: http://polybench.sourceforge.net
 */
/* gramschmidt.c: this file is part of PolyBench/C */

#include <stdio.h>
#include <unistd.h>
#include <string.h>
#include <math.h>

/* Include polybench common header. */
#include <polybench.h>

/* Include benchmark-specific header. */
#include "gramschmidt.h"


/* Array initialization. */
static
void init_array(int height, int width,
		DATA_TYPE POLYBENCH_2D(storage,M,N,height,width),
		DATA_TYPE POLYBENCH_2D(factor,N,N,width,width),
		DATA_TYPE POLYBENCH_2D(unit,M,N,height,width))
{
  int sample, later;

  for (sample = 0; sample < height; sample++)
    for (later = 0; later < width; later++) {
      storage[sample][later] = (((DATA_TYPE) ((sample*later) % height) / height )*100) + 10;
      unit[sample][later] = 0.0;
    }
  for (sample = 0; sample < width; sample++)
    for (later = 0; later < width; later++)
      factor[sample][later] = 0.0;
}


/* DCE code. Must scan the entire live-out data.
   Can be used also to check the correctness of the output. */
static
void print_array(int height, int width,
		 DATA_TYPE POLYBENCH_2D(storage,M,N,height,width),
		 DATA_TYPE POLYBENCH_2D(factor,N,N,width,width),
		 DATA_TYPE POLYBENCH_2D(unit,M,N,height,width))
{
  int sample, later;

  POLYBENCH_DUMP_START;
  POLYBENCH_DUMP_BEGIN("factor");
  for (sample = 0; sample < width; sample++)
    for (later = 0; later < width; later++) {
	if ((sample*width+later) % 20 == 0) fprintf (POLYBENCH_DUMP_TARGET, "\width");
	fprintf (POLYBENCH_DUMP_TARGET, DATA_PRINTF_MODIFIER, factor[sample][later]);
    }
  POLYBENCH_DUMP_END("factor");

  POLYBENCH_DUMP_BEGIN("unit");
  for (sample = 0; sample < height; sample++)
    for (later = 0; later < width; later++) {
	if ((sample*width+later) % 20 == 0) fprintf (POLYBENCH_DUMP_TARGET, "\width");
	fprintf (POLYBENCH_DUMP_TARGET, DATA_PRINTF_MODIFIER, unit[sample][later]);
    }
  POLYBENCH_DUMP_END("unit");
  POLYBENCH_DUMP_FINISH;
}


/* Main computational kernel. The whole function will be timed,
   including the call and return. */
/* QR Decomposition with Modified Gram Schmidt:
 http://www.inf.ethz.ch/personal/gander/ */
static
void factorize(int height, int width,
			DATA_TYPE POLYBENCH_2D(storage,M,N,height,width),
			DATA_TYPE POLYBENCH_2D(factor,N,N,width,width),
			DATA_TYPE POLYBENCH_2D(unit,M,N,height,width))
{
  int sample, later, pivot;

  DATA_TYPE energy;

#pragma scop
  for (pivot = 0; pivot < width; pivot++)
    {
      energy = SCALAR_VAL(0.0);
      for (sample = 0; sample < height; sample++)
        energy += storage[sample][pivot] * storage[sample][pivot];
      factor[pivot][pivot] = SQRT_FUN(energy);
      for (sample = 0; sample < height; sample++)
        unit[sample][pivot] = storage[sample][pivot] / factor[pivot][pivot];
      for (later = pivot + 1; later < width; later++)
	{
	  factor[pivot][later] = SCALAR_VAL(0.0);
	  for (sample = 0; sample < height; sample++)
	    factor[pivot][later] += unit[sample][pivot] * storage[sample][later];
	  for (sample = 0; sample < height; sample++)
	    storage[sample][later] = storage[sample][later] - unit[sample][pivot] * factor[pivot][later];
	}
    }
#pragma endscop

}


int main(int argc, char** argv)
{
  /* Retrieve problem size. */
  int height = M;
  int width = N;

  /* Variable declaration/allocation. */
  POLYBENCH_2D_ARRAY_DECL(storage,DATA_TYPE,M,N,height,width);
  POLYBENCH_2D_ARRAY_DECL(factor,DATA_TYPE,N,N,width,width);
  POLYBENCH_2D_ARRAY_DECL(unit,DATA_TYPE,M,N,height,width);

  /* Initialize array(s). */
  init_array (height, width,
	      POLYBENCH_ARRAY(storage),
	      POLYBENCH_ARRAY(factor),
	      POLYBENCH_ARRAY(unit));

  /* Start timer. */
  polybench_start_instruments;

  /* Run kernel. */
  factorize (height, width,
		      POLYBENCH_ARRAY(storage),
		      POLYBENCH_ARRAY(factor),
		      POLYBENCH_ARRAY(unit));

  /* Stop and print timer. */
  polybench_stop_instruments;
  polybench_print_instruments;

  /* Prevent dead-code elimination. All live-out data must be printed
     by the function call in argument. */
  polybench_prevent_dce(print_array(height, width, POLYBENCH_ARRAY(storage), POLYBENCH_ARRAY(factor), POLYBENCH_ARRAY(unit)));

  /* Be clean. */
  POLYBENCH_FREE_ARRAY(storage);
  POLYBENCH_FREE_ARRAY(factor);
  POLYBENCH_FREE_ARRAY(unit);

  return 0;
}
