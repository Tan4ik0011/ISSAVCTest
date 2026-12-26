"""Exact checks for arbitrary Qwen candidates using geometry from the original AST.

Only the original supplies the memory contract. The candidate is never required
to match a deterministic SIMD template and cannot supply its own oracle or inputs.
"""
from __future__ import annotations

import re
import shutil

from .benchmarker import BenchmarkStageError, CompilerConfig


def matrix_contract(source, sig, signature):
    if len(sig["ints"]) != 4 or len(sig["pointers"]) != 2 or len(sig["doubles"]) != 1 or sig.get("others"):
        return None
    from .checked_leading_vectors import analyze_leading_vectors
    try:
        shape = analyze_leading_vectors(source)
    except ValueError:
        return None
    ir = shape.kernel_ir
    zero, one = ("constant", 0), ("constant", 1)
    roles = dict(shape.role_expressions)
    if (ir.matrix.layout != "flat" or ir.matrix.offset != zero or ir.vector.offset != zero
            or ir.vector.column_stride != one or ir.reduction_start != ir.update_start
            or ir.reduction_end != ir.update_end or len(shape.parameter_order) != 7
            or any(roles.get(k, (None,))[0] != "parameter" for k in ("rows", "lda", "start", "n", "gamma"))):
        return None
    names = {role: roles[role][1] for role in ("rows", "lda", "start", "n", "gamma")}
    names.update(matrix=shape.matrix, vector=shape.vector)
    if len(set(names.values())) != 7 or signature[1] != "void":
        return None
    if ir.matrix.row_stride == roles["lda"] and ir.matrix.column_stride == one:
        layout = "row_major"
    elif ir.matrix.row_stride == one and ir.matrix.column_stride == roles["lda"]:
        layout = "column_major"
    else:
        return None
    expected_types = {shape.matrix: shape.scalar_type, shape.vector: shape.scalar_type}
    if dict((name, dtype) for dtype, name in sig["pointers"]) != expected_types:
        return None
    has_restrict = sig.get("has_restrict", False)
    geometry = {"rows": 64, "n": 4096, "lda": 4097 if layout == "row_major" else 65,
                "start": 1, "matrix_offset": 1, "vector_offset": 0}
    return {"version": "generated-matrix-v3-input-snapshot", "kind": "matrix_dot_update",
            "signature": signature, "scalar_type": shape.scalar_type, "layout": layout, "roles": names,
            "parameter_order": list(shape.parameter_order), "alias_cases": not has_restrict,
            "pointers": sig["pointers"], "scalars": sig["doubles"],
            "size_domain": "rows,n >= 0; 0 <= start <= n; lda >= max(1,n) for row-major or max(1,rows) for column-major",
            "input_recipe": "Distinct matrix/vector seeds, finite cancellation, signed zeros, NaN, infinity and denormals; full storage including inactive cells is compared.",
            "counterexample_index_unit": "element in the complete backing buffer including alignment/padding",
            "floating_point_policy": "exact numeric equality; signed zero distinguished; NaNs compared as NaNs; inactive cells and const vector checked bytewise",
            "benchmark_geometry": geometry,
            "scope": "recorded matrix inputs; performance only on the one recorded geometry, fresh input restored outside each timed call"}


