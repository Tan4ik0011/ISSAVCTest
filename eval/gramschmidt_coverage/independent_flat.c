/* Own independently written control, after rule freeze. Synthetic, same author;
   neither a PolyBench variation nor an externally authored real implementation. */
#include <math.h>
#include "gramschmidt.h"
void orthogonalize(DATA_TYPE *unit, DATA_TYPE *residual, int row_pitch,
                   int number_columns, DATA_TYPE *upper, int number_rows) {
    const int end_columns=number_columns-0;
    const int end_rows=number_rows+0;
    const int stride=row_pitch;
    for (int p=0; end_columns>p; ++p) {
        DATA_TYPE length2=0.0;
        for (int s=0; end_rows>s; s=s+1)
            length2+=residual[p+stride*s]*residual[stride*s+p+0];
        upper[p*stride+p]=SQRT_FUN(length2);
        for (int s=0; s<=end_rows-1; ++s)
            unit[p+s*stride]=residual[stride*s+p]/upper[p+p*stride];
        for (int t=p+1; t<=end_columns-1; t+=1) {
            upper[t+p*stride]=0;
            for (int s=0; s<end_rows; ++s)
                upper[p*stride+t]=upper[t+stride*p]+unit[p+stride*s]*residual[t+s*stride];
            for (int s=0; s<end_rows; ++s)
                residual[t+stride*s]=residual[s*stride+t]-unit[s*stride+p]*upper[p*stride+t];
        }
    }
}
