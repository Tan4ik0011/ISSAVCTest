#include "gramschmidt.h"
void apply_projection(DATA_TYPE *matrix,const DATA_TYPE *direction,DATA_TYPE *coefficients,
 DATA_TYPE *results,int height,int width,int leading,int start,DATA_TYPE seed,double tau){
 const int stop=width,begin=start,rows=height;
 DATA_TYPE *block=matrix+2*leading+1;
 const DATA_TYPE *vector=direction+1;
 DATA_TYPE *output=coefficients+2;
 double value=(double)seed,adjusted=(double)seed;
 for(int column=begin;column<stop;column++){
  value=(double)seed;
  for(int sample=0;sample<rows;sample++)value=value+(double)(vector[sample]*block[column+leading*sample]);
  adjusted=(value/tau)*0.5;
  output[column]=(DATA_TYPE)value;
  for(int sample=0;sample<rows;sample++)block[column+leading*sample]=(DATA_TYPE)((double)block[column+leading*sample]-adjusted*(double)vector[sample]);
 }
 results[0]=(DATA_TYPE)value;results[1]=(DATA_TYPE)adjusted;
 results[2]=output[0];results[3]=block[0];
}
