// Owned experiment harness. Placeholders are filled by the checked Python driver.
#include <immintrin.h>
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <limits>
#include <memory>
#include <vector>

static int production_fast = 0, production_fallback = 0;
// @@SOURCE_KERNELS@@
using Kernel = void(*)(double*, const double*, int, int, int, int, double);
static void scalar(double* a, const double* v, int rows, int lda, int start, int n, double gamma) {
    // @@SCALAR_CALL@@
}
static void production(double* a, const double* v, int rows, int lda, int start, int n, double gamma) {
    // @@PRODUCTION_CALL@@
}

struct Geometry {
    int count, base;
    int left[4], width[4], slot[4];
};
struct Workspace {
    Geometry geometry;
    alignas(32) double leaders[4][8200];
};
static int fast_hits[7] = {}, fallback_hits[7] = {};
static inline void path(int id, bool fast) {
#ifdef EXP_VERIFY
    ++(fast ? fast_hits[id] : fallback_hits[id]);
#endif
}
static inline bool eligible(double* a, const double* v, int rows, int lda, int start, int n) {
    if (!(rows >= 2 && lda > 0 && start >= 0 && start < n && n <= lda && n <= 8192
          && n-start >= 8 && static_cast<long long>(rows)*lda <= 2147483643LL)) return false;
    const auto pa = reinterpret_cast<std::uintptr_t>(a), pv = reinterpret_cast<std::uintptr_t>(v);
    const auto ab = std::uintptr_t(rows)*lda*sizeof(double), vb = std::uintptr_t(n)*sizeof(double);
    return pa <= UINTPTR_MAX-ab && pv <= UINTPTR_MAX-vb && (pa+ab <= pv || pv+vb <= pa);
}
static inline Geometry geometry(const double* a, int rows, int lda, int start, int n) {
    Geometry g{};
    g.base = (reinterpret_cast<std::uintptr_t>(a)%32)/sizeof(double);
    int x=lda, y=4;
    while (y) { const int t=x%y; x=y; y=t; }
    g.count = std::min(rows,4/x);
    for(int t=0;t<g.count;++t) {
        const int left=(g.base+t*(lda%4)+start%4)%4;
        g.slot[left]=t; g.left[t]=left;
        g.width[t]=((left+n-start+3)/4)*4;
    }
    return g;
}
__attribute__((noinline)) static void prepare(Workspace& w, const double* a, const double* v,
                                              int rows,int lda,int start,int n) {
    w.geometry=geometry(a,rows,lda,start,n);
    for(int t=0;t<w.geometry.count;++t) {
        const int left=w.geometry.left[t], width=w.geometry.width[t];
        for(int j=0;j<width;++j)
            w.leaders[t][j]=(j>=left && j<left+n-start)?v[start+j-left]:0.0;
    }
}
static inline __m256d edge_matrix(const double* a,int idx,int begin,int end) {
    alignas(32) double edge[4]={0,0,0,0};
    for(int l=0;l<4;++l) if(idx+l>=begin && idx+l<end) edge[l]=a[idx+l];
    return _mm256_load_pd(edge);
}
static inline __m256d edge_vector(const double* v,int i,int start,int n) {
    alignas(32) double edge[4]={0,0,0,0};
    for(int l=0;l<4;++l) if(i+l>=start && i+l<n) edge[l]=v[i+l];
    return _mm256_load_pd(edge);
}
static inline void scatter(double* a,int idx,int begin,int end,__m256d value) {
    alignas(32) double edge[4]; _mm256_store_pd(edge,value);
    for(int l=0;l<4;++l) if(idx+l>=begin && idx+l<end) a[idx+l]=edge[l];
}
template<bool Leading> static inline __m256d vector_block(const double* v,const double* leader,
                                                         int j,int left,int start,int n) {
    if constexpr(Leading) return _mm256_load_pd(leader+j);
    const int i=start+j-left;
    return i>=start && i+4<=n ? _mm256_loadu_pd(v+i) : edge_vector(v,i,start,n);
}
template<bool Leading> static inline __m256d product(const double* a,const double* v,const double* leader,
                                                    int j,int origin,int left,int begin,int end,int start,int n) {
    const int idx=origin+j;
    __m256d x;
    if(idx>=begin && idx+4<=end) {
        if constexpr(Leading) x=_mm256_load_pd(a+idx);
        else x=_mm256_loadu_pd(a+idx); // Address is aligned by the shared geometry.
    } else x=edge_matrix(a,idx,begin,end);
    return _mm256_mul_pd(x,vector_block<Leading>(v,leader,j,left,start,n));
}
static inline double horizontal(__m256d sum) {
    alignas(32) double lanes[4]; _mm256_store_pd(lanes,sum);
    return (lanes[0]+lanes[1])+(lanes[2]+lanes[3]);
}
template<int K,bool Leading> __attribute__((always_inline)) static inline void controlled(
        double* a,const double* v,int rows,int lda,int start,int n,double gamma,
        const Geometry& g,const Workspace* w) {
    for(int r=0;r<rows;++r) {
        const int begin=r*lda+start,end=r*lda+n;
        const int slot=g.slot[(g.base+(r%4)*(lda%4)+start%4)%4];
        const int left=g.left[slot],width=g.width[slot],origin=begin-left;
        const double* leader=nullptr;
        if constexpr(Leading) leader=w->leaders[slot];
        __m256d s0=_mm256_setzero_pd(),s1=s0,s2=s0,s3=s0;
        int j=0;
        if constexpr(K==4) {
            for(;j+16<=width;j+=16) {
                s0=_mm256_add_pd(s0,product<Leading>(a,v,leader,j,origin,left,begin,end,start,n));
                s1=_mm256_add_pd(s1,product<Leading>(a,v,leader,j+4,origin,left,begin,end,start,n));
                s2=_mm256_add_pd(s2,product<Leading>(a,v,leader,j+8,origin,left,begin,end,start,n));
                s3=_mm256_add_pd(s3,product<Leading>(a,v,leader,j+12,origin,left,begin,end,start,n));
            }
            if(j<width) { s0=_mm256_add_pd(s0,product<Leading>(a,v,leader,j,origin,left,begin,end,start,n)); j+=4; }
            if(j<width) { s1=_mm256_add_pd(s1,product<Leading>(a,v,leader,j,origin,left,begin,end,start,n)); j+=4; }
            if(j<width) { s2=_mm256_add_pd(s2,product<Leading>(a,v,leader,j,origin,left,begin,end,start,n)); }
            s0=_mm256_add_pd(_mm256_add_pd(s0,s1),_mm256_add_pd(s2,s3));
        } else {
            for(;j<width;j+=4) s0=_mm256_add_pd(s0,product<Leading>(a,v,leader,j,origin,left,begin,end,start,n));
        }
        const __m256d scale=_mm256_set1_pd(horizontal(s0)*gamma);
        for(j=0;j<width;j+=4) {
            const int idx=origin+j;
            const __m256d delta=_mm256_mul_pd(scale,vector_block<Leading>(v,leader,j,left,start,n));
            if(idx>=begin && idx+4<=end) {
                if constexpr(Leading) _mm256_store_pd(a+idx,_mm256_sub_pd(_mm256_load_pd(a+idx),delta));
                else _mm256_storeu_pd(a+idx,_mm256_sub_pd(_mm256_loadu_pd(a+idx),delta));
            } else scatter(a,idx,begin,end,_mm256_sub_pd(edge_matrix(a,idx,begin,end),delta));
        }
    }
}
template<int K> __attribute__((always_inline)) static inline void natural(
        double* a,const double* v,int rows,int lda,int start,int n,double gamma) {
    for(int r=0;r<rows;++r) {
        const int base=r*lda;
        __m256d s0=_mm256_setzero_pd(),s1=s0,s2=s0,s3=s0;
        int i=start;
        if constexpr(K==4) {
            for(;i+16<=n;i+=16) {
                s0=_mm256_add_pd(s0,_mm256_mul_pd(_mm256_loadu_pd(a+base+i),_mm256_loadu_pd(v+i)));
                s1=_mm256_add_pd(s1,_mm256_mul_pd(_mm256_loadu_pd(a+base+i+4),_mm256_loadu_pd(v+i+4)));
                s2=_mm256_add_pd(s2,_mm256_mul_pd(_mm256_loadu_pd(a+base+i+8),_mm256_loadu_pd(v+i+8)));
                s3=_mm256_add_pd(s3,_mm256_mul_pd(_mm256_loadu_pd(a+base+i+12),_mm256_loadu_pd(v+i+12)));
            }
            if(i+4<=n) { s0=_mm256_add_pd(s0,_mm256_mul_pd(_mm256_loadu_pd(a+base+i),_mm256_loadu_pd(v+i))); i+=4; }
            if(i+4<=n) { s1=_mm256_add_pd(s1,_mm256_mul_pd(_mm256_loadu_pd(a+base+i),_mm256_loadu_pd(v+i))); i+=4; }
            if(i+4<=n) { s2=_mm256_add_pd(s2,_mm256_mul_pd(_mm256_loadu_pd(a+base+i),_mm256_loadu_pd(v+i))); i+=4; }
            if(i<n) {
                const auto tail=_mm256_mul_pd(edge_matrix(a,base+i,base+start,base+n),edge_vector(v,i,start,n));
                switch(((i-start)/4)%4) {
                    case 0: s0=_mm256_add_pd(s0,tail); break;
                    case 1: s1=_mm256_add_pd(s1,tail); break;
                    case 2: s2=_mm256_add_pd(s2,tail); break;
                    case 3: s3=_mm256_add_pd(s3,tail); break;
                }
            }
            s0=_mm256_add_pd(_mm256_add_pd(s0,s1),_mm256_add_pd(s2,s3));
        } else {
            for(;i+4<=n;i+=4) s0=_mm256_add_pd(s0,_mm256_mul_pd(_mm256_loadu_pd(a+base+i),_mm256_loadu_pd(v+i)));
            if(i<n) s0=_mm256_add_pd(s0,_mm256_mul_pd(edge_matrix(a,base+i,base+start,base+n),edge_vector(v,i,start,n)));
        }
        const auto scale=_mm256_set1_pd(horizontal(s0)*gamma);
        for(i=start;i+4<=n;i+=4) _mm256_storeu_pd(a+base+i,
            _mm256_sub_pd(_mm256_loadu_pd(a+base+i),_mm256_mul_pd(scale,_mm256_loadu_pd(v+i))));
        if(i<n) scatter(a,base+i,base+start,base+n,
            _mm256_sub_pd(edge_matrix(a,base+i,base+start,base+n),_mm256_mul_pd(scale,edge_vector(v,i,start,n))));
    }
}
#define PARAMETERS double* a,const double* v,int rows,int lda,int start,int n,double gamma
#define ARGUMENTS a,v,rows,lda,start,n,gamma
#define FALLBACK(ID) const bool fast=eligible(a,v,rows,lda,start,n); path(ID,fast); if(!fast) { scalar(ARGUMENTS); return; }
extern "C" __attribute__((noinline)) void exp_U1(PARAMETERS) { FALLBACK(1); auto g=geometry(a,rows,lda,start,n); controlled<1,false>(ARGUMENTS,g,nullptr); }
extern "C" __attribute__((noinline)) void exp_U4(PARAMETERS) { FALLBACK(2); auto g=geometry(a,rows,lda,start,n); controlled<4,false>(ARGUMENTS,g,nullptr); }
extern "C" __attribute__((noinline)) void exp_M1(PARAMETERS) { FALLBACK(3); Workspace w; prepare(w,a,v,rows,lda,start,n); controlled<1,true>(ARGUMENTS,w.geometry,&w); }
extern "C" __attribute__((noinline)) void exp_M4(PARAMETERS) { FALLBACK(4); Workspace w; prepare(w,a,v,rows,lda,start,n); controlled<4,true>(ARGUMENTS,w.geometry,&w); }
extern "C" __attribute__((noinline)) void exp_N1(PARAMETERS) { FALLBACK(5); natural<1>(ARGUMENTS); }
extern "C" __attribute__((noinline)) void exp_N4(PARAMETERS) { FALLBACK(6); natural<4>(ARGUMENTS); }
static const std::array<Kernel,8> kernels={scalar,exp_U1,exp_U4,exp_M1,exp_M4,exp_N1,exp_N4,production};
static const char* names[]={"scalar","U1","U4","M1","M4","N1","N4","production"};
struct Buffer {
    std::unique_ptr<double,decltype(&std::free)> data{nullptr,&std::free};
    std::size_t size;
    explicit Buffer(std::size_t count):size(std::max(std::size_t(1),count)) {
        void* p=nullptr;
        if(posix_memalign(&p,32,size*sizeof(double))) throw std::bad_alloc();
        data.reset(static_cast<double*>(p));
    }
    double* get() const { return data.get(); }
};
static double value(int i,int profile) {
    if(profile==0) return double((i*17%113)-56)/64.0;
    if(profile==1) return std::sin(double(i)*1.31)*0.37;
    if(profile==2) return (i%2?-1.0:1.0)*(1.0+(i%7)*1e-9);
    switch(i%11) {
        case 0: return -0.0; case 1: return std::numeric_limits<double>::denorm_min();
        case 2: return std::numeric_limits<double>::infinity();
        case 3: return -std::numeric_limits<double>::infinity();
        case 4: return std::numeric_limits<double>::quiet_NaN();
        default: return double(i%17)/16.0;
    }
}
static bool close(double ref,double got) {
    if(std::isnan(ref)||std::isnan(got)) return std::isnan(ref)&&std::isnan(got);
    if(std::isinf(ref)||std::isinf(got)) return ref==got;
    return std::fabs(ref-got)<=1e-12+1e-10*std::fabs(ref);
}
static bool bits(double a,double b) {
    if(std::isnan(a)||std::isnan(b)) return std::isnan(a)&&std::isnan(b);
    return std::memcmp(&a,&b,sizeof(double))==0;
}
struct Case { int rows,n,pad,start,ao,vo; };
static std::vector<Case> benchmark_cases() {
    std::vector<Case> result;
    const std::vector<int> ns=@@QUICK@@?std::vector<int>{64,256}:std::vector<int>{64,256,1024};
    const std::vector<int> rs=@@QUICK@@?std::vector<int>{2,64}:std::vector<int>{2,8,64};
    const std::vector<int> pads=@@QUICK@@?std::vector<int>{0,1}:std::vector<int>{0,1,2,3};
    const std::vector<int> starts=@@QUICK@@?std::vector<int>{1}:std::vector<int>{0,1};
    const std::vector<std::pair<int,int>> offsets=@@QUICK@@?
        std::vector<std::pair<int,int>>{{0,0},{1,1}}:
        std::vector<std::pair<int,int>>{{0,0},{0,1},{1,0},{1,1},{2,2},{3,3}};
    for(int n:ns) for(int rows:rs) for(int pad:pads) for(int start:starts) for(auto off:offsets)
        result.push_back({rows,n,pad,start,off.first,off.second});
    return result;
}
static int cases=0,fast_cases=0,fallback_cases=0,pair_checks=0,production_checks=0,reused_checks=0;
static double max_diff[8]={};
static bool check(Case c,int profile=1,double gamma=std::numeric_limits<double>::quiet_NaN(),int alias=0) {
    const int lda=std::max(1,c.n)+c.pad;
    const int span=c.rows?std::max(c.rows*lda,(c.rows-1)*lda+c.n):0;
    const int count=std::max(span,c.n+2)+c.ao;
    if(std::isnan(gamma)) gamma=0.13/std::max(1,c.n);
    std::vector<Buffer> outputs,vectors; outputs.reserve(8); vectors.reserve(8);
    for(int k=0;k<8;++k) {
        outputs.emplace_back(count); vectors.emplace_back(c.n+c.vo);
        for(int j=0;j<count;++j) outputs.back().get()[j]=value(j,profile);
        for(std::size_t j=0;j<vectors.back().size;++j) vectors.back().get()[j]=value(int(j)+71,profile);
    }
    bool fast=false;
    for(int k=0;k<8;++k) {
        double* a=outputs[k].get()+c.ao;
        const double* v=alias?a+(alias==2?1:alias==3?-1:0):vectors[k].get()+c.vo;
        fast=eligible(a,v,c.rows,lda,c.start,c.n);
        const int before=k<7?fast_hits[k]+fallback_hits[k]:production_fast+production_fallback;
        kernels[k](a,v,c.rows,lda,c.start,c.n,gamma);
        if(k>0) {
            const int after=k<7?fast_hits[k]+fallback_hits[k]:production_fast+production_fallback;
            if(after!=before+1) { std::cerr<<"missing path instrumentation "<<names[k]; return false; }
        }
        for(int j=0;j<count;++j) {
            const int rel=j-c.ao;
            bool active=false;
            if(rel>=0) for(int r=0;r<c.rows;++r) if(rel>=r*lda+c.start && rel<r*lda+c.n) { active=true; break; }
            const double ref=outputs[0].get()[j],got=outputs[k].get()[j];
            const bool ok=active?close(ref,got):std::memcmp(outputs[0].get()+j,outputs[k].get()+j,sizeof(double))==0;
            if(!ok) {
                std::cerr<<"numeric/guard mismatch "<<names[k]<<" rows="<<c.rows<<" n="<<c.n<<" pad="<<c.pad
                         <<" start="<<c.start<<" ao="<<c.ao<<" vo="<<c.vo<<" profile="<<profile
                         <<" gamma="<<gamma<<" alias="<<alias<<" index="<<j<<" ref="<<ref<<" got="<<got;
                return false;
            }
            if(std::isfinite(ref)&&std::isfinite(got)) max_diff[k]=std::max(max_diff[k],std::fabs(ref-got));
        }
        for(std::size_t j=0;j<vectors[k].size;++j) {
            const double expected=value(int(j)+71,profile);
            if(std::memcmp(&expected,vectors[k].get()+j,sizeof(double))) { std::cerr<<"vector modified"; return false; }
        }
    }
    for(int j=0;j<count;++j) {
        if(!bits(outputs[1].get()[j],outputs[3].get()[j]) || !bits(outputs[2].get()[j],outputs[4].get()[j])) {
            std::cerr<<"controlled reduction differs"; return false;
        }
        if(!bits(outputs[3].get()[j],outputs[7].get()[j])) { std::cerr<<"M1 differs from production"; return false; }
    }
    if(fast) {
        Buffer reused(count);
        Workspace cached;
        const double* v=vectors[0].get()+c.vo;
        prepare(cached,reused.get()+c.ao,v,c.rows,lda,c.start,c.n);
        for(int k:{3,4}) {
            for(int j=0;j<count;++j) reused.get()[j]=value(j,profile);
            if(k==3) controlled<1,true>(reused.get()+c.ao,v,c.rows,lda,c.start,c.n,gamma,cached.geometry,&cached);
            else controlled<4,true>(reused.get()+c.ao,v,c.rows,lda,c.start,c.n,gamma,cached.geometry,&cached);
            for(int j=0;j<count;++j) if(!bits(reused.get()[j],outputs[k].get()[j])) {
                std::cerr<<"prepared workspace differs "<<names[k]; return false;
            }
            ++reused_checks;
        }
    }
    ++cases; pair_checks+=2; ++production_checks;
    fast?++fast_cases:++fallback_cases;
    return true;
}
static bool verify() {
    for(int n:{0,1,3,7,8,9,15,16,17,31,33,64,127}) for(int rows:{0,1,2,5})
      for(int pad:{0,1,2,3}) for(int start:{0,1,n}) for(int ao:{0,1,2,3}) for(int vo:{0,1,2,3})
       for(int profile:{0,1}) if(!check({rows,n,pad,start,ao,vo},profile)) return false;
    for(int n:{8,17,127,257,1024}) for(int pad:{0,1,2,3}) for(int start:{0,1})
      for(int ao:{0,1,2,3}) for(int vo:{0,1,2,3}) for(int profile:{0,1,2})
       for(double gamma:{0.0,-1.0,1.0,1e-6}) if(!check({3,n,pad,start,ao,vo},profile,gamma)) return false;
    for(int n:{8,9,17,33}) for(int pad:{0,1,2,3}) for(int ao:{0,1,2,3}) for(int vo:{0,1,2,3})
      for(int start:{0,1}) if(!check({3,n,pad,start,ao,vo},3)) return false;
    for(int n:{8,17,65}) for(int alias:{1,2,3}) for(int profile:{0,1,3})
      if(!check({3,n,3,1,1,0},profile,0.13/n,alias)) return false;
    for(int n:{8192,8193}) for(int ao:{0,1,2,3}) for(int vo:{0,1,2,3})
      if(!check({2,n,1,1,ao,vo})) return false;
    if(!check({3,9,-1,0,1,0})) return false;
    for(auto c:benchmark_cases()) if(!check(c)) return false;
    for(int k=1;k<7;++k) if(fast_hits[k]!=fast_cases || fallback_hits[k]!=fallback_cases) {
        std::cerr<<"fast/fallback counts differ "<<names[k]; return false;
    }
    if(production_fast!=fast_cases || production_fallback!=fallback_cases) return false;
    std::cout<<"{\"verified\":true,\"cases\":"<<cases<<",\"fast_cases\":"<<fast_cases
             <<",\"fallback_cases\":"<<fallback_cases<<",\"controlled_pair_checks\":"<<pair_checks
             <<",\"production_checks\":"<<production_checks<<",\"reused_checks\":"<<reused_checks<<",\"max_abs_diff\":{";
    for(int k=1;k<8;++k) { if(k>1) std::cout<<","; std::cout<<"\""<<names[k]<<"\":"<<max_diff[k]; }
    std::cout<<"}}"; return true;
}
static volatile double sink=0;
static const char* channels[]={"scalar","U1","U4","M1","M4","N1","N4","prepare","M1_reused","M4_reused","production"};
static constexpr int CHANNEL_COUNT=11;
static double timed(int channel,const Buffer& input,Buffer& work,const Buffer& v,const Case& c,
                    Workspace& cached,Workspace& scratch,int iterations) {
    const int lda=c.n+c.pad; double total=0;
    for(int it=0;it<iterations;++it) {
        std::copy(input.get(),input.get()+input.size,work.get());
        asm volatile("" : : "g"(work.get()), "g"(&scratch) : "memory");
        auto t0=std::chrono::steady_clock::now();
        if(channel<7) kernels[channel](work.get()+c.ao,v.get()+c.vo,c.rows,lda,c.start,c.n,0.13/c.n);
        else if(channel==7) prepare(scratch,work.get()+c.ao,v.get()+c.vo,c.rows,lda,c.start,c.n);
        else if(channel==8) controlled<1,true>(work.get()+c.ao,v.get()+c.vo,c.rows,lda,c.start,c.n,0.13/c.n,cached.geometry,&cached);
        else if(channel==9) controlled<4,true>(work.get()+c.ao,v.get()+c.vo,c.rows,lda,c.start,c.n,0.13/c.n,cached.geometry,&cached);
        else production(work.get()+c.ao,v.get()+c.vo,c.rows,lda,c.start,c.n,0.13/c.n);
        // Escape all result storage, including the prepared workspace. This also
        // keeps inlined compute-only stores inside the measured interval.
        asm volatile("" : : "g"(work.get()), "g"(&scratch) : "memory");
        auto t1=std::chrono::steady_clock::now();
        total+=std::chrono::duration<double,std::micro>(t1-t0).count();
        sink+=channel==7?scratch.leaders[0][scratch.geometry.left[0]]:work.get()[c.ao+c.start];
    }
    return total/iterations;
}
static void addresses(const Case& c,const double* a,const double* v) {
    const int lda=c.n+c.pad; auto g=geometry(a,c.rows,lda,c.start,c.n);
    int blocks=0,uv=0,nblocks=0,na=0,nv=0;
    for(int r=0;r<c.rows;++r) {
        const int s=(g.base+(r%4)*(lda%4)+c.start%4)%4;
        const int width=g.width[g.slot[s]];
        for(int j=0;j<width;j+=4) if(j>=s && j+4<=s+c.n-c.start) {
            ++blocks;
            if(reinterpret_cast<std::uintptr_t>(v+c.start+j-s)%32) ++uv;
        }
        for(int i=c.start;i+4<=c.n;i+=4) {
            ++nblocks;
            if(reinterpret_cast<std::uintptr_t>(a+r*lda+i)%32) ++na;
            if(reinterpret_cast<std::uintptr_t>(v+i)%32) ++nv;
        }
    }
    std::cout<<"\"addresses\":{\"matrix_base_mod32\":"<<reinterpret_cast<std::uintptr_t>(a)%32
             <<",\"vector_base_mod32\":"<<reinterpret_cast<std::uintptr_t>(v)%32
             <<",\"controlled_full_blocks\":"<<blocks<<",\"U_matrix_unaligned_blocks\":0"
             <<",\"U_vector_unaligned_blocks\":"<<uv<<",\"natural_full_blocks\":"<<nblocks
             <<",\"N_matrix_unaligned_blocks\":"<<na<<",\"N_vector_unaligned_blocks\":"<<nv<<"}";
}
static void bench() {
    std::cout<<"["; bool comma=false;
    for(auto c:benchmark_cases()) {
        const int lda=c.n+c.pad;
        Buffer input(c.rows*lda+c.ao),work(input.size),v(c.n+c.vo);
        for(std::size_t j=0;j<input.size;++j) input.get()[j]=value(int(j),1);
        for(std::size_t j=0;j<v.size;++j) v.get()[j]=value(int(j)+71,1);
        Workspace cached,scratch;
        prepare(cached,work.get()+c.ao,v.get()+c.vo,c.rows,lda,c.start,c.n);
        for(int w=0;w<3;++w) for(int k=0;k<CHANNEL_COUNT;++k) timed(k,input,work,v,c,cached,scratch,2);
        const double pilot=timed(3,input,work,v,c,cached,scratch,2);
        const int iterations=std::min(64,std::max(2,int(std::ceil(100.0/std::max(0.01,pilot)))));
        std::array<std::vector<double>,CHANNEL_COUNT> samples;
        for(int sample=0;sample<@@SAMPLES@@;++sample) {
            double times[CHANNEL_COUNT]={};
            for(int pass=0;pass<2;++pass) for(int pos=0;pos<CHANNEL_COUNT;++pos) {
                const int k=(sample+(pass?CHANNEL_COUNT-1-pos:pos))%CHANNEL_COUNT;
                times[k]+=timed(k,input,work,v,c,cached,scratch,iterations)/2;
            }
            for(int k=0;k<CHANNEL_COUNT;++k) samples[k].push_back(times[k]);
        }
        if(comma) std::cout<<","; comma=true;
        std::cout<<"{\"rows\":"<<c.rows<<",\"n\":"<<c.n<<",\"lda\":"<<lda<<",\"start\":"<<c.start
                 <<",\"matrix_offset\":"<<c.ao<<",\"vector_offset\":"<<c.vo<<",\"iterations\":"<<iterations<<",";
        addresses(c,work.get()+c.ao,v.get()+c.vo);
        std::cout<<",\"samples_us\":{";
        for(int k=0;k<CHANNEL_COUNT;++k) {
            if(k) std::cout<<","; std::cout<<"\""<<channels[k]<<"\":[";
            for(std::size_t j=0;j<samples[k].size();++j) { if(j) std::cout<<","; std::cout<<samples[k][j]; }
            std::cout<<"]";
        }
        std::cout<<"}}";
    }
    std::cout<<"]";
}
int main(int argc,char**) {
    if(!__builtin_cpu_supports("avx2")) { std::cerr<<"AVX2 required"; return 3; }
    std::cout<<std::setprecision(17);
    if(argc==1) return verify()?0:2;
    bench(); return 0;
}