def verification_cases(contract):
    width = 4 if contract["scalar_type"] == "double" else 8
    column = contract["layout"] == "column_major"
    cases = []
    def add(rows, n, pad=0, start=0, offset=0, profile=0, alias=0, vector_offset=0, tight=0):
        lda = max(1, rows if column else n) + pad
        args = [rows, lda, start, n, offset, profile, alias, vector_offset, tight]
        key = "matrix_" + "_".join(map(str, args))
        if key not in {k for k, _ in cases}:
            cases.append((key, list(map(str, args))))
    for index, n in enumerate((0, 1, 3, 4, 5, 7, 8, 9, 15, 16, 17, 31, 32, 33, 65, 257)):
        for profile in (0, 1):
            add(index % 9, n, index % width, n // 2 if index % 2 else 0,
                index % width, profile, vector_offset=(index + 1) % width)
    for rows in (0, 1, 2, 3, 4, 5, 7, 8, 9):
        add(rows, 33, rows % width, 1)
    for offset in range(width):
        for vector_offset in range(width):
            add(5, 67, offset, 1, offset, vector_offset=vector_offset)
    for start in (0, 1, 3, 4, 5, 16, 33):
        add(7, 33, 1, start, start % width)
    for profile in (2, 3, 4):
        add(5, 33, 3, 0, 1, profile, vector_offset=width - 1)
        add(3, 9, 0, 0, 0, profile, tight=1)
    for n in (0, 9, 33, 65):
        add(3, n, 0, 0, 0, 1, tight=1)
    if contract["alias_cases"]:
        for alias in (1, 2, 3):
            for profile in (0, 2):
                add(2 * width - 1, 33, 3, 1, 1, profile, alias)
    g = contract["benchmark_geometry"]
    args = [g["rows"], g["lda"], g["start"], g["n"], g["matrix_offset"], 0, 0, g["vector_offset"], 0]
    cases.append(("matrix_benchmark_geometry", list(map(str, args))))
    # Empty SOURCE loops require no large backing arrays even at INT_MAX.
    # Exercise bound arithmetic on these legal inputs with small canary arrays.
    for edge in range(4):
        n = 2147483647 - edge
        cases.append((f"empty_range_intmax_{edge}", ["empty_range", "1", str(n), str(n), "1"]))
        cases.append((f"zero_rows_intmax_{edge}", ["empty_range", "0", str(n), "0", "1"]))
    return cases


def _definition(source, name):
    from .candidate_patch import function_contract
    _, fn, signature = function_contract(source)
    data = source.encode()
    offset = fn.location.offset
    identifier = signature[0].encode()
    if data[offset:offset + len(identifier)] != identifier:
        raise ValueError("Function identifier differs from AST")
    data = data[:offset] + name.encode() + data[offset + len(identifier):]
    start = fn.extent.start.offset
    data = data[:start] + b"__attribute__((noinline)) " + data[start:]
    return "\n".join(line for line in data.decode().splitlines() if not line.lstrip().startswith("#include"))


