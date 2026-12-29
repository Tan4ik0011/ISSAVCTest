// Owned verifier/measurement driver; the two full C translation units are separate.
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <limits>
#include <vector>
#ifdef GS_FLOAT
using T=float;
#else
using T=double;
#endif
constexpr int LD=N+POLYBENCH_PADDING_FACTOR;
extern "C" void gs_original(int,int,T*,T*,T*);
extern "C" void gs_candidate(int,int,T*,T*,T*);
extern "C" void gs_init(int,int,T*,T*,T*);
extern "C" int gs_fast_hits();
extern "C" int gs_fallback_hits();
using Kernel=void(*)(int,int,T*,T*,T*);
static bool equal(T a,T b){
 if(std::isnan(a)||std::isnan(b))return std::isnan(a)&&std::isnan(b);
 if(std::isinf(a)||std::isinf(b))return a==b;
 return std::fabs(double(a)-double(b)) <= (sizeof(T)==8?1e-12:1e-6)+(sizeof(T)==8?1e-10:1e-5)*std::fabs(double(a));
}
static void initialize(int m,int n,T* a,T* r,T* q,int profile){
 if(profile==0 && m>0){gs_init(m,n,a,r,q);return;}
 for(int i=0;i<m;++i)for(int j=0;j<n;++j){
  double noise=0.01*std::sin(i*1.37+j*1.17)/std::sqrt(double(std::max(1,m*n)));
  a[i*LD+j]=T((i==j?1.0:0.0)+noise);q[i*LD+j]=0;
  if(profile==2)a[i*LD+j]=T((i%2?-1.:1.)*(1.+j*1e-6)); // rank deficient
  if(profile==3)a[i*LD+j]=0; // zero norms: preserve NaN/Inf semantics
 }
 for(int i=0;i<n;++i)for(int j=0;j<n;++j)r[i*LD+j]=0;
}
static double residual(const std::vector<T>& input,T* r,T* q,int m,int n){
 long double diff=0,norm=0;
 for(int i=0;i<m;++i)for(int j=0;j<n;++j){
  long double product=0;for(int k=0;k<n;++k)product+=static_cast<long double>(q[i*LD+k])*r[k*LD+j];
  long double delta=product-input[i*LD+j];diff+=delta*delta;norm+=static_cast<long double>(input[i*LD+j])*input[i*LD+j];
 }
 return double(std::sqrt(diff/std::max(norm,1e-300L)));
}
static double orthogonality(T* q,int m,int n){
 long double sum=0;
 for(int i=0;i<n;++i)for(int j=0;j<n;++j){
  long double value=0;for(int k=0;k<m;++k)value+=static_cast<long double>(q[k*LD+i])*q[k*LD+j];
  value-=i==j?1:0;sum+=value*value;
 }
 return double(std::sqrt(sum));
}
static int cases=0,fast_cases=0,fallback_cases=0;
static double worst_residual=0,worst_ortho=0;
static bool check(int m,int n,int offset,int alias,int profile,int mutation=0){
 const int count=std::max(M,N)*LD+offset+16;
 const T sentinel=T(-123.25);
 std::vector<T> a(count,sentinel),r(count,sentinel),q(count,sentinel);
 T* ap=a.data()+offset;T* rp=r.data()+offset;T* qp=q.data()+offset;
 if(alias==1)qp=ap;if(alias==2)rp=ap;if(alias==3)qp=rp;
 if(alias==4)qp=ap+1;if(alias==5)rp=ap+1;if(alias==6)qp=rp+1;
 initialize(m,n,ap,rp,qp,profile);
 auto aa=a,rr=r,qq=q;
 T* ac=aa.data()+offset;T* rc=rr.data()+offset;T* qc=qq.data()+offset;
 if(alias==1)qc=ac;if(alias==2)rc=ac;if(alias==3)qc=rc;
 if(alias==4)qc=ac+1;if(alias==5)rc=ac+1;if(alias==6)qc=rc+1;
 auto initial_a=std::vector<T>(ap,ap+M*LD);
 int fast=gs_fast_hits(),fallback=gs_fallback_hits();
 gs_original(m,n,ap,rp,qp);gs_candidate(m,n,ac,rc,qc);
 bool eligible=m>0 && n>0 && alias==0;
#ifdef GS_FORCE_TEST
 eligible=false;
#endif
#ifndef GS_TIMING
 if(eligible ? gs_fast_hits()!=fast+1 : gs_fallback_hits()!=fallback+1){std::cerr<<"path coverage";return false;}
#endif
 if(mutation==1)ac[0]+=T(1);if(mutation==2)rc[0]+=T(1);if(mutation==3)qc[0]+=T(1);
 // Union of written regions permits overlap semantics while protecting all gaps.
 auto compare=[&](std::vector<T>& expected,std::vector<T>& actual){
  std::vector<bool> active(count,false);
  auto mark=[&](T* p,int rows,bool triangular){
   uintptr_t begin=(uintptr_t)expected.data(),end=begin+expected.size()*sizeof(T),address=(uintptr_t)p;
   if(address<begin||address>=end)return;
   int base=int((address-begin)/sizeof(T));
   for(int i=0;i<rows;++i)for(int j=triangular?i:0;j<n;++j)active[base+i*LD+j]=true;
  };
  mark(ap,m,false);mark(qp,m,false);mark(rp,n,true);
  for(int i=0;i<count;++i){
   bool ok=active[i]?equal(expected[i],actual[i]):std::memcmp(&expected[i],&actual[i],sizeof(T))==0;
   if(!ok){std::cerr<<"array mismatch m="<<m<<" n="<<n<<" alias="<<alias<<" profile="<<profile<<" index="<<i;return false;}
  }return true;
 };
 if(!compare(a,aa)||!compare(r,rr)||!compare(q,qq))return false;
 // Known full-column-rank family: ||E||_2 <= ||E||_F <= .01,
 // singular values of [I;0]+E in [.99,1.01], kappa_2 <=1.01/.99.
 if(alias==0 && profile==1 && m>=n && n>0){
  double residual0=residual(initial_a,rp,qp,m,n),residual1=residual(initial_a,rc,qc,m,n);
  double ortho0=orthogonality(qp,m,n),ortho1=orthogonality(qc,m,n);
  double bound=64*std::numeric_limits<T>::epsilon()*std::max(m,n)*(1.01/.99);
  if(!std::isfinite(residual1)||!std::isfinite(ortho1)||residual0>bound||residual1>bound||ortho0>bound||ortho1>bound){std::cerr<<"QR quality";return false;}
  worst_residual=std::max(worst_residual,residual1);worst_ortho=std::max(worst_ortho,ortho1);
 }
 ++cases;eligible?++fast_cases:++fallback_cases;return true;
}
static bool verify(){
 for(int m:{0,1,2,7,16,M})for(int n:{0,1,2,3,4,7,8,9,15,16,17,31,32,N})
  for(int offset:{0,int(sizeof(T)==8?3:7)})for(int alias=0;alias<7;++alias)for(int profile=0;profile<4;++profile)
   if(!check(m,n,offset,alias,profile))return false;
 std::cout<<"{\"verified\":true,\"cases\":"<<cases<<",\"fast_cases\":"<<fast_cases<<",\"fallback_cases\":"<<fallback_cases
  <<",\"worst_well_conditioned_residual\":"<<worst_residual<<",\"worst_well_conditioned_orthogonality\":"<<worst_ortho<<"}";
 return true;
}
static volatile T sink=0;
static void quality_json(const std::vector<T>& input,T* r,T* q){
 bool finite=true;
 for(int i=0;i<N;++i)for(int j=0;j<N;++j)finite=finite&&std::isfinite(r[i*LD+j]);
 for(int i=0;i<M;++i)for(int j=0;j<N;++j)finite=finite&&std::isfinite(q[i*LD+j]);
 std::cout<<"{\"finite\":"<<(finite?"true":"false")<<",\"relative_residual\":";
 if(finite)std::cout<<residual(input,r,q,M,N);else std::cout<<"null";
 std::cout<<",\"orthogonality_frobenius\":";
 if(finite)std::cout<<orthogonality(q,M,N);else std::cout<<"null";
 std::cout<<"}";
}
static double timed(Kernel f,const std::vector<T>& input,int profile,bool whole){
 const int m=M,n=N;
 T* a=nullptr;T* r=nullptr;T* q=nullptr;
 if(!whole){a=(T*)std::malloc((M+1)*LD*sizeof(T));r=(T*)std::malloc((N+1)*LD*sizeof(T));q=(T*)std::malloc((M+1)*LD*sizeof(T));if(!a||!r||!q)std::exit(7);std::copy(input.begin(),input.end(),a);std::fill(r,r+N*LD,0);std::fill(q,q+M*LD,0);}
 asm volatile("" ::: "memory");auto t0=std::chrono::steady_clock::now();
 if(whole){a=(T*)std::malloc((M+1)*LD*sizeof(T));r=(T*)std::malloc((N+1)*LD*sizeof(T));q=(T*)std::malloc((M+1)*LD*sizeof(T));if(!a||!r||!q)std::exit(7);initialize(m,n,a,r,q,profile);}
 f(m,n,a,r,q);
 if(whole){sink+=a[0]+r[0]+q[0];std::free(a);std::free(r);std::free(q);}
 asm volatile("" ::: "memory");auto t1=std::chrono::steady_clock::now();
 if(!whole){sink+=a[0]+r[0]+q[0];std::free(a);std::free(r);std::free(q);}
 return std::chrono::duration<double,std::micro>(t1-t0).count();
}
static void bench(){
 std::cout<<"[";bool comma=false;
 for(int profile:{0,1})for(bool whole:{false,true}){
  std::vector<T> input(M*LD),r(N*LD),q(M*LD);initialize(M,N,input.data(),r.data(),q.data(),profile);
  // The same full-function numerical check at the benchmark geometry.
  if(!check(M,N,0,0,profile))std::exit(2);
  auto original_quality_a=input,candidate_quality_a=input;
  std::vector<T> original_quality_r(N*LD,0),candidate_quality_r(N*LD,0),original_quality_q(M*LD,0),candidate_quality_q(M*LD,0);
  gs_original(M,N,original_quality_a.data(),original_quality_r.data(),original_quality_q.data());
  gs_candidate(M,N,candidate_quality_a.data(),candidate_quality_r.data(),candidate_quality_q.data());
  for(int j=0;j<3;++j){timed(gs_original,input,profile,whole);timed(gs_candidate,input,profile,whole);}
  std::vector<double> original,candidate;
  for(int j=0;j<31;++j){double a,b;if(j%2){b=timed(gs_candidate,input,profile,whole);a=timed(gs_original,input,profile,whole);}else{a=timed(gs_original,input,profile,whole);b=timed(gs_candidate,input,profile,whole);}original.push_back(a);candidate.push_back(b);}
  if(comma)std::cout<<",";comma=true;
  std::cout<<"{\"profile\":"<<profile<<",\"scope\":\""<<(whole?"allocation_init_function_free":"whole_function")<<"\",\"original_samples_us\":[";
  for(int j=0;j<31;++j){if(j)std::cout<<",";std::cout<<original[j];}std::cout<<"],\"candidate_samples_us\":[";
  for(int j=0;j<31;++j){if(j)std::cout<<",";std::cout<<candidate[j];}std::cout<<"],\"quality\":{\"original\":";
  quality_json(input,original_quality_r.data(),original_quality_q.data());std::cout<<",\"candidate\":";
  quality_json(input,candidate_quality_r.data(),candidate_quality_q.data());std::cout<<"},\"orthogonality_gate\":\""<<(profile==1&&M>=N?"well_conditioned_engineering_bound":"diagnostic_only_rank_or_conditioning_not_certified")<<"\"}";
 }
 std::cout<<"]";
}
int main(int argc,char** argv){
 std::cout<<std::setprecision(17);
 if(argc==1)return verify()?0:2;
 if(std::string(argv[1])=="bench"){bench();return 0;}
 int mutation=std::atoi(argv[1]);return check(7,7,0,0,1,mutation)?0:2;
}
