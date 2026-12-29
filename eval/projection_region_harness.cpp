// Owned whole-function verifier and timer, reusing the agreed numeric policy.
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <iomanip>
#include <string>
#include <vector>
#ifdef GS_FLOAT
using T=float;
#else
using T=double;
#endif
extern "C" void pr_original(int,int,int,int,int,T**);
extern "C" void pr_candidate(int,int,int,int,int,T**);
extern "C" int pr_fast_hits();
extern "C" int pr_fallback_hits();
using Kernel=void(*)(int,int,int,int,int,T**);
static bool equal(T a,T b){
 if(std::isnan(a)||std::isnan(b))return std::isnan(a)&&std::isnan(b);
 if(std::isinf(a)||std::isinf(b))return a==b;
 return std::fabs(double(a)-double(b))<=(sizeof(T)==8?1e-12:1e-6)+(sizeof(T)==8?1e-10:1e-5)*std::fabs(double(a));
}
static int cases=0,fast=0,fallback=0;
static constexpr int LD=N+POLYBENCH_PADDING_FACTOR;
static void initialize(T*p,int count,int owner,int profile){
 for(int i=0;i<count;++i){
  double val=owner==0?.02*std::sin(i*.17):owner==1?.03*std::cos(i*.31):owner==2?.001:0;
  if(profile==1)val=owner==0?0:owner==1?.125:0;
  p[i]=T(val);
 }
}
static bool check(int m,int n,int first,int off,int view,int alias,int profile,int mutation=-1){
 int count=(std::max(M,N)+4)*LD+N+128;
 std::vector<T> original[4],candidate[4];
 T* a[4];T*b[4];
 for(int k=0;k<4;++k){original[k].resize(count);initialize(original[k].data(),count,k,profile);candidate[k]=original[k];a[k]=original[k].data()+64+off;b[k]=candidate[k].data()+64+off;}
 if(alias){int index=0;bool done=false;for(int x=0;x<4&&!done;++x)for(int y=x+1;y<4;++y)for(int shift=0;shift<2;++shift){
  ++index;if(index==alias){a[y]=a[x]+shift;b[y]=b[x]+shift;done=true;break;}
 }}
 int oldfast=pr_fast_hits(),oldfallback=pr_fallback_hits();
 pr_original(m,n,LD,first,view,a);pr_candidate(m,n,LD,first,view,b);
#ifndef PR_TIMING
 if(pr_fast_hits()-oldfast+pr_fallback_hits()-oldfallback!=1){std::cerr<<"path counters";return false;}
#ifdef PR_FORCE_TEST
 if(pr_fast_hits()!=oldfast){std::cerr<<"forced path";return false;}
#endif
#endif
 if(mutation>=0)candidate[mutation][64+off]+=1;
 for(int k=0;k<4;++k)for(int i=0;i<count;++i)if(!equal(original[k][i],candidate[k][i])){
  std::cerr<<"array mismatch owner="<<k<<" m="<<m<<" n="<<n<<" first="<<first<<" view="<<view<<" alias="<<alias<<" index="<<i;return false;
 }
 ++cases;fast+=pr_fast_hits()-oldfast;fallback+=pr_fallback_hits()-oldfallback;return true;
}
static bool verify(){
 for(int m:{0,1,7,M})for(int n:{0,1,3,4,7,8,9,17,N})
 for(int first:{-1,0,std::min(2,n),n})for(int off:{0,int(sizeof(T)==8?3:7)})for(int view:{0,1})
 for(int alias=0;alias<13;++alias)for(int profile:{0,1})
  if(!check(m,n,first,off,view,alias,profile))return false;
 std::cout<<"{\"verified\":true,\"cases\":"<<cases<<",\"fast_cases\":"<<fast<<",\"fallback_cases\":"<<fallback<<"}";return true;
}
static volatile T sink=0;
static double timed(Kernel f,int profile,bool allocation){
 T*p[4]={};int sizes[4]={};
 int counts[4]={(M+4)*LD+N+128,M*PR_VECTOR_STRIDE+128,N+128,N+128};
 auto setup=[&](){for(int k=0;k<4;++k){sizes[k]=counts[k];p[k]=(T*)std::malloc(sizes[k]*sizeof(T));if(!p[k])std::exit(7);initialize(p[k],sizes[k],k,profile);}};
 if(!allocation)setup();
 asm volatile("":::"memory");auto begin=std::chrono::steady_clock::now();
 if(allocation)setup();
 T*views[4]={p[0]+64,p[1]+64,p[2]+64,p[3]+64};f(M,N,LD,0,1,views);
 if(allocation){sink+=views[0][0]+views[2][0]+views[3][0];for(auto x:p)std::free(x);}
 asm volatile("":::"memory");auto end=std::chrono::steady_clock::now();
 if(!allocation){sink+=views[0][0]+views[2][0]+views[3][0];for(auto x:p)std::free(x);}
 return std::chrono::duration<double,std::micro>(end-begin).count();
}
static void bench(){
 bool comma=false;std::cout<<"[";
 for(int profile:{0,1})for(bool allocation:{false,true}){
  if(!check(M,N,0,0,1,0,profile))std::exit(2);
  for(int i=0;i<3;++i){timed(pr_original,profile,allocation);timed(pr_candidate,profile,allocation);}
  std::vector<double>a,b;
  for(int i=0;i<31;++i){double x,y;if(i%2){y=timed(pr_candidate,profile,allocation);x=timed(pr_original,profile,allocation);}else{x=timed(pr_original,profile,allocation);y=timed(pr_candidate,profile,allocation);}a.push_back(x);b.push_back(y);}
  if(comma)std::cout<<",";comma=true;
  std::cout<<"{\"profile\":"<<profile<<",\"scope\":\""<<(allocation?"allocation_init_function_free":"whole_function")<<"\",\"original_samples_us\":[";
  for(int i=0;i<31;++i){if(i)std::cout<<",";std::cout<<a[i];}std::cout<<"],\"candidate_samples_us\":[";
  for(int i=0;i<31;++i){if(i)std::cout<<",";std::cout<<b[i];}std::cout<<"]}";
 }std::cout<<"]";
}
int main(int argc,char**argv){std::cout<<std::setprecision(17);if(argc==1)return verify()?0:2;if(std::string(argv[1])=="bench"){bench();return 0;}return check(7,9,0,0,1,0,0,std::atoi(argv[1]))?0:2;}
