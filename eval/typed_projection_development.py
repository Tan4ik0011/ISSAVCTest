"""Owned typed-rule development sources, never counted as internet examples."""
SIMPLE='''#include "gramschmidt.h"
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
'''
MIXED='''#include "gramschmidt.h"
void weighted_projection(DATA_TYPE *a,const DATA_TYPE *v,DATA_TYPE *c,DATA_TYPE *audit,
 int rows,int columns,int pitch,int first,DATA_TYPE seed,double tau){
 double dot=(double)seed,scaled=(double)seed;
 DATA_TYPE rounded=seed;
 for(int col=first;col<columns;++col){
  dot=(double)seed;
  for(int row=0;row<rows;++row)dot=dot+((double)a[row*pitch+col]*(double)v[row]);
  scaled=(dot*tau)*0.5;
  rounded=(DATA_TYPE)scaled;
  c[col]=rounded;
  for(int row=0;row<rows;++row)a[row*pitch+col]=(DATA_TYPE)((double)a[row*pitch+col]-((double)v[row]*scaled));
 }
 audit[0]=(DATA_TYPE)dot;audit[1]=(DATA_TYPE)scaled;audit[2]=rounded;
 audit[3]=(DATA_TYPE)(scaled-(double)rounded);
}
'''
UNSCALED_STORE=SIMPLE.replace('  c[j]=scaled;','  c[j]=dot;').replace('v[i]*c[j]','v[i]*scaled')
LOCAL=MIXED.replace('  dot=(double)seed;','  double inner=(double)seed;').replace('dot=dot+','inner=inner+').replace('scaled=(dot*tau)','scaled=(inner*tau)')
FIXTURES={'simple':SIMPLE,'mixed':MIXED,'unscaled_store':UNSCALED_STORE,'local':LOCAL}