def build_wrapper(original, candidate, contract, engine):
    from .input_snapshot import CPP_HELPERS, snapshot_code
    definitions = 'namespace baseline {\n#line 1 "original.cpp"\n' + _definition(original, "kernel") + '\n#line 1 "harness.cpp"\n}\n'
    definitions += 'namespace transformed {\n#line 1 "candidate.cpp"\n' + _definition(candidate, "kernel") + '\n#line 1 "harness.cpp"\n}\n'
    inverse = {name: role for role, name in contract["roles"].items()}
    arguments = ", ".join({"matrix": "a", "vector": "v"}.get(inverse[name], inverse[name])
                          for name in contract["parameter_order"])
    roles = contract["roles"]
    empty_snapshot = snapshot_code({roles['rows']: 'edge_rows', roles['lda']: 'edge_lda',
        roles['start']: 'edge_start', roles['n']: 'edge_n', roles['gamma']: 'T(1)'},
        [(roles['matrix'], '"'+roles['matrix']+'"', '0'), (roles['vector'], '"'+roles['vector']+'"', '0')],
        [(roles['matrix'], contract['scalar_type'], 'edge_ref', '8'),
         (roles['vector'], contract['scalar_type'], 'edge_vref', '8')], {'empty_source_range': '1'})
    snapshot = snapshot_code({roles[role]: role for role in ("rows", "lda", "start", "n", "gamma")},
        [(roles["matrix"], '"' + roles["matrix"] + '"', "offset"),
         (roles["vector"], f'(alias ? "{roles["matrix"]}" : "{roles["vector"]}")',
          "alias ? offset+(alias==2 ? alias_distance : alias==3 ? -alias_distance : 0) : vector_offset")],
        [(roles["matrix"], contract["scalar_type"], "input.data", "count"),
         (roles["vector"], contract["scalar_type"], "vector_input.data", "vcount")],
        {"profile": "profile", "alias": "alias", "alias_distance": "alias_distance", "data_seed": "data_seed", "tight_allocation": "tight"})
    template = r'''
#include <immintrin.h>
#include <cstdint>
#include <cstddef>
#include <cstring>
#include <cstdlib>
#include <algorithm>
#include <chrono>
#include <cmath>
#include <iomanip>
#include <iostream>
#include <limits>
#include <vector>
using T = SCALARTYPE;
SNAPSHOT_HELPERS
DEFINITIONS
using Kernel = void(*)(T*,const T*,int,int,int,int,T);
static void original_call(T* a,const T* v,int rows,int lda,int start,int n,T gamma) { baseline::kernel(ARGUMENTS); }
static void candidate_call(T* a,const T* v,int rows,int lda,int start,int n,T gamma) { transformed::kernel(ARGUMENTS); }
struct Storage {
    T* data; std::size_t size;
    explicit Storage(std::size_t count):data(static_cast<T*>(_mm_malloc(count*sizeof(T),32))),size(count) { if(!data) std::abort(); }
    ~Storage(){_mm_free(data);} Storage(const Storage&)=delete;
};
static T value(std::size_t i,int profile,std::size_t seed) {
    if(profile==2) {
        switch((i+seed)%11) {
            case 0:return T(0);case 1:return -T(0);case 2:return std::numeric_limits<T>::quiet_NaN();
            case 3:return std::numeric_limits<T>::infinity();case 4:return -std::numeric_limits<T>::infinity();
            case 5:return std::numeric_limits<T>::denorm_min();
        }
    }
    if(profile>=3) return (i+seed)%2 ? -T(0) : T(0);
    if(profile==1) return T((i+seed)%2 ? -1 : 1)*(T(1)+T((i+seed)%7)*T(PERTURB));
    return T(int(((i+seed)*7919+17)%20011)-10005)/T(10007);
}
static bool equal(T a,T b) {
    if(std::isnan(a)||std::isnan(b))return std::isnan(a)&&std::isnan(b);
    return a==b && (a!=T(0)||std::signbit(a)==std::signbit(b));
}
static int index(int r,int i,int lda){return COLUMNMAJOR ? i*lda+r : r*lda+i;}
static volatile T sink=0;
int main(int argc,char** argv) {
    std::cout<<std::setprecision(17);
    if(argc==6 && std::strcmp(argv[1],"empty_range")==0) {
        int edge_rows=std::atoi(argv[2]),edge_n=std::atoi(argv[3]),edge_start=std::atoi(argv[4]),edge_lda=std::atoi(argv[5]);
        if(edge_rows!=0 && edge_start!=edge_n) return 2;
        T edge_ref[8]={1,2,3,4,5,6,7,8},edge_opt[8]={1,2,3,4,5,6,7,8};
        T edge_vref[8]={8,7,6,5,4,3,2,1},edge_vopt[8]={8,7,6,5,4,3,2,1};
        EMPTY_SNAPSHOT
        original_call(edge_ref,edge_vref,edge_rows,edge_lda,edge_start,edge_n,T(1));
        candidate_call(edge_opt,edge_vopt,edge_rows,edge_lda,edge_start,edge_n,T(1));
        bool valid=std::memcmp(edge_ref,edge_opt,sizeof(edge_ref))==0 && std::memcmp(edge_vref,edge_vopt,sizeof(edge_vref))==0;
        std::cout<<"__HPC_RESULT__ "<<int(valid)<<" "<<int(!valid)<<" 0 0 0 0\n";
        return 0;
    }
    bool measure=argc==1;
    int rows=measure ? 64 : std::atoi(argv[1]);
    int lda=measure ? BENCHLDA : std::atoi(argv[2]);
    int start=measure ? 1 : std::atoi(argv[3]);
    int n=measure ? 4096 : std::atoi(argv[4]);
    int offset=measure ? 1 : std::atoi(argv[5]);
    int profile=measure ? 0 : std::atoi(argv[6]);
    int alias=measure ? 0 : std::atoi(argv[7]);
    int vector_offset=measure ? 0 : std::atoi(argv[8]);
    bool tight=!measure && std::atoi(argv[9]);
    std::size_t data_seed=argc>10 ? std::strtoull(argv[10],nullptr,10) : 0;
    int alias_distance=argc>12 ? std::atoi(argv[12]) : 1;
    std::size_t extent=std::max(1,(COLUMNMAJOR ? n : rows)*lda);
    std::size_t count=tight ? extent : std::max(extent,std::size_t(n+alias_distance+1))+offset+16;
    std::size_t vcount=tight ? std::max(1,n) : std::max(1,n)+vector_offset+16;
    Storage input(count), ref(count), opt(count), vector_input(vcount), vr(vcount), vo(vcount);
    for(std::size_t i=0;i<count;++i) input.data[i]=value(i,profile,17+data_seed*104729);
    for(std::size_t i=0;i<vcount;++i) vector_input.data[i]=value(i,profile,7919+data_seed*104729);
    auto reset=[&](Storage& a,Storage& v){std::memcpy(a.data,input.data,count*sizeof(T));std::memcpy(v.data,vector_input.data,vcount*sizeof(T));};
    auto vector_for=[&](Storage& a,Storage& v){return alias ? a.data+offset+(alias==2?alias_distance:alias==3?-alias_distance:0) : v.data+vector_offset;};
    T gamma=profile==1 ? T(-.37)/T(std::max(1,n)) : profile==3 ? T(0) : profile==4 ? -T(0) : T(.13)/T(std::max(1,n));
    if(argc>11) gamma=T(std::strtod(argv[11],nullptr));
    reset(ref,vr);reset(opt,vo);
    if(!measure) { SNAPSHOT_CODE }
    original_call(ref.data+offset,vector_for(ref,vr),rows,lda,start,n,gamma);
    candidate_call(opt.data+offset,vector_for(opt,vo),rows,lda,start,n,gamma);
    std::vector<unsigned char> active(count,0);
    for(int r=0;r<rows;++r)for(int i=start;i<n;++i)active[offset+index(r,i,lda)]=1;
    int mismatches=0; double max_diff=0; const char* buffer="none";std::size_t first_index=0;T expected=0,actual=0;
    auto mismatch=[&](const char* name,std::size_t i,T a,T b){++mismatches;if(std::strcmp(buffer,"none")==0){buffer=name;first_index=i;expected=a;actual=b;}};
    for(std::size_t i=0;i<count;++i){
        bool same=active[i] ? equal(ref.data[i],opt.data[i]) : std::memcmp(ref.data+i,opt.data+i,sizeof(T))==0;
        if(!same)mismatch("MATRIXNAME",i,ref.data[i],opt.data[i]);
        if(!active[i] && std::memcmp(opt.data+i,input.data+i,sizeof(T)))mismatch("MATRIXNAME",i,input.data[i],opt.data[i]);
        if(std::isfinite(ref.data[i])&&std::isfinite(opt.data[i]))max_diff=std::max(max_diff,std::fabs(double(ref.data[i])-double(opt.data[i])));
    }
    for(std::size_t i=0;i<vcount;++i)if(std::memcmp(vo.data+i,vector_input.data+i,sizeof(T)))mismatch("VECTORNAME",i,vector_input.data[i],vo.data[i]);
    if(!measure || mismatches){
        std::cout<<"__HPC_RESULT__ "<<(mismatches==0)<<" "<<mismatches<<" "<<max_diff<<" 0 0 0 first_buffer="<<buffer<<" first_index="<<first_index<<" first_expected="<<expected<<" first_actual="<<actual<<"\n";
        return 0;
    }
    auto timed=[&](Kernel f,int iterations){double elapsed=0;for(int j=0;j<iterations;++j){
        reset(opt,vo);
        asm volatile("" : : "g"(opt.data),"g"(vo.data) : "memory");
        auto begin=std::chrono::steady_clock::now();
        f(opt.data+offset,vo.data+vector_offset,rows,lda,start,n,gamma);
        auto end=std::chrono::steady_clock::now();
        asm volatile("" : : "g"(opt.data) : "memory");
        elapsed+=std::chrono::duration<double,std::micro>(end-begin).count();sink+=opt.data[offset];
    }return elapsed/iterations;};
    int a_iterations=std::min(64,std::max(1,int(std::ceil(3000.0/std::max(1.0,timed(original_call,1))))));
    int b_iterations=std::min(64,std::max(1,int(std::ceil(3000.0/std::max(1.0,timed(candidate_call,1))))));
    for(int w=0;w<WARMUPS;++w){timed(original_call,1);timed(candidate_call,1);}
    std::vector<double> a,b;
    for(int sample=0;sample<SAMPLES;++sample){double x,y;if(sample%2){y=timed(candidate_call,b_iterations);x=timed(original_call,a_iterations);}else{x=timed(original_call,a_iterations);y=timed(candidate_call,b_iterations);}a.push_back(x);b.push_back(y);}
    std::cout<<"__HPC_RESULT__ 1 0 "<<max_diff<<" "<<a[0]<<" "<<b[0]<<" 0 "<<SAMPLES<<" "<<a_iterations<<" "<<b_iterations;
    for(double x:a)std::cout<<" "<<x;for(double x:b)std::cout<<" "<<x;std::cout<<" first_buffer=none\n";
}
'''
    replacements = {"SCALARTYPE": contract["scalar_type"], "DEFINITIONS": definitions, "ARGUMENTS": arguments,
                    "SNAPSHOT_HELPERS": CPP_HELPERS, "SNAPSHOT_CODE": snapshot, "EMPTY_SNAPSHOT": empty_snapshot,
                    "COLUMNMAJOR": "true" if contract["layout"] == "column_major" else "false",
                    "BENCHLDA": str(contract["benchmark_geometry"]["lda"]), "SAMPLES": str(engine.performance_samples),
                    "WARMUPS": str(engine.warmup_samples), "PERTURB": "1e-9" if contract["scalar_type"] == "double" else "1e-5",
                    "MATRIXNAME": contract["roles"]["matrix"], "VECTORNAME": contract["roles"]["vector"]}
    return re.sub(r"\b(" + "|".join(replacements) + r")\b", lambda m: replacements[m[0]], template)


