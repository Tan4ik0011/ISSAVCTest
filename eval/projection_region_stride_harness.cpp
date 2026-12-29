// Supplemental owner-written runtime guard checks, separate from frozen grid.
#include <algorithm>
#include <cmath>
#include <iostream>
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
static int cases=0;
static bool equal(T a,T b){return std::isnan(a)||std::isnan(b)?std::isnan(a)&&std::isnan(b):std::isinf(a)||std::isinf(b)?a==b:std::fabs(double(a)-double(b))<=(sizeof(T)==8?1e-12:1e-6)+(sizeof(T)==8?1e-10:1e-5)*std::fabs(double(a));}
static bool check(int m,int n,int pitch,int first,int view,int alias){
 int prefix=std::abs(pitch)+128,count=prefix+std::abs(pitch)+n+512;
 std::vector<T> a[4],b[4];T*x[4],*y[4];
 for(int k=0;k<4;++k){a[k].resize(count);for(int i=0;i<count;++i)a[k][i]=T(.005*std::sin(i*.17+k));b[k]=a[k];x[k]=a[k].data()+prefix;y[k]=b[k].data()+prefix;}
 if(alias){int ix=0;bool done=false;for(int p=0;p<4&&!done;++p)for(int q=p+1;q<4;++q)for(int shift=0;shift<2;++shift){if(++ix==alias){x[q]=x[p]+shift;y[q]=y[p]+shift;done=true;break;}}}
 int hits=pr_fast_hits()+pr_fallback_hits(),fast=pr_fast_hits();
 pr_original(m,n,pitch,first,view,x);pr_candidate(m,n,pitch,first,view,y);
 if(pr_fast_hits()+pr_fallback_hits()!=hits+1)return false;
#ifdef PR_FORCE_TEST
 if(pr_fast_hits()!=fast)return false;
#endif
 for(int k=0;k<4;++k)for(int i=0;i<count;++i)if(!equal(a[k][i],b[k][i])){std::cerr<<"stride mismatch m="<<m<<" n="<<n<<" pitch="<<pitch<<" first="<<first<<" view="<<view<<" alias="<<alias<<" owner="<<k<<" index="<<i;return false;}
 ++cases;return true;
}
int main(){
 for(int m:{0,1})for(int n:{0,1,9})for(int pitch:{-2,-1,0,1,8})for(int first:{-1,0,n})for(int view:{0,1})for(int alias=0;alias<13;++alias)
  if(!check(m,n,pitch,first,view,alias))return 2;
 for(int pitch:{8192,8193})for(int view:{0,1})for(int alias:{0,1})if(!check(1,9,pitch,0,view,alias))return 2;
 for(int view:{0,1})for(int alias:{0,1})if(!check(1,8193,8193,0,view,alias))return 2;
 std::cout<<"{\"verified\":true,\"cases\":"<<cases<<",\"fast_cases\":"<<pr_fast_hits()<<",\"fallback_cases\":"<<pr_fallback_hits()<<"}";
}
