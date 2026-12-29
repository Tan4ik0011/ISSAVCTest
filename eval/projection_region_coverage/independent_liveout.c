/* Independent synthetic control, written after freezing rule and driver.
   The same author wrote the rule; this is not an external real-code success. */
#include "gramschmidt.h"
void remove_parallel(DATA_TYPE *book, DATA_TYPE initial, int stride, int count,
                     DATA_TYPE *data, int length, const DATA_TYPE *vector,
                     int start, DATA_TYPE *factor, int first_row,
                     int first_col, int vector_shift) {
    DATA_TYPE *sub=data+first_col+stride*first_row;
    const DATA_TYPE *v=vector+vector_shift;
    DATA_TYPE *f=factor+first_col;
    const int rows=length, columns=count;
    DATA_TYPE current=initial, aggregate=initial;
    book[2]=initial+initial;
    for (int j=start; j<=columns-1; j+=1) {
        current=0;
        for (int i=0; i<rows; ++i) current+=v[i*stride]*sub[j+i*stride];
        f[j]=current;
        for (int i=0; i<rows; i=i+1) sub[j+stride*i]-=v[stride*i]*current;
        aggregate+=current;
    }
    book[0]=aggregate;
    book[1]=current;
    for (int j=0; j<columns; ++j) book[3+j]=f[j]+initial;
}
