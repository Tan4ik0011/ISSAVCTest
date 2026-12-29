#include <math.h>
#include <polybench.h>
#include "gramschmidt.h"
static
void kernel_gramschmidt(int m, int n,
			DATA_TYPE *A,
			DATA_TYPE *R,
			DATA_TYPE *Q, int leading_dimension)
{
  int i, j, k;

  DATA_TYPE nrm;

#pragma scop
  for (k = 0; k < _PB_N; k++)
    {
      nrm = SCALAR_VAL(0.0);
      for (i = 0; i < _PB_M; i++)
        nrm += A[(i)*leading_dimension+(k)] * A[(i)*leading_dimension+(k)];
      R[(k)*leading_dimension+(k)] = SQRT_FUN(nrm);
      for (i = 0; i < _PB_M; i++)
        Q[(i)*leading_dimension+(k)] = A[(i)*leading_dimension+(k)] / R[(k)*leading_dimension+(k)];
      for (j = k + 1; j < _PB_N; j++)
	{
	  R[(k)*leading_dimension+(j)] = SCALAR_VAL(0.0);
	  for (i = 0; i < _PB_M; i++)
	    R[(k)*leading_dimension+(j)] += Q[(i)*leading_dimension+(k)] * A[(i)*leading_dimension+(j)];
	  for (i = 0; i < _PB_M; i++)
	    A[(i)*leading_dimension+(j)] = A[(i)*leading_dimension+(j)] - Q[(i)*leading_dimension+(k)] * R[(k)*leading_dimension+(j)];
	}
    }
#pragma endscop

}