def run_matrix_job(engine, original, candidate, contract, on_progress=None):
    progress = on_progress or (lambda stage: None)
    cases = verification_cases(contract)
    wrapper = build_wrapper(original, candidate, contract, engine)
    arguments, ids = [args for _, args in cases], [key for key, _ in cases]
    results, sanitizers = [], []
    common = {"boundary_cases": arguments,
              "verification_matrix": {"kind": "owned_matrix_geometry", "case_ids": ids,
                                      "floating_point_policy": "exact", "alias_cases": contract["alias_cases"]}}
    sanitizer_compiler = shutil.which("g++") or shutil.which("clang++")
    if sanitizer_compiler is None:
        return {**common, "success": False, "failure_stage": "infrastructure", "error": "No C++ compiler found"}
    for name, flags in engine.sanitizer_flags:
        progress(name.lower())
        config = CompilerConfig(f"g++ {name}", sanitizer_compiler, flags)
        try:
            row = engine._compile_and_run(wrapper, config, sanitizer_compiler, run_arguments=arguments,
                                          run_case_ids=ids, measure_performance=False)
        except BenchmarkStageError as exc:
            return {**common, "success": False, "validation_passed": False, "failure_stage": exc.stage,
                    "error": f"{config.name}: {exc}", "execution_failure": exc.details,
                    "sanitizers": sanitizers, "results": results}
        sanitizers.append(row)
        if not row["valid"]:
            return {**common, "success": True, "validation_passed": False, "failure_stage": "sanitizer_correctness",
                    "sanitizers": sanitizers, "results": []}
    for config in engine.configs:
        progress(config.name + ": correctness_and_measurement")
        compiler = shutil.which(config.executable)
        if compiler is None:
            return {**common, "success": False, "validation_passed": False, "failure_stage": "infrastructure",
                    "error": "Compiler unavailable: " + config.name, "sanitizers": sanitizers, "results": results}
        try:
            results.append(engine._compile_and_run(wrapper, config, compiler, run_arguments=arguments, run_case_ids=ids))
        except BenchmarkStageError as exc:
            return {**common, "success": False, "validation_passed": False, "failure_stage": exc.stage,
                    "error": f"{config.name}: {exc}", "execution_failure": exc.details,
                    "sanitizers": sanitizers, "results": results}
    valid = all(row["valid"] and len(row["cases"]) == len(cases) + 1 for row in results)
    common["verification_matrix"]["verified"] = valid
    return {**common, "success": True, "validation_passed": valid, "sanitizers": sanitizers, "results": results,
            "failure_stage": None if valid else "correctness",
            "measurement_protocol": {"samples": engine.performance_samples, "warmups": engine.warmup_samples,
                                     "restore_outside_timer": True, "target_timed_batch_us": 3000,
                                     "maximum_calls_per_sample": 64, "adaptive_sampling": False,
                                     "scope": "one geometry; cache regime and hardware cache misses not classified"}}
