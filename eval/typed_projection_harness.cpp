#include <algorithm>
#include <cmath>
#include <cstring>
#include <iostream>
#include <vector>
#ifdef GS_FLOAT
using T=float;
#else
using T=double;
#endif
extern "C" void typed_original(int,int,int,int,double,double,T**);
extern "C" void typed_candidate(int,int,int,int,double,double,T**);
extern "C" int typed_fast();
extern "C" int typed_fallback();
static bool equal(T a,T b){if(std::isnan(a)||std::isnan(b))return std::isnan(a)&&std::isnan(b);if(std::isinf(a)||std::isinf(b))return a==b;return std::fabs(double(a)-double(b))<=(sizeof(T)==8?1e-12:1e-6)+(sizeof(T)==8?1e-10:1e-5)*std::fabs(double(a));}
int main(){
 int count=(M+4)*(N+POLYBENCH_PADDING_FACTOR)+N+128,cases=0,empty=0,zero=0,both=0;
 std::vector<T> initial[4];for(int k=0;k<4;++k){initial[k].resize(count);for(int i=0;i<count;++i)initial[k][i]=T(k==2?7.5:k==3?-3.25:.02*std::sin(i*.17+k));}
 const double profiles[][2]={{2.5,.5},{-0.,-2.},{.1,3.141592653589793},{2.5,INFINITY},{2.5,NAN},{16777217.,1.00000006}};
 for(int m:{0,1,5,M})for(int n:{0,1,3,4,5,7,8,9,N})for(int first:{0,std::min(2,n),n,n+1})for(int off:{0,3})for(auto &profile:profiles)for(int alias=0;alias<13;++alias){
  std::vector<T> a[4],b[4];T*x[4],*y[4];for(int k=0;k<4;++k){a[k]=initial[k];b[k]=initial[k];x[k]=a[k].data()+64+off;y[k]=b[k].data()+64+off;}
  if(alias){int ix=0;bool done=false;for(int p=0;p<4&&!done;++p)for(int q=p+1;q<4;++q)for(int shift=0;shift<2;++shift){if(++ix==alias){x[q]=x[p]+shift;y[q]=y[p]+shift;done=true;break;}}}
  int hits=typed_fast()+typed_fallback(),oldfast=typed_fast();
  typed_original(m,n,N+POLYBENCH_PADDING_FACTOR,first,profile[0],profile[1],x);
  typed_candidate(m,n,N+POLYBENCH_PADDING_FACTOR,first,profile[0],profile[1],y);
  if(typed_fast()+typed_fallback()!=hits+1){std::cerr<<"counters";return 2;}
#ifdef PR_FORCE_TEST
  if(typed_fast()!=oldfast){std::cerr<<"forced path";return 2;}
#endif
  for(int k=0;k<4;++k)for(int index=0;index<count;++index)if(!equal(a[k][index],b[k][index])){std::cerr<<"typed mismatch m="<<m<<" n="<<n<<" first="<<first<<" seed="<<profile[0]<<" tau="<<profile[1]<<" alias="<<alias<<" owner="<<k<<" index="<<index<<" original="<<a[k][index]<<" candidate="<<b[k][index];return 2;}
  if(first>=n)for(int k=0;k<4;++k)if(std::memcmp(a[k].data(),b[k].data(),count*sizeof(T))){std::cerr<<"empty columns bitwise observable mismatch";return 2;}
  ++cases;if(first>=n)++empty;if(!m)++zero;if(!m&&first>=n)++both;
 }
 std::cout<<"{\"verified\":true,\"cases\":"<<cases<<",\"empty_columns\":"<<empty<<",\"zero_dot\":"<<zero<<",\"both_empty\":"<<both<<",\"fast_cases\":"<<typed_fast()<<",\"fallback_cases\":"<<typed_fallback()<<"}";
}
