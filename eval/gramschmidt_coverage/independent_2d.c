/* Own control implementation written after rule freeze, from the MGS phase
   contract. Not derived by editing PolyBench; not a third-party real original.
   This author also wrote the rule, so this is not an author-blinded holdout. */
#include <math.h>
#include "gramschmidt.h"
typedef DATA_TYPE Real;
void qr_columns(Real (*basis_out)[N+POLYBENCH_PADDING_FACTOR], const int width,
                Real (*work_inout)[N+POLYBENCH_PADDING_FACTOR], const int height,
                Real (*upper_out)[N+POLYBENCH_PADDING_FACTOR]) {
    const int rows=height, columns=width;
    for (int column=0; column<columns; column=column+1) {
        Real energy=0;
        for (int sample=0; sample<rows; sample+=1)
            energy=energy+work_inout[sample][column]*work_inout[sample][column];
        upper_out[column][column]=SQRT_FUN(energy);
        for (int sample=0; sample<rows; ++sample)
            basis_out[sample][column]=work_inout[sample][column]/upper_out[column][column];
        for (int later=1+column; later<columns; ++later) {
            Real coefficient=0;
            for (int sample=0; sample<rows; ++sample)
                coefficient=coefficient+work_inout[sample][later]*basis_out[sample][column];
            upper_out[column][later]=coefficient;
            for (int sample=0; sample<rows; sample++)
                work_inout[sample][later]-=upper_out[column][later]*basis_out[sample][column];
        }
    }
}
