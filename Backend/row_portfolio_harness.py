"""Owned layout-aware verification and independent-input cache/streaming runs."""
from __future__ import annotations
import re
from pathlib import Path
from .row_kernel_ir import cpp
from .row_geometry_selection import geometries


def llc_size_bytes():
    sizes=[]
    for index in Path('/sys/devices/system/cpu/cpu0/cache').glob('index*'):
        if (index/'level').read_text().strip()=='3':
            value=(index/'size').read_text().strip()
            sizes.append(int(value[:-1])*({'K':1024,'M':1024**2}[value[-1]]))
    if not sizes: raise ValueError('LLC size unavailable: streaming scope cannot be established')
    result=max(sizes)
    if result>128*1024**2: raise ValueError('LLC exceeds the bounded benchmark memory budget')
    return result


def verification_case_count(width):
    # Small boundary grid, overlapping inputs, exact allocations, long rows.
    return 18*4*3*width*3 + 5*3*3 + 3*3*3 + 4 + 8*3


def instrument_generated_row_code(code,source,shape):
    """Instrument trusted branches, leaving user comments/identifiers alone."""
    prefix=f'isac_rows_{shape.loop_offset}_'
    while re.search(r'\b'+re.escape(prefix)+r'\w*',source):prefix+='x_'
    edits=[]
    for match in re.finditer(r'if\s*\(\s*'+re.escape(prefix+'fast')+r'\s*\)\s*\{',code):
        pos=match.end()
        marker=re.match(r'\s*/\* ISAC_(?:MVV|ROW_SIMD)_FAST_PATH \*/',code[pos:])
        if not marker:continue
        edits.append((pos+marker.end(),' ++::fast_hits;'))
        depth=1;end=pos
        while depth:
            depth+=(code[end]=='{')-(code[end]=='}');end+=1
        fallback=re.match(r'\s*else\s*\{\s*/\* ISAC_(?:MVV|ROW_SIMD)_FALLBACK \*/',code[end:])
        if not fallback:raise ValueError('trusted row fallback marker missing')
        edits.append((end+fallback.end(),' ++::fallback_hits;'))
    for match in re.finditer(r'/\* '+re.escape(prefix+'dispatch_fallback')+r' \*/',code):
        edits.append((match.end(),' ++::fallback_hits;'))
    for pos,value in sorted(edits,reverse=True):code=code[:pos]+value+code[pos:]
    return code


