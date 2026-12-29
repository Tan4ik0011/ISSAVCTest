void unknown(double);
#include "gramschmidt.h"
void project(DATA_TYPE *matrix,const DATA_TYPE *direction,DATA_TYPE *coefficients,
             DATA_TYPE *audit,int rows,int columns,int pitch,int first,
             int row_origin,int column_origin,int vector_origin,DATA_TYPE marker){
 const int stop_rows=rows,stop_columns=columns;
 DATA_TYPE total=marker,coefficient=marker;
 DATA_TYPE *sub=matrix+row_origin*pitch+column_origin;
 const DATA_TYPE *shared=direction+vector_origin;
 DATA_TYPE *output=coefficients+column_origin;
 audit[2]=marker*marker;
 for(int t=0;t<columns;++t) output[t]+=marker;

 for(int column=first;column<stop_columns;++column){
  coefficient=0;
  for(int sample=0;sample<stop_rows;++sample)
   coefficient+=sub[sample*pitch+column]*shared[sample];
  output[column]=coefficient;
  for(int sample=0;sample<stop_rows;++sample)
   sub[sample*pitch+column]-=shared[sample]*coefficient;
  total+=coefficient;
 }
 unknown(total); audit[0]=total;
 audit[1]=coefficient;
 for(int t=0;t<columns;++t) audit[3+t]=output[t]+marker;

}
