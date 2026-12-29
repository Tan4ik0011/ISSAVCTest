// Owned complete procedure, with independent whole-call and phase timings.
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <limits>
#include <vector>
#include <immintrin.h>
using T=@@TYPE@@;
using Vec=@@VEC@@;
constexpr int width=@@WIDTH@@;
constexpr double quality_cap=@@QUALITY_CAP@@;
constexpr double stability_threshold=30.0;
@@KERNELS@@
using Kernel=void(*)(T*,const T*,int,int,int,int,T);
const Kernel kernels[]={hh_original,hh_N1,hh_N4,hh_MVV};
const char* names[]={"original","N1","N4","MVV","left_SIMD","SIMD_N1","SIMD_N4","SIMD_MVV"};
const char* phase_names[]={"initialization","reflector","left","right","q","cleanup"};
struct Phases { std::array<double,6> us{}; };
struct Metrics { double residual=0,orthogonality=0,hessenberg=0,before_cleanup=0; };
static volatile double sink=0;
static void observe(T* a,T* q) { asm volatile("" : : "g"(a),"g"(q) : "memory"); }

extern "C" __attribute__((noinline)) void hh_left_simd(T* a,const T* v,int n,int lda,int k,int start) {
    int j=k;
    for(;j+width<=n;j+=width) {
        Vec sum=@@ZERO@@();
        for(int i=start;i<n;++i) sum=@@ADD@@(sum,@@MUL@@(@@BROADCAST@@(v[i]),@@LOAD@@(a+i*lda+j)));
        for(int i=start;i<n;++i) @@STORE@@(a+i*lda+j,@@SUB@@(@@LOAD@@(a+i*lda+j),@@MUL@@(@@BROADCAST@@(T(2)*v[i]),sum)));
    }
    for(;j<n;++j) {
        T sum=0;
        for(int i=start;i<n;++i)sum+=v[i]*a[i*lda+j];
        for(int i=start;i<n;++i)a[i*lda+j]-=T(2)*v[i]*sum;
    }
}
static void left_scalar(T* a,const T* v,int n,int lda,int k,int start) {
    for(int j=k;j<n;++j) {
        T sum=0;
        for(int i=start;i<n;++i)sum+=v[i]*a[i*lda+j];
        for(int i=start;i<n;++i)a[i*lda+j]-=T(2)*v[i]*sum;
    }
}
template<bool Profile,class F> static void phase(Phases* phases,int index,T* a,T* q,F action) {
    if constexpr(Profile) {
        observe(a,q);auto t0=std::chrono::steady_clock::now();
        action();observe(a,q);auto t1=std::chrono::steady_clock::now();
        phases->us[index]+=std::chrono::duration<double,std::micro>(t1-t0).count();
    } else action();
}
template<bool Profile> __attribute__((noinline)) static double reduce(T* a,T* q,int n,int lda,int variant,Phases* phases=nullptr) {
    std::vector<T> v;
    phase<Profile>(phases,0,a,q,[&] {
        v.resize(n);
        for(int i=0;i<n;++i)for(int j=0;j<n;++j)q[i*lda+j]=i==j?T(1):T(0);
    });
    double eliminated=0;
    for(int k=0;k+2<n;++k) {
        const int start=k+1;
        bool active=false;
        phase<Profile>(phases,1,a,q,[&] {
            std::fill(v.begin(),v.end(),T(0));
            T scale=0;
            for(int i=start;i<n;++i)scale=std::max(scale,std::fabs(a[i*lda+k]));
            if(scale==0)return;
            T norm=0;
            for(int i=start;i<n;++i) { v[i]=a[i*lda+k]/scale;norm+=v[i]*v[i]; }
            v[start]+=std::copysign(std::sqrt(norm),v[start]);
            norm=0;
            for(int i=start;i<n;++i)norm+=v[i]*v[i];
            norm=std::sqrt(norm);
            for(int i=start;i<n;++i)v[i]/=norm;
            active=true;
        });
        if(!active)continue;
        phase<Profile>(phases,2,a,q,[&] {
            if(variant>=4)hh_left_simd(a,v.data(),n,lda,k,start);
            else left_scalar(a,v.data(),n,lda,k,start);
        });
        phase<Profile>(phases,3,a,q,[&] { kernels[variant%4](a,v.data(),n,lda,start,n,T(2)); });
        phase<Profile>(phases,4,a,q,[&] { kernels[variant%4](q,v.data(),n,lda,start,n,T(2)); });
        phase<Profile>(phases,5,a,q,[&] {
            for(int i=k+2;i<n;++i) { eliminated=std::max(eliminated,double(std::fabs(a[i*lda+k])));a[i*lda+k]=0; }
        });
    }
    return eliminated;
}
static std::vector<T> input(int n,int lda,int offset,int profile) {
    std::vector<T> a(n*lda+offset+16,T(9.25));
    for(int i=0;i<n;++i)for(int j=0;j<n;++j) {
        T x=T((i*131+j*17+(i*j%13)*7)%101-50)/T(64);
        if(profile==1)x=i<=j?x:T(0);
        if(profile==2)x*=T(@@LARGE@@);
        if(profile==3)x*=T(@@SMALL@@);
        if(profile==4)x=T((i+j)%2?-1:1)*(T(1)+T((i*7+j*3)%11)*T(@@PERTURBATION@@));
        if(profile==5)x=0;
        a[offset+i*lda+j]=x;
    }
    return a;
}
static Metrics quality(const std::vector<T>& original,const T* h,const T* q,int n,int lda,int offset,double eliminated) {
    long double a2=0,r2=0,q2=0,h2=0;
    for(int i=0;i<n;++i)for(int j=0;j<n;++j) {
        long double aq=0,qh=0,qtq=0;
        for(int k=0;k<n;++k) {
            aq+=(long double)original[offset+i*lda+k]*q[k*lda+j];
            qh+=(long double)q[i*lda+k]*h[k*lda+j];
            qtq+=(long double)q[k*lda+i]*q[k*lda+j];
        }
        long double x=original[offset+i*lda+j];a2+=x*x;
        r2+=(aq-qh)*(aq-qh);
        qtq-=i==j?1:0;q2+=qtq*qtq;
        if(i>j+1)h2+=(long double)h[i*lda+j]*h[i*lda+j];
    }
    const long double norm=std::max(std::sqrt(a2),1e-300L);
    return {(double)(std::sqrt(r2)/norm),(double)(std::sqrt(q2)/n),(double)(std::sqrt(h2)/norm),(double)(eliminated/norm)};
}
static bool valid(Metrics m,int n) {
    const double eps=std::numeric_limits<T>::epsilon();
    return std::isfinite(m.residual)&&std::isfinite(m.orthogonality)&&std::isfinite(m.hessenberg)&&std::isfinite(m.before_cleanup)
        &&m.residual<=std::min(quality_cap,stability_threshold*n*eps)
        &&m.orthogonality<=std::min(quality_cap,stability_threshold*eps)
        &&m.hessenberg<=std::min(quality_cap,stability_threshold*n*eps)
        &&m.before_cleanup<=std::min(quality_cap,stability_threshold*eps);
}
static bool guards(const std::vector<T>& original,const std::vector<T>& h,const std::vector<T>& q,int n,int lda,int offset) {
    const T guard=T(9.25);
    for(std::size_t p=0;p<h.size();++p) {
        int rel=int(p)-offset;
        bool active=rel>=0&&rel<n*lda&&rel%lda<n;
        if(active) { if(!std::isfinite(h[p])||!std::isfinite(q[p]))return false; }
        else if(std::memcmp(original.data()+p,h.data()+p,sizeof(T))||std::memcmp(&guard,q.data()+p,sizeof(T)))return false;
    }
    return true;
}
static bool verify() {
    std::array<Metrics,8> maxima{};
    std::array<double,8> scaled_residual{},scaled_orthogonality{},reference_h_difference{},reference_q_difference{};
    int cases=0;
    for(int n:{2,3,7,16,32,64,128,192})for(int pad:{0,1})for(int offset:{0,1})for(int profile:{0,1,2,3,4,5}) {
        int lda=n+pad;auto original=input(n,lda,offset,profile);
        std::vector<T> reference,reference_q;
        for(int variant=0;variant<8;++variant) {
            auto h=original;std::vector<T> q(h.size(),T(9.25));
            double eliminated=reduce<false>(h.data()+offset,q.data()+offset,n,lda,variant);
            auto m=quality(original,h.data()+offset,q.data()+offset,n,lda,offset,eliminated);
            if(!valid(m,n)||!guards(original,h,q,n,lda,offset)) {
                std::cerr<<"invariant failure "<<names[variant]<<" n="<<n<<" profile="<<profile<<" residual="<<m.residual<<" orthogonality="<<m.orthogonality<<" before_cleanup="<<m.before_cleanup;
                return false;
            }
            auto& mm=maxima[variant];
            mm.residual=std::max(mm.residual,m.residual);mm.orthogonality=std::max(mm.orthogonality,m.orthogonality);
            mm.hessenberg=std::max(mm.hessenberg,m.hessenberg);mm.before_cleanup=std::max(mm.before_cleanup,m.before_cleanup);
            scaled_residual[variant]=std::max(scaled_residual[variant],m.residual/(n*std::numeric_limits<T>::epsilon()));
            scaled_orthogonality[variant]=std::max(scaled_orthogonality[variant],m.orthogonality/std::numeric_limits<T>::epsilon());
            if(variant==0) { reference=h;reference_q=q; }
            long double a2=0,hd2=0,qd2=0;
            for(int i=0;i<n;++i)for(int j=0;j<n;++j) {
                int p=offset+i*lda+j;
                long double x=original[p],dh=(long double)reference[p]-h[p],dq=(long double)reference_q[p]-q[p];
                a2+=x*x;hd2+=dh*dh;qd2+=dq*dq;
            }
            reference_h_difference[variant]=std::max(reference_h_difference[variant],double(std::sqrt(hd2)/std::max(std::sqrt(a2),1e-300L)));
            reference_q_difference[variant]=std::max(reference_q_difference[variant],double(std::sqrt(qd2)/std::sqrt((long double)n)));
            // The explicit SIMD left update keeps each column's scalar reduction order.
            if(variant==4&&(std::memcmp(reference.data(),h.data(),h.size()*sizeof(T))||std::memcmp(reference_q.data(),q.data(),q.size()*sizeof(T)))) {
                std::cerr<<"scalar/SIMD left mismatch n="<<n<<" profile="<<profile;return false;
            }
        }
        ++cases;
    }
    std::cout<<"{\"verified\":true,\"cases_per_variant\":"<<cases<<",\"left_bitwise_checks\":"<<cases<<",\"variants\":{";
    for(int k=0;k<8;++k) {
        if(k)std::cout<<",";auto m=maxima[k];
        std::cout<<"\""<<names[k]<<"\":{\"residual\":"<<m.residual<<",\"orthogonality\":"<<m.orthogonality
            <<",\"hessenberg\":"<<m.hessenberg<<",\"before_cleanup\":"<<m.before_cleanup
            <<",\"scaled_residual\":"<<scaled_residual[k]<<",\"scaled_orthogonality\":"<<scaled_orthogonality[k]
            <<",\"reference_h_difference\":"<<reference_h_difference[k]<<",\"reference_q_difference\":"<<reference_q_difference[k]<<"}";
    }
    std::cout<<"}}";return true;
}
static double timed(int variant,const std::vector<T>& original,std::vector<T>& h,std::vector<T>& q,int n,int lda,int offset) {
    std::copy(original.begin(),original.end(),h.begin());observe(h.data(),q.data());
    auto t0=std::chrono::steady_clock::now();
    reduce<false>(h.data()+offset,q.data()+offset,n,lda,variant);
    observe(h.data(),q.data());auto t1=std::chrono::steady_clock::now();sink+=h[offset]+q[offset];
    return std::chrono::duration<double,std::micro>(t1-t0).count();
}
static void bench() {
    std::cout<<"[";bool comma=false;
    for(int n:{32,64,128,192})for(int pad:{0,1})for(int offset:{0,1}) {
        int lda=n+pad;auto original=input(n,lda,offset,0);auto h=original;std::vector<T> q(h.size(),T(9.25));
        for(int warmup=0;warmup<3;++warmup)for(int k=0;k<8;++k)timed(k,original,h,q,n,lda,offset);
        std::array<std::vector<double>,8> samples;
        for(int sample=0;sample<@@SAMPLES@@;++sample) {
            double times[8]={};
            for(int pass=0;pass<2;++pass)for(int position=0;position<8;++position) {
                int k=(sample+(pass?7-position:position))%8;times[k]+=timed(k,original,h,q,n,lda,offset)/2;
            }
            for(int k=0;k<8;++k)samples[k].push_back(times[k]);
        }
        if(comma)std::cout<<",";comma=true;
        std::cout<<"{\"n\":"<<n<<",\"lda\":"<<lda<<",\"offset\":"<<offset<<",\"samples_us\":{";
        for(int k=0;k<8;++k) {
            if(k)std::cout<<",";std::cout<<"\""<<names[k]<<"\":[";
            for(std::size_t j=0;j<samples[k].size();++j) { if(j)std::cout<<",";std::cout<<samples[k][j]; }
            std::cout<<"]";
        }
        std::cout<<"}}";
    }
    std::cout<<"]";
}
static void profile() {
    std::cout<<"[";bool comma=false;
    for(int n:{32,64,128,192})for(int pad:{0,1})for(int offset:{0,1}) {
        int lda=n+pad;auto original=input(n,lda,offset,0);auto h=original;std::vector<T> q(h.size(),T(9.25));
        for(int variant=0;variant<8;++variant) {
            std::array<std::vector<double>,6> samples;
            for(int sample=0;sample<9;++sample) {
                std::copy(original.begin(),original.end(),h.begin());
                Phases phases;double eliminated=reduce<true>(h.data()+offset,q.data()+offset,n,lda,variant,&phases);
                if(sample==0&&(!valid(quality(original,h.data()+offset,q.data()+offset,n,lda,offset,eliminated),n)||!guards(original,h,q,n,lda,offset)))std::exit(2);
                observe(h.data(),q.data());sink+=h[offset]+q[offset];
                for(int p=0;p<6;++p)samples[p].push_back(phases.us[p]);
            }
            if(comma)std::cout<<",";comma=true;
            std::cout<<"{\"n\":"<<n<<",\"lda\":"<<lda<<",\"offset\":"<<offset<<",\"variant\":\""<<names[variant]<<"\",\"phase_samples_us\":{";
            for(int p=0;p<6;++p) {
                if(p)std::cout<<",";std::cout<<"\""<<phase_names[p]<<"\":[";
                for(std::size_t j=0;j<samples[p].size();++j) { if(j)std::cout<<",";std::cout<<samples[p][j]; }
                std::cout<<"]";
            }
            std::cout<<"}}";
        }
    }
    std::cout<<"]";
}
int main(int argc,char** argv) {
    if(!__builtin_cpu_supports("avx2"))return 3;
    std::cout<<std::setprecision(17);
    if(argc==1)return verify()?0:2;
    if(std::strcmp(argv[1],"profile")==0)profile();else bench();
    return 0;
}
