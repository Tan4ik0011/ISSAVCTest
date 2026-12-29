#include "gramschmidt.h"
void transform_columns(DATA_TYPE *storage,const DATA_TYPE *basis,DATA_TYPE *weights,DATA_TYPE *observed,
 int count,int last,int stride,int begin,DATA_TYPE initial,double multiplier){
 DATA_TYPE accumulator=initial,rounded=initial;
 double promoted=(double)initial,final_value=(double)initial;
 for(int col=begin;col<last;++col){
  accumulator=initial;
  for(int row=0;row<count;++row)accumulator=accumulator+basis[row]*storage[col+row*stride];
  rounded=(DATA_TYPE)((double)accumulator*multiplier);
  promoted=(double)rounded;
  final_value=promoted/2.0;
  weights[col]=rounded;
  for(int row=0;row<count;++row)storage[col+row*stride]=(DATA_TYPE)((double)storage[col+row*stride]-(double)basis[row]*final_value);
 }
 observed[0]=accumulator;observed[1]=rounded;observed[2]=(DATA_TYPE)promoted;observed[3]=(DATA_TYPE)final_value;
}
