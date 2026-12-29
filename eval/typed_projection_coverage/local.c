#include "gramschmidt.h"
void weighted_projection(DATA_TYPE *a,const DATA_TYPE *v,DATA_TYPE *c,DATA_TYPE *audit,
 int rows,int columns,int pitch,int first,DATA_TYPE seed,double tau){
 double dot=(double)seed,scaled=(double)seed;
 DATA_TYPE rounded=seed;
 for(int col=first;col<columns;++col){
  double inner=(double)seed;
  for(int row=0;row<rows;++row)inner=inner+((double)a[row*pitch+col]*(double)v[row]);
  scaled=(inner*tau)*0.5;
  rounded=(DATA_TYPE)scaled;
  c[col]=rounded;
  for(int row=0;row<rows;++row)a[row*pitch+col]=(DATA_TYPE)((double)a[row*pitch+col]-((double)v[row]*scaled));
 }
 audit[0]=(DATA_TYPE)dot;audit[1]=(DATA_TYPE)scaled;audit[2]=rounded;
 audit[3]=(DATA_TYPE)(scaled-(double)rounded);
}
