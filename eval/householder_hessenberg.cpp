// Owned complete unblocked Hessenberg reduction, A -> Q^T A Q.
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <vector>
@@KERNELS@@
using Kernel=void(*)(double*,const double*,int,int,int,int,double);
static const Kernel kernels[]={hh_original,hh_N1,hh_N4,hh_MVV};
static const char* names[]={"original","N1","N4","MVV"};
struct Metrics { double residual=0,orthogonality=0,hessenberg=0,elimination=0; };
static double reduce(double* a,double* q,int n,int lda,Kernel right) {
    std::fill(q,q+n*lda,0.0);
    for(int i=0;i<n;++i)q[i*lda+i]=1;
    std::vector<double> v(n);
    double eliminated=0;
    for(int k=0;k+2<n;++k) {
        const int start=k+1;
        std::fill(v.begin(),v.end(),0.0);
        double scale=0;
        for(int i=start;i<n;++i)scale=std::max(scale,std::fabs(a[i*lda+k]));
        if(scale==0)continue;
        double norm=0;
        for(int i=start;i<n;++i) { v[i]=a[i*lda+k]/scale; norm+=v[i]*v[i]; }
        v[start]+=std::copysign(std::sqrt(norm),v[start]);
        norm=0;
        for(int i=start;i<n;++i)norm+=v[i]*v[i];
        norm=std::sqrt(norm);
        for(int i=start;i<n;++i)v[i]/=norm;
        // Left multiplication is the same scalar implementation in all variants.
        for(int j=k;j<n;++j) {
            double sum=0;
            for(int i=start;i<n;++i)sum+=v[i]*a[i*lda+j];
            for(int i=start;i<n;++i)a[i*lda+j]-=2*v[i]*sum;
        }
        // Both right multiplication and accumulation of Q use the checked row kernel.
        right(a,v.data(),n,lda,start,n,2.0);
        right(q,v.data(),n,lda,start,n,2.0);
        // Record errors before structural cleanup; zeros alone are not evidence.
        for(int i=k+2;i<n;++i) { eliminated=std::max(eliminated,std::fabs(a[i*lda+k])); a[i*lda+k]=0; }
    }
    return eliminated;
}
static std::vector<double> input(int n,int lda,int offset,int profile) {
    std::vector<double> a(n*lda+offset+16,0);
    for(int i=0;i<n;++i)for(int j=0;j<n;++j) {
        double x=double((i*131+j*17+(i*j%13)*7)%101-50)/64;
        if(profile==1)x=i<=j?x:0; // already Hessenberg: tests zero reflectors
        if(profile==2)x*=1e100;
        if(profile==3)x*=1e-100;
        if(profile==4)x=((i+j)%2?-1.0:1.0)*(1.0+((i*7+j*3)%11)*1e-9);
        a[offset+i*lda+j]=x;
    }
    return a;
}
static Metrics quality(const std::vector<double>& original,const double* h,const double* q,
                       int n,int lda,int offset,double eliminated) {
    long double a2=0,r2=0,q2=0,h2=0;
    for(int i=0;i<n;++i)for(int j=0;j<n;++j) {
        long double aq=0,qh=0,qtq=0;
        for(int k=0;k<n;++k) {
            aq+=(long double)original[offset+i*lda+k]*q[k*lda+j];
            qh+=(long double)q[i*lda+k]*h[k*lda+j];
            qtq+=(long double)q[k*lda+i]*q[k*lda+j];
        }
        long double a=original[offset+i*lda+j]; a2+=a*a;
        r2+=(aq-qh)*(aq-qh);
        qtq-=i==j?1:0; q2+=qtq*qtq;
        if(i>j+1)h2+=(long double)h[i*lda+j]*h[i*lda+j];
    }
    const long double anorm=std::max(std::sqrt(a2),1e-300L);
    return {(double)(std::sqrt(r2)/anorm),(double)(std::sqrt(q2)/n),
            (double)(std::sqrt(h2)/anorm),(double)(eliminated/anorm)};
}
static bool verify() {
    std::array<Metrics,4> maxima{};
    std::array<double,4> h_difference{},q_difference{};
    int cases=0;
    for(int n:{2,3,7,16,32,64,128,192}) for(int pad:{0,1}) for(int offset:{0,1}) for(int profile:{0,1,2,3,4}) {
        const int lda=n+pad;
        auto original=input(n,lda,offset,profile);
        std::vector<double> reference,reference_q;
        for(int variant=0;variant<4;++variant) {
            auto h=original; std::vector<double> q(h.size(),0);
            double e=reduce(h.data()+offset,q.data()+offset,n,lda,kernels[variant]);
            auto m=quality(original,h.data()+offset,q.data()+offset,n,lda,offset,e);
            if(!std::isfinite(m.residual)||!std::isfinite(m.orthogonality)||!std::isfinite(m.elimination)
               ||m.residual>1e-10||m.orthogonality>1e-10||m.hessenberg>1e-10||m.elimination>1e-10) {
                std::cerr<<"invariant failure "<<names[variant]<<" n="<<n<<" profile="<<profile
                         <<" residual="<<m.residual<<" orthogonality="<<m.orthogonality<<" before_zero="<<m.elimination;
                return false;
            }
            auto& mm=maxima[variant];
            mm.residual=std::max(mm.residual,m.residual); mm.orthogonality=std::max(mm.orthogonality,m.orthogonality);
            mm.hessenberg=std::max(mm.hessenberg,m.hessenberg); mm.elimination=std::max(mm.elimination,m.elimination);
            if(variant==0) { reference=h; reference_q=q; }
            long double a2=0,hd2=0,qd2=0;
            for(std::size_t p=0;p<h.size();++p) {
                const int rel=int(p)-offset;
                bool active=rel>=0&&rel<n*lda&&rel%lda<n;
                if(active) {
                    if(!std::isfinite(h[p])||!std::isfinite(q[p])) return false;
                    long double a=original[p], dh=(long double)reference[p]-h[p],dq=(long double)reference_q[p]-q[p];
                    a2+=a*a;hd2+=dh*dh;qd2+=dq*dq;
                } else if(std::memcmp(original.data()+p,h.data()+p,sizeof(double))||q[p]!=0.0) {
                    std::cerr<<"guard mismatch "<<names[variant]<<" n="<<n<<" profile="<<profile<<" at="<<p;
                    return false;
                }
            }
            // H and Q are not unique near rank deficiency. Keep differences as
            // diagnostics; independently verify A*Q=Q*H, Q^T*Q=I and structure.
            h_difference[variant]=std::max(h_difference[variant],(double)(std::sqrt(hd2)/std::max(std::sqrt(a2),1e-300L)));
            q_difference[variant]=std::max(q_difference[variant],(double)(std::sqrt(qd2)/std::sqrt((long double)n)));
        }
        ++cases;
    }
    std::cout<<"{\"verified\":true,\"cases_per_variant\":"<<cases<<",\"variants\":{";
    for(int k=0;k<4;++k) {
        if(k)std::cout<<",";auto m=maxima[k];
        std::cout<<"\""<<names[k]<<"\":{\"residual\":"<<m.residual<<",\"orthogonality\":"<<m.orthogonality
                 <<",\"hessenberg\":"<<m.hessenberg<<",\"before_cleanup\":"<<m.elimination
                 <<",\"reference_h_difference\":"<<h_difference[k]<<",\"reference_q_difference\":"<<q_difference[k]<<"}";
    }
    std::cout<<"}}";return true;
}
static volatile double sink=0;
static double timed(int variant,const std::vector<double>& original,std::vector<double>& h,
                    std::vector<double>& q,int n,int lda,int offset) {
    std::copy(original.begin(),original.end(),h.begin());
    asm volatile("" : : "g"(h.data()),"g"(q.data()) : "memory");
    auto t0=std::chrono::steady_clock::now();
    reduce(h.data()+offset,q.data()+offset,n,lda,kernels[variant]);
    asm volatile("" : : "g"(h.data()),"g"(q.data()) : "memory");
    auto t1=std::chrono::steady_clock::now();
    sink+=h[offset]+q[offset];
    return std::chrono::duration<double,std::micro>(t1-t0).count();
}
static void bench() {
    std::cout<<"[";bool comma=false;
    for(int n:{32,64,128,192}) for(int pad:{0,1}) for(int offset:{0,1}) {
        int lda=n+pad;auto original=input(n,lda,offset,0);auto h=original;auto q=h;
        for(int w=0;w<3;++w)for(int k=0;k<4;++k)timed(k,original,h,q,n,lda,offset);
        std::array<std::vector<double>,4> samples;
        for(int sample=0;sample<@@SAMPLES@@;++sample) {
            double times[4]={};
            for(int pass=0;pass<2;++pass)for(int pos=0;pos<4;++pos) {
                int k=(sample+(pass?3-pos:pos))%4;
                times[k]+=timed(k,original,h,q,n,lda,offset)/2;
            }
            for(int k=0;k<4;++k)samples[k].push_back(times[k]);
        }
        if(comma)std::cout<<",";comma=true;
        std::cout<<"{\"n\":"<<n<<",\"lda\":"<<lda<<",\"offset\":"<<offset<<",\"samples_us\":{";
        for(int k=0;k<4;++k) {
            if(k)std::cout<<",";std::cout<<"\""<<names[k]<<"\":[";
            for(std::size_t j=0;j<samples[k].size();++j) { if(j)std::cout<<",";std::cout<<samples[k][j]; }
            std::cout<<"]";
        }
        std::cout<<"}}";
    }
    std::cout<<"]";
}
int main(int argc,char**) {
    if(!__builtin_cpu_supports("avx2"))return 3;
    std::cout<<std::setprecision(17);
    if(argc==1)return verify()?0:2;
    bench();return 0;
}