def build_harness(source,candidates,shape,samples,llc,scalar_bindings=None,*,instrument=True,dispatcher=None,minimum_batch_us=2000):
    from .leading_vectors_runner import _rename_kernel
    from .row_scenario import build_row_scenario
    from .checked_leading_vectors import numeric_config
    config=numeric_config(shape.scalar_type); W=config['width']; ir=shape.kernel_ir
    scenario=build_row_scenario(shape,'verification',scalar_bindings)
    arguments=scenario['contract']['parameter_arguments']
    def bound(expression):
        code=cpp(expression,wide=True)
        return re.sub(r'\b(?:'+ '|'.join(re.escape(n) for n in arguments)+r')\b',lambda m:'('+arguments[m[0]]+')',code)
    # Extent formulas use long long and never guess sizes from pointer values.
    rs,cs,off,vs,vo=[bound(e) for e in (ir.matrix.row_stride,ir.matrix.column_stride,ir.matrix.offset,ir.vector.column_stride,ir.vector.offset)]
    pointer_rows=ir.matrix.layout=='row_pointers'
    us,ue=bound(ir.update_start),bound(ir.update_end)
    if pointer_rows: rs=f'std::max<long long>(lda,({off})+std::max<long long>(n,({ue}))*({cs})+8)'
    definitions=[];wrappers=[]
    labels=['original','N1','N4','MVV']+(['adaptive'] if dispatcher else [])
    for label in labels:
        code=source if label=='original' else dispatcher if label=='adaptive' else candidates[label]
        renamed=_rename_kernel(code,source,shape,'row_'+label)
        if instrument and label!='original':
            renamed=instrument_generated_row_code(renamed,source,shape)
        definitions.append(renamed)
        args=scenario['args']
        table=''
        if pointer_rows:
            table='std::vector<T*> table(std::max(1,rows)); for(int r=0;r<rows;++r) table[r]=a+r*memory_rs(rows,lda,start,n);'
            args=re.sub(r'\ba\b','table.data()',args)
        wrappers.append(f'static void call_{label}(T* a,const T* v,int rows,int lda,int start,int n,T gamma) {{ {table} row_{label}({args}); }}')
    configs=',\n'.join('{'+','.join(map(str,g))+'}' for g in geometries(shape))
    template=r'''
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstring>
#include <cstdlib>
#include <iostream>
#include <iomanip>
#include <limits>
#include <memory>
#include <vector>
#include <immintrin.h>
using T=TYPE;
static int fast_hits=0,fallback_hits=0;
static long long memory_rs(int rows,int lda,int start,int n) { return ROWSTRIDE; }
static long long memory_cs(int rows,int lda,int start,int n) { return COLSTRIDE; }
static long long memory_off(int rows,int lda,int start,int n) { return MOFFSET; }
static long long memory_vs(int rows,int lda,int start,int n) { return VSTRIDE; }
static long long memory_vo(int rows,int lda,int start,int n) { return VOFFSET; }
static int write_start(int rows,int lda,int start,int n) { return UPDATESTART; }
static int write_end(int rows,int lda,int start,int n) { return UPDATEEND; }
static std::size_t matrix_extent(int rows,int lda,int start,int n) {
    return std::max<long long>(1,memory_off(rows,lda,start,n)+std::max(0,rows-1)*memory_rs(rows,lda,start,n)+std::max(0,std::max(n,write_end(rows,lda,start,n))-1)*memory_cs(rows,lda,start,n)+1);
}
static std::size_t vector_extent(int rows,int lda,int start,int n) {
    return std::max<long long>(1,memory_vo(rows,lda,start,n)+std::max(0,std::max(n,write_end(rows,lda,start,n))-1)*memory_vs(rows,lda,start,n)+1);
}
DEFINITIONS
using Kernel=void(*)(T*,const T*,int,int,int,int,T);
WRAPPERS
struct Aligned {
    T* data; std::size_t count;
    explicit Aligned(std::size_t n):data(static_cast<T*>(_mm_malloc(n*sizeof(T),32))),count(n) { if(!data) throw std::bad_alloc(); }
    ~Aligned(){_mm_free(data);} Aligned(const Aligned&)=delete;
};
static T value(std::size_t i,int profile) {
    if(profile==0) return T((int(i%113)*17%113)-56)/T(64);
    if(profile==1) return T(std::sin(double(i)*1.31)*.37);
    if(profile==2) return T((i%2?-1:1)*(1.0+(i%7)*PERTURB));
    switch(i%11) {
        case 0:return -T(0); case 1:return std::numeric_limits<T>::denorm_min();
        case 2:return std::numeric_limits<T>::infinity();case 3:return -std::numeric_limits<T>::infinity();
        case 4:return std::numeric_limits<T>::quiet_NaN();default:return T(i%17)/T(16);
    }
}
static bool equal_number(T a,T b) {
    if(std::isnan(a)||std::isnan(b)) return std::isnan(a)&&std::isnan(b);
    if(std::isinf(a)||std::isinf(b)) return a==b;
    return std::fabs(double(a)-double(b))<=ATOL+RTOL*std::fabs(double(a));
}
static int cases=0,fast_cases=0,fallback_cases=0;
static double max_diff=0;
static bool check(Kernel f,int rows,int lda,int start,int n,int offset,int profile,int alias=0,bool tight=false) {
    const auto ma=matrix_extent(rows,lda,start,n),vb=vector_extent(rows,lda,start,n);
    if(tight) offset=0;
    const std::size_t count=tight?ma:std::max(ma,vb)+offset+16;
    Aligned original(count),candidate(count),vr(vb+8),vo(vb+8);
    for(std::size_t i=0;i<count;++i) original.data[i]=candidate.data[i]=value(i,profile);
    for(std::size_t i=0;i<vb+8;++i) vr.data[i]=vo.data[i]=value(i+71,profile);
    T* a=original.data+offset;T* b=candidate.data+offset;
    const T* v=alias ? a+(alias==2?1:alias==3?-1:0) : vr.data;
    const T* w=alias ? b+(alias==2?1:alias==3?-1:0) : vo.data;
    const int before_fast=fast_hits,before_fallback=fallback_hits;
    T gamma=T(.13)/T(std::max(1,n));
    call_original(a,v,rows,lda,start,n,gamma);f(b,w,rows,lda,start,n,gamma);
    std::vector<unsigned char> active(count,0);
    const auto rs=memory_rs(rows,lda,start,n),cs=memory_cs(rows,lda,start,n),off=memory_off(rows,lda,start,n);
    for(int r=0;r<rows;++r) for(int i=write_start(rows,lda,start,n);i<write_end(rows,lda,start,n);++i) active[offset+off+r*rs+i*cs]=1;
    for(std::size_t i=0;i<count;++i) {
        if(active[i] ? !equal_number(original.data[i],candidate.data[i]) : std::memcmp(original.data+i,candidate.data+i,sizeof(T))!=0) {
            std::cerr<<"row mismatch rows="<<rows<<" lda="<<lda<<" start="<<start<<" n="<<n<<" offset="<<offset<<" alias="<<alias<<" profile="<<profile<<" index="<<i;return false;
        }
        if(std::isfinite(original.data[i])&&std::isfinite(candidate.data[i])) max_diff=std::max(max_diff,std::fabs(double(original.data[i])-double(candidate.data[i])));
    }
    if(std::memcmp(vr.data,vo.data,(vb+8)*sizeof(T))) return false;
    if(INSTRUMENT) {
        if(fast_hits>before_fast) ++fast_cases;
        else if(fallback_hits>before_fallback) ++fallback_cases;
        // A preserved early return may execute neither generated branch.
    }
    ++cases;return true;
}
static int pitch(int rows,int n,int pad) { return COLUMNMAJOR ? rows+pad : std::max(1,n)+pad; }
static bool verify_one(Kernel f) {
    cases=fast_cases=fallback_cases=fast_hits=fallback_hits=0;max_diff=0;
    for(int n:{0,1,2,3,4,5,7,8,9,10,11,15,16,17,31,32,33,127})
      for(int rows:{0,1,2,7}) for(int pad:{0,1,3}) for(int offset=0;offset<WIDTH;++offset)
        for(int profile:{0,1,2}) if(!check(f,rows,pitch(rows,n,pad),n/2,n,offset,profile))return false;
    for(int n:{8,17,33,65,127}) for(int alias:{1,2,3}) for(int profile:{0,1,3})
        if(!check(f,4,pitch(4,n,3),1,n,4,profile,alias))return false;
    for(int n:{8193,16385,32769}) for(int offset:{0,1,WIDTH-1}) for(int profile:{0,1,2})
        if(!check(f,4,pitch(4,n,1),1,n,offset,profile))return false;
    for(int n:{8,17,65,8193}) if(!check(f,3,pitch(3,n,1),0,n,0,1,0,true))return false;
    const int timed_configs[][5]={CONFIGS};
    for(const auto& g:timed_configs) for(int profile:{0,1,2}) if(!check(f,g[0],g[2],g[3],g[1],g[4],profile))return false;
    return true;
}
static bool verify() {
    const Kernel variants[]={VERIFYFUNCTIONS};const char* names[]={VERIFYLABELS};
    std::cout<<"[";
    for(std::size_t k=0;k<sizeof(variants)/sizeof(variants[0]);++k) {
        if(k)std::cout<<",";
        if(!verify_one(variants[k]))return false;
        std::cout<<"{\"variant\":\""<<names[k]<<"\",\"result\":{\"verified\":true,\"cases\":"<<cases<<",\"fast_cases\":"<<fast_cases<<",\"fallback_cases\":"<<fallback_cases<<",\"max_abs_diff\":"<<max_diff<<"}}";
    }std::cout<<"]";return true;
}
static volatile T sink=0;
struct Batch {
    int rows,n,lda,start,offset;std::size_t ac,vc,count;Aligned matrices,vectors;
    Batch(int r,int nn,int ld,int st,int of,std::size_t count_):rows(r),n(nn),lda(ld),start(st),offset(of),
      ac(((matrix_extent(r,ld,st,nn)+of+15)/WIDTH)*WIDTH),vc(((vector_extent(r,ld,st,nn)+15)/WIDTH)*WIDTH),count(count_),matrices(ac*count),vectors(vc*count) {}
    void prepare() {
        // Initialize the entire ring before timing; never restore the current
        // matrix immediately before a streaming call.
        for(std::size_t j=0;j<count;++j) {
            for(std::size_t i=0;i<ac;++i) matrices.data[j*ac+i]=value(i,0);
            for(std::size_t i=0;i<vc;++i) vectors.data[j*vc+i]=value(i+71,0);
        }
    }
    std::size_t bytes()const{return (ac+vc)*count*sizeof(T);}
    std::pair<double,double> time(Kernel f) {
        double elapsed=0;std::size_t calls=0;
        for(int sweep=0;sweep<256 && elapsed<MINIMUMBATCH;++sweep) {
            prepare();
            asm volatile(""::"g"(matrices.data),"g"(vectors.data):"memory");
            auto begin=std::chrono::steady_clock::now();
            for(std::size_t j=0;j<count;++j) f(matrices.data+j*ac+offset,vectors.data+j*vc,rows,lda,start,n,T(.13)/T(n));
            asm volatile(""::"g"(matrices.data):"memory");
            auto end=std::chrono::steady_clock::now();
            elapsed+=std::chrono::duration<double,std::micro>(end-begin).count();calls+=count;
            sink=matrices.data[offset];
        }
        return {elapsed/calls,elapsed};
    }
};
static void bench() {
    const Kernel variants[]={call_original,call_N1,call_N4,call_MVV};const char* names[]={"original","N1","N4","MVV"};
    const int configs[][5]={CONFIGS};bool comma=false;std::cout<<"[";
    for(const auto& g:configs) for(int regime=0;regime<2;++regime) {
        const int rows=g[0],n=g[1],lda=g[2],start=g[3],offset=g[4];
        const std::size_t unit=(matrix_extent(rows,lda,start,n)+vector_extent(rows,lda,start,n)+64)*sizeof(T);
        const std::size_t target=regime ? 4ULL*LLCBYTES : LLCBYTES/4;
        // Count touched elements rather than padding or holes in strided views.
        // This lower bound understates cache-line traffic and cannot inflate it.
        const int us=write_start(rows,lda,start,n),ue=write_end(rows,lda,start,n);
        const int overlap=std::max(0,std::min(n,ue)-std::max(start,us));
        const std::size_t touched_unit=static_cast<std::size_t>(rows+1)*(n-start+std::max(0,ue-us)-overlap)*sizeof(T);
        const std::size_t denominator=regime ? touched_unit : unit;
        const std::size_t count=std::max<std::size_t>(1,(target+denominator-1)/denominator)+(regime?1:0);
        Batch batch(rows,n,lda,start,offset,count);
        if(batch.bytes()>512ULL*1024*1024)throw std::runtime_error("streaming layout exceeds bounded memory budget");
        // Verify a complete production-sized call, with all its output data,
        // before timing. Sanitizers run this same qualification separately.
        for(int k=1;k<4;++k) if(!check(variants[k],rows,lda,start,n,offset,0))throw std::runtime_error("timed input verification failed");
        for(int warm=0;warm<2;++warm)for(auto f:variants)batch.time(f);
        std::array<std::vector<double>,4> values,elapsed;
        for(int sample=0;sample<SAMPLES;++sample) {
            double times[4]={},duration[4]={};
            for(int pass=0;pass<2;++pass) for(int pos=0;pos<4;++pos) {
                const int k=(sample+(pass?3-pos:pos))%4;auto measurement=batch.time(variants[k]);
                times[k]+=measurement.first/2;duration[k]+=measurement.second/2;
            }
            for(int k=0;k<4;++k){values[k].push_back(times[k]);elapsed[k].push_back(duration[k]);}
        }
        if(comma)std::cout<<",";comma=true;
        std::cout<<"{\"rows\":"<<rows<<",\"n\":"<<n<<",\"lda\":"<<lda<<",\"start\":"<<start<<",\"offset\":"<<offset
            <<",\"regime\":\""<<(regime?"beyond_llc":"in_cache")<<"\",\"llc_bytes\":"<<LLCBYTES
            <<",\"working_set_bytes\":"<<touched_unit*count<<",\"allocated_batch_bytes\":"<<batch.bytes()<<",\"independent_inputs\":true,\"batch_calls\":"<<count<<",\"samples_us\":{";
        for(int k=0;k<4;++k){if(k)std::cout<<",";std::cout<<"\""<<names[k]<<"\":[";for(int j=0;j<SAMPLES;++j){if(j)std::cout<<",";std::cout<<values[k][j];}std::cout<<"]";}
        std::cout<<"},\"batch_us\":{";
        for(int k=0;k<4;++k){if(k)std::cout<<",";std::cout<<"\""<<names[k]<<"\":[";for(int j=0;j<SAMPLES;++j){if(j)std::cout<<",";std::cout<<elapsed[k][j];}std::cout<<"]";}std::cout<<"}}";
    }std::cout<<"]";
}
int main(int argc,char**) { std::cout<<std::setprecision(17);try { if(argc==1)return verify()?0:2;bench();return 0; }catch(const std::exception& e){std::cerr<<e.what();return 3;} }
'''
    labels_verify=['adaptive'] if dispatcher else ['N1','N4','MVV']
    if dispatcher:
        template=template.replace('const Kernel variants[]={call_original,call_N1,call_N4,call_MVV};const char* names[]={"original","N1","N4","MVV"};',
            'const Kernel variants[]={call_original,call_adaptive};const char* names[]={"original","adaptive"};')
        template=template.replace('std::array<std::vector<double>,4> values,elapsed','std::array<std::vector<double>,2> values,elapsed')
        template=template.replace('double times[4]={},duration[4]={}','double times[2]={},duration[2]={}')
        template=template.replace('k<4','k<2').replace('pos<4','pos<2').replace('(pass?3-pos:pos))%4','(pass?1-pos:pos))%2')
    replacements={'TYPE':shape.scalar_type,'ROWSTRIDE':rs,'COLSTRIDE':cs,'MOFFSET':off,'VSTRIDE':vs,'VOFFSET':vo,'UPDATESTART':us,'UPDATEEND':ue,
        'DEFINITIONS':'\n'.join(definitions),'WRAPPERS':'\n'.join(wrappers),'ATOL':repr(config['atol']),'RTOL':repr(config['rtol']),
        'PERTURB':'1e-5' if W==8 else '1e-9','WIDTH':str(W),'COLUMNMAJOR':'true' if ir.matrix.layout=='flat' and ir.matrix.row_stride==('constant',1) else 'false',
        'INSTRUMENT':'true' if instrument else 'false','VERIFYFUNCTIONS':','.join('call_'+v for v in labels_verify),
        'VERIFYLABELS':','.join('"'+v+'"' for v in labels_verify),'CONFIGS':configs,'SAMPLES':str(samples),'LLCBYTES':str(llc),'MINIMUMBATCH':str(minimum_batch_us)}
    return re.sub(r'\b(?:'+'|'.join(replacements)+r')\b',lambda m:replacements[m[0]],template)
