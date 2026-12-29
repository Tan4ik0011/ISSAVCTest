/* Own control implementation written from the projection contract after rule
   freeze. Same author, not externally authored or author-blinded. */
#include "gramschmidt.h"
void subtract_components(DATA_TYPE *coeff, int width, const DATA_TYPE *normal,
                         DATA_TYPE *observations, int height, DATA_TYPE *values,
                         int leading, int begin, int row_start, int col_start,
                         int normal_start, DATA_TYPE tag) {
    const int h=height+0, w=width-0;
    DATA_TYPE *tile=&values[row_start*leading+col_start];
    DATA_TYPE *answers=coeff+col_start;
    const DATA_TYPE *common=&normal[normal_start];
    DATA_TYPE checksum=tag*tag;
    observations[2]=tag;
    for (int c=begin; w>c; c=c+1) {
        DATA_TYPE component=0.0;
        for (int r=0; h>r; r+=1)
            component=common[r]*tile[c+leading*r]+component;
        answers[c]=component;
        for (int r=0; r<=h-1; ++r)
            tile[c+r*leading]=tile[r*leading+c]-answers[c]*common[r];
        checksum+=answers[c];
    }
    observations[0]=checksum;
    observations[1]=answers[0]+tag;
    for (int c=0; c<w; c++) observations[c+3]=answers[c];
}
