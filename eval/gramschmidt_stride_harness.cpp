// Additional owned runtime-stride checks. No performance acceptance here.
#include <vector>
#include <cmath>
#include <cstring>
#include <iostream>
#include <algorithm>
#include <cstdint>
#ifdef GS_FLOAT
using T=float;
#else
using T=double;
#endif
extern "C" void gs_original_stride(int,int,int,T*,T*,T*);
extern "C" void gs_candidate_stride(int,int,int,T*,T*,T*);
extern "C" int gs_fast_hits();
extern "C" int gs_fallback_hits();
static bool equal(T a,T b){
 if(std::isnan(a)||std::isnan(b))return std::isnan(a)&&std::isnan(b);
 if(std::isinf(a)||std::isinf(b))return a==b;
 return std::fabs(double(a)-double(b))<=(sizeof(T)==8?1e-12:1e-6)+(sizeof(T)==8?1e-10:1e-5)*std::fabs(double(a));
}
int main(){
 int cases=0,fast=0,fallback=0;
 for(int m:{0,1,7})for(int n:{0,1,9})for(int pitch:{-10,-1,0,1,4,9,10,8192,8193})
 for(int alias=0;alias<7;++alias)for(int off:{0,int(sizeof(T)==8?3:7)}){
  int dim=std::max(m,n)+1,base=(dim-1)*std::max(0,-pitch)+off;
  int count=dim*std::abs(pitch)+n+off+32;
  std::vector<T>a(count,T(-123.25)),r=a,q=a;
  T*ap=a.data()+base;T*rp=r.data()+base;T*qp=q.data()+base;
  if(alias==1)qp=ap;if(alias==2)rp=ap;if(alias==3)qp=rp;
  if(alias==4)qp=ap+1;if(alias==5)rp=ap+1;if(alias==6)qp=rp+1;
  for(int i=0;i<m;++i)for(int j=0;j<n;++j){ap[i*pitch+j]=T((i==j?1.:0.)+.01*std::sin(i+j*1.17));qp[i*pitch+j]=0;}
  for(int i=0;i<n;++i)for(int j=0;j<n;++j)rp[i*pitch+j]=0;
  auto aa=a,rr=r,qq=q;
  T*ac=aa.data()+base;T*rc=rr.data()+base;T*qc=qq.data()+base;
  if(alias==1)qc=ac;if(alias==2)rc=ac;if(alias==3)qc=rc;
  if(alias==4)qc=ac+1;if(alias==5)rc=ac+1;if(alias==6)qc=rc+1;
  int oldfast=gs_fast_hits(),oldfallback=gs_fallback_hits();
  gs_original_stride(m,n,pitch,ap,rp,qp);gs_candidate_stride(m,n,pitch,ac,rc,qc);
  bool eligible=m>0&&n>0&&pitch>=n&&pitch<=8192;
  if(eligible){
   auto disjoint=[](T*x,int rx,T*y,int ry,int ld){auto bx=(uintptr_t)x,by=(uintptr_t)y;return bx+(size_t)rx*ld*sizeof(T)<=by||by+(size_t)ry*ld*sizeof(T)<=bx;};
   eligible=disjoint(ap,m,rp,n,pitch)&&disjoint(ap,m,qp,m,pitch)&&disjoint(rp,n,qp,m,pitch);
  }
#ifdef GS_FORCE_TEST
  eligible=false;
#endif
  if(gs_fast_hits()-oldfast!=(eligible?1:0)||gs_fallback_hits()-oldfallback!=(eligible?0:1)){std::cerr<<"stride path mismatch m="<<m<<" n="<<n<<" pitch="<<pitch<<" alias="<<alias<<" off="<<off<<" fast="<<gs_fast_hits()-oldfast<<" fallback="<<gs_fallback_hits()-oldfallback;return 2;}
  for(int i=0;i<count;++i)if(!equal(a[i],aa[i])||!equal(r[i],rr[i])||!equal(q[i],qq[i])){
   std::cerr<<"stride array mismatch m="<<m<<" n="<<n<<" pitch="<<pitch<<" alias="<<alias<<" index="<<i;return 2;
  }
  ++cases;eligible?++fast:++fallback;
 }
 std::cout<<"{\"verified\":true,\"cases\":"<<cases<<",\"fast_cases\":"<<fast<<",\"fallback_cases\":"<<fallback<<"}";
}
