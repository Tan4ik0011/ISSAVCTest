#include "gramschmidt.h"
void project(DATA_TYPE *a,const DATA_TYPE *v,DATA_TYPE *c,DATA_TYPE *audit,
 int rows,int columns,int pitch,int first,DATA_TYPE seed,double tau){
 DATA_TYPE dot=seed, scaled=seed;
 for(int j=first;j<columns;++j){
  dot=seed;
  for(int i=0;i<rows;++i)dot+=a[i*pitch+j]*v[i];
  scaled=(DATA_TYPE)((double)dot*tau);
  c[j]=scaled;
  for(int i=0;i<rows;++i)a[i*pitch+j]-=v[i]*c[j];
 }
 audit[0]=dot;audit[1]=scaled;audit[2]=c[0];audit[3]=a[0];
}
