"""Native differential harness for the entire pinned TSVC catalogue.

This is a verifier, not a vectorizer. Candidate and reference use identical,
tightly allocated disjoint storage and immutable helper definitions.
"""

from __future__ import annotations

import json
import random
import re
import shutil

from .benchmarker import BenchmarkStageError, CompilerConfig
from .input_snapshot import CPP_HELPERS, snapshot_code
from .tsvc_context import source_case

TIMING_PROTOCOL = "restored_original_global_arrays_v5"


def measurement_protocol(engine, measured=True):
    """Describe the predeclared schedule; final sample counts belong to rows."""
    initial = engine.performance_samples
    return {
        "timing_protocol": TIMING_PROTOCOL if measured else "not_measured",
        "restore_outside_timer": True,
        "samples": initial,
        "initial_sample_count": initial,
        "adaptive_max_sample_count": getattr(engine, "adaptive_max_samples", initial),
        "adaptive_cv_trigger": getattr(engine, "adaptive_cv_trigger", 0.1),
        "adaptive_iteration_multiplier": getattr(
            engine, "adaptive_iteration_multiplier", 3
        ),
        "adaptive_rule": "robust_ratio_cv_above_trigger_or_median_in_closed_0.95_1.05",
        "adaptive_pilot_discarded": True,
        "maximum_equal_repetitions": 512,
        "warmups": getattr(engine, "warmup_samples", 3),
        "pairs_alternate_order": True,
        "order_phase": "explicit_independent_of_input_seed",
        "measurement_phase": getattr(engine, "measurement_order_phase", 1),
        "actual_sample_counts": {},
    }


def record_measurement(row, engine, measured=True):
    """Keep actual engine observations separate from the configured schedule."""
    samples = row.get("sample_count")
    has_samples = (
        measured
        and isinstance(samples, int)
        and not isinstance(samples, bool)
        and samples > 0
    )
    protocol = measurement_protocol(engine, has_samples)
    return {
        **row,
        "timing_protocol": protocol["timing_protocol"],
        "initial_sample_count": protocol["initial_sample_count"],
        "adaptive_max_sample_count": protocol["adaptive_max_sample_count"],
        "adaptive_sampling_used": has_samples and samples > engine.performance_samples,
    }


def public_input_replay():
    names = ("a", "b", "c", "d", "e", "x", "aa", "bb", "cc", "tt", "flat_2d_array")
    buffers = [
        (name, "float", f"initial.arrays[{i}].data()", f"initial.length({i})")
        if not 6 <= i < 10
        else (name, "float", f"replay_matrices[{i - 6}].data()", f"initial.length({i})")
        for i, name in enumerate(names)
    ]
    buffers += [
        ("indx", "int", "initial.indices.data()", "initial.indices.size()"),
        ("arg_indices", "int", "initial.index_arg.data()", "initial.index_arg.size()"),
    ]
    pointers = [(name, json.dumps(name), "offset") for name in names]
    pointers += [("indx", '"indx"', "offset"), ("arg_indices", '"arg_indices"', "0")]
    # MatrixBlock is a real multidimensional object. Copy at most 32 complete
    # float representations through bytes, including any skew prefix; never
    # use flattened pointer arithmetic across row subobjects.
    prefix = """std::vector<float> replay_matrices[4];
for(int k=0;k<4;++k){size_t shown=std::min(initial.length(k+6),size_t(32));
    replay_matrices[k].resize(shown);
    std::memcpy(replay_matrices[k].data(),initial.matrices[k].raw,shown*sizeof(float));}
"""
    return prefix + snapshot_code(
        {
            "n": "n",
            "offset": "offset",
            "seed": "seed",
            "profile": "profile",
            "index_pattern": "pattern",
        },
        pointers,
        buffers,
        {"matrix_dimension": "256"},
    )


def verification_cases(case, count=None, seed=28592171):
    sizes = [
        n
        for n in (40, 80, 120, 160, 200, 280, 440, 680, 1040, 2600, 5160, 10320, 32000)
        if n >= case["minimum_n"]
    ]
    if count is not None:
        rng = random.Random(seed)
        return [
            (
                f"heldout_{i}",
                [
                    str(rng.choice(sizes)),
                    str(rng.randrange(8)),
                    str(rng.randrange(1, 2**30)),
                    str(rng.randrange(6)),
                    str(rng.randrange(5)),
                ],
            )
            for i in range(count)
        ]
    return (
        [(f"size_{n}", [str(n), "0", "17", "0", "0"]) for n in sizes]
        + [
            (f"offset_{o}", [str(max(280, case["minimum_n"])), str(o), "29", "0", "1"])
            for o in range(1, 8)
        ]
        + [
            (f"profile_{p}", [str(max(280, case["minimum_n"])), "1", "101", str(p), "2"])
            for p in range(1, 6)
        ]
        + [
            (f"indices_{p}", [str(max(280, case["minimum_n"])), "3", "7919", "0", str(p)])
            for p in range(2, 5)
        ]
    )


def argument_code(case, owner):
    arg = case["arg_expression"]
    if arg == "NULL":
        return "", "nullptr"
    if arg == "ip":
        return "", "s.index_arg.data()"
    if arg in {"&n1", "&s1"}:
        if arg == "&n1":
            return "int arg_scalar=1;", "&arg_scalar"
        if case["arg_scalar_read_type"] == "int":
            return (
                "int arg_scalar; float upstream_scalar=1.0f; std::memcpy(&arg_scalar,&upstream_scalar,4);",
                "&arg_scalar",
            )
        return "float arg_scalar=1.0f;", "&arg_scalar"
    match = re.fullmatch(r"&\(struct\{(.*?)\}\)\{(.*?)\}", arg)
    if not match:
        raise ValueError("Unsupported upstream arg_info: " + arg)
    fields, values = match.groups()
    fields = re.sub(r"\breal_t\b", "float", fields)
    values = re.sub(r"\bip\b", "s.index_arg.data()", values)
    values = re.sub(r"\b(?:n1|n3)\b", "1", values)
    values = re.sub(r"\bs1\b", "1.0f", values)
    values = re.sub(r"\bs2\b", "2.0f", values)
    values = values.replace("LEN_1D", "n").replace("LEN_2D", "256")
    if case["arg_record_type"]:
        return owner + "::" + case[
            "arg_record_type"
        ] + " arg_value {" + values + "};", "&arg_value"
    # Upstream sometimes passes a single-field record to an int* reader.
    if case["arg_scalar_read_type"] == "int" and len(values.split(",")) == 1:
        return "int arg_scalar=" + values + ";", "&arg_scalar"
    raise ValueError("Argument object type is not established: " + case["id"])


def build_wrapper(
    original, candidate, case, engine, *, independent_specials=False, public_replay=False
):
    # Include declarations outside namespaces; immutable context may include cmath.
    includes = set(re.findall(r"(?m)^\s*#\s*include\s*<([^>]+)>\s*$", original + candidate))
    clean = lambda code: re.sub(r"(?m)^\s*#\s*include[^\n]*\n", "", code)
    definitions = "".join(f"#include <{h}>\n" for h in sorted(includes))
    definitions += (
        "namespace reference {\n"
        + clean(original)
        + "\n}\nnamespace candidate {\n"
        + clean(candidate)
        + "\n}\n"
    )
    bind = lambda owner: "\n".join(
        [
            *(
                f"{owner}::{name}=s.arrays[{i}].data()+offset;"
                for i, name in enumerate(("a", "b", "c", "d", "e", "x"))
            ),
            *(
                f"{owner}::{name}=s.matrices[{i}].data->rows;"
                for i, name in enumerate(("aa", "bb", "cc", "tt"))
            ),
            f"{owner}::flat_2d_array=s.arrays[10].data()+offset;",
            f"{owner}::indx=s.indices.data()+offset;",
            f"{owner}::xx=nullptr; {owner}::yy=nullptr; {owner}::tsvc_n=n; {owner}::tsvc_observed_scalar=observer_sentinel();",
        ]
    )
    calls = ""
    for owner in ("reference", "candidate"):
        declarations, arg = argument_code(case, owner)
        ranges = ",".join(
            [
                *(
                    f"{{{owner}::{name},size_t(n)}}"
                    for name in ("a", "b", "c", "d", "e", "x")
                ),
                *(
                    f"{{&{owner}::{name}[0][0],size_t(65536)}}"
                    for name in ("aa", "bb", "cc", "tt")
                ),
                f"{{{owner}::flat_2d_array,size_t(65536)}}",
            ]
        )
        snapshot = f"""const PointerRange ranges[]={{{ranges}}};
return Observation{{value,{owner}::tsvc_observed_scalar,halted,code,
    pointer_id({owner}::xx,ranges),pointer_id({owner}::yy,ranges),{owner}::tsvc_n}};"""
        calls += f"""Observation call_{owner}(State& s,int n,int offset) {{
{bind(owner)}
{declarations}
float value=0.0f;bool halted=false;int code=0;
try {{value={owner}::{case["id"]}(n,{arg});}}
catch(const {owner}::tsvc_halt& stop) {{halted=true;code=stop.code;}}
{snapshot}
}}
"""
    template = r"""
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <new>
#include <vector>
DEFINITIONS
REPLAY_HELPERS
/* ISSAVCT_TIMING_PROTOCOL: restored_original_global_arrays_v4 */
static double sample_median(std::vector<double> values) {
    std::sort(values.begin(),values.end());return values[values.size()/2];
}
static bool extend_measurement(
    const std::vector<double>& av,const std::vector<double>& bv) {
    std::vector<double> ratios;
    for(size_t i=0;i<av.size();++i){
        if(!std::isfinite(av[i])||!std::isfinite(bv[i])||av[i]<=0||bv[i]<=0)return true;
        ratios.push_back(av[i]/bv[i]);}
    double median=sample_median(ratios);std::vector<double> deviations;
    for(double ratio:ratios)deviations.push_back(std::fabs(ratio-median));
    double cv=median>0?1.4826*sample_median(deviations)/median:1.0;
    return cv>ADAPTIVE_CV_TRIGGER||(median>=0.95&&median<=1.05);
}
// Actual C++ multidimensional array objects, including for skewed alignment.
// A cast of vector<float> storage does not create float[256][256] objects.
struct MatrixBlock {float rows[256][256];};
struct MatrixStore {
    unsigned char* raw=nullptr;MatrixBlock* data=nullptr;int offset=0;
    explicit MatrixStore(int skew=0){reset(skew);}
    void release(){if(data)data->~MatrixBlock();::operator delete(raw);raw=nullptr;data=nullptr;}
    void reset(int skew){release();offset=skew;raw=static_cast<unsigned char*>(::operator new(sizeof(MatrixBlock)+4*offset));data=new(raw+4*offset) MatrixBlock;}
    MatrixStore(const MatrixStore& other):MatrixStore(other.offset){std::memcpy(raw,other.raw,sizeof(MatrixBlock)+4*offset);}
    MatrixStore& operator=(const MatrixStore& other){if(this!=&other){if(offset!=other.offset)reset(other.offset);std::memcpy(raw,other.raw,sizeof(MatrixBlock)+4*offset);}return *this;}
    MatrixStore(MatrixStore&& other) noexcept:raw(other.raw),data(other.data),offset(other.offset){other.raw=nullptr;other.data=nullptr;}
    ~MatrixStore(){release();}
    float get(size_t index)const{if(index<size_t(offset)){float value;std::memcpy(&value,raw+4*index,4);return value;}index-=offset;return data->rows[index/256][index%256];}
    void set(size_t index,float value){if(index<size_t(offset))std::memcpy(raw+4*index,&value,4);else{index-=offset;data->rows[index/256][index%256]=value;}}
};
struct State {
    std::vector<std::vector<float>> arrays;MatrixStore matrices[4];std::vector<int> indices,index_arg;
    size_t length(int k)const{return k>=6&&k<10?size_t(256*256+matrices[k-6].offset):arrays[k].size();}
    float get(int k,size_t index)const{return k>=6&&k<10?matrices[k-6].get(index):arrays[k][index];}
};
struct PointerRange {const float* base;size_t count;};
long long pointer_id(const float* pointer,const PointerRange (&ranges)[11]){
    if(!pointer)return -1;
    uintptr_t address=reinterpret_cast<uintptr_t>(pointer);
    for(int pass=0;pass<2;++pass)for(int i=0;i<11;++i){uintptr_t start=reinterpret_cast<uintptr_t>(ranges[i].base);
        uintptr_t end=start+ranges[i].count*sizeof(float);
        if(address>=start&&(pass==0?address<end:address==end)&&(address-start)%sizeof(float)==0)
            return (static_cast<long long>(i)<<32)+static_cast<long long>((address-start)/sizeof(float));}
    return -2;
}
float observer_sentinel(){uint32_t bits=0x7fc12345u;float value;std::memcpy(&value,&bits,4);return value;}
struct Observation {float scalar,dummy_scalar;bool halted;int code;long long xx,yy;int final_n;};
CALLS
bool same(float a,float b) {if(std::isnan(a)&&std::isnan(b))return true;return a==b&&(a!=0||std::signbit(a)==std::signbit(b));}
State input(int n,int offset,unsigned seed,int profile,int pattern) {
    State s;unsigned r=seed;
    for(auto& matrix:s.matrices)if(matrix.offset!=offset)matrix.reset(offset);
    auto next=[&](){r=1664525u*r+1013904223u;return r;};
    for(int k=0;k<11;++k){int length=(k<6?n:256*256)+offset;s.arrays.emplace_back(k>=6&&k<10?0:length);
        for(int i=0;i<length;++i){float v=(int(next()%20011)-10005)/10007.0f;
            if(profile==1)v=std::fabs(v)+0.03125f;
            if(profile==2)v=-std::fabs(v)-0.03125f;
            if(profile==3)v=(i%2?-1.0f:1.0f)*std::fabs(v);
            if(profile==4)v=0.0f;
            if(profile==5&&i%17==0){const uint32_t bits[]={0,0x80000000u,0x7fc00000u,0x7f800000u,0xff800000u,1};uint32_t b=bits[(i/17+k)%6];std::memcpy(&v,&b,4);}
INDEPENDENT_SPECIALS            if(k>=6&&k<10)s.matrices[k-6].set(i,v);else s.arrays.back()[i]=v;}}
    s.indices.resize(n+offset);s.index_arg.resize(n);
    int limit=n;
    if(MATRIX_INDEX)limit=256;
    for(int i=0;i<n;++i){int index=pattern==0?i%limit:pattern==1?(limit-1-i%limit):pattern==2?int(next()%limit):pattern==3?0:(i%4);
        s.index_arg[i]=index; s.indices[offset+i]=(i%5)+1;}
    for(int i=0;i<offset;++i)s.indices[i]=-17;
    return s;
}
volatile float sink;
int main(int argc,char**argv){
    int n=argc>1?std::atoi(argv[1]):32000,offset=argc>2?std::atoi(argv[2]):0;
    unsigned seed=argc>3?unsigned(std::strtoul(argv[3],nullptr,10)):17;
    int profile=argc>4?std::atoi(argv[4]):0,pattern=argc>5?std::atoi(argv[5]):0;
    int order_phase=argc>6?std::atoi(argv[6])%2:int(seed%2);
    State initial=input(n,offset,seed,profile,pattern),a=initial,b=initial;
    PUBLIC_REPLAY
    Observation oa=call_reference(a,n,offset),ob=call_candidate(b,n,offset);
    int mismatches=0,first_index=-1;std::string first="none";float expected=0,actual=0;
    auto mismatch=[&](const std::string& buffer,int index,float x,float y){++mismatches;if(first=="none"){first=buffer;first_index=index;expected=x;actual=y;}};
    const char* names[]={"a","b","c","d","e","x","aa","bb","cc","tt","flat_2d_array"};
    for(int k=0;k<11;++k)for(size_t i=0;i<a.length(k);++i)if(!same(a.get(k,i),b.get(k,i)))mismatch(names[k],int(i),a.get(k,i),b.get(k,i));
    for(size_t i=0;i<a.indices.size();++i)if(a.indices[i]!=b.indices[i])mismatch("indx",int(i),a.indices[i],b.indices[i]);
    for(size_t i=0;i<a.index_arg.size();++i)if(a.index_arg[i]!=b.index_arg[i])mismatch("arg_indices",int(i),a.index_arg[i],b.index_arg[i]);
    if(oa.halted!=ob.halted||oa.code!=ob.code)mismatch("termination",0,oa.halted?oa.code+1:0,ob.halted?ob.code+1:0);
    if(!oa.halted&&!ob.halted&&!same(oa.scalar,ob.scalar))mismatch("return",0,oa.scalar,ob.scalar);
    if(!oa.halted&&!ob.halted&&!same(oa.dummy_scalar,ob.dummy_scalar))mismatch("dummy_scalar",0,oa.dummy_scalar,ob.dummy_scalar);
    if(oa.xx!=ob.xx||oa.xx==-2||ob.xx==-2)mismatch("global_xx",0,float(oa.xx),float(ob.xx));
    if(oa.yy!=ob.yy||oa.yy==-2||ob.yy==-2)mismatch("global_yy",0,float(oa.yy),float(ob.yy));
    if(oa.final_n!=ob.final_n)mismatch("global_n",0,float(oa.final_n),float(ob.final_n));
    std::cout<<std::setprecision(17);
    if(mismatches||argc>1){std::cout<<"__HPC_RESULT__ "<<(mismatches==0)<<" "<<mismatches<<" 0 0 0 0 first_buffer="<<first<<" first_index="<<first_index<<" first_expected="<<expected<<" first_actual="<<actual<<"\n";return 0;}
    // Each timed call starts from the identical recorded state. Restoration is
    // outside the timer; both sides use the same number of calls and pairs.
    auto timed=[&](bool candidate_side,int count){double total=0;for(int i=0;i<count;++i){State& s=candidate_side?b:a;s=initial;
        asm volatile("" ::: "memory");auto begin=std::chrono::steady_clock::now();
        Observation out=candidate_side?call_candidate(s,n,offset):call_reference(s,n,offset);
        auto end=std::chrono::steady_clock::now();asm volatile("" ::: "memory");
        sink=out.scalar+s.arrays[0][offset];total+=std::chrono::duration<double,std::micro>(end-begin).count();}return total/count;};
    double pilot_a=timed(false,1),pilot_b=timed(true,1);
    int count=std::min(512,std::max(1,int(std::ceil(3000.0/std::max(0.01,std::min(pilot_a,pilot_b))))));
    for(int i=0;i<WARMUPS;++i){timed(false,1);timed(true,1);}
    std::vector<double> av,bv;
    auto collect=[&](int samples){for(int i=0;i<samples;++i){double x,y;
        if((i+order_phase)%2){y=timed(true,count);x=timed(false,count);}
        else{x=timed(false,count);y=timed(true,count);}av.push_back(x);bv.push_back(y);}};
    collect(SAMPLES);
    if(MAX_SAMPLES>SAMPLES&&extend_measurement(av,bv)){
        count=std::min(512,count*ADAPTIVE_ITERATION_MULTIPLIER);
        // Discard the complete pilot series rather than mixing repetitions.
        av.clear();bv.clear();collect(MAX_SAMPLES);}
    std::cout<<"__HPC_RESULT__ 1 0 0 "<<av[0]<<" "<<bv[0]
             <<" 0 "<<av.size()<<" "<<count<<" "<<count;
    for(double t:av)std::cout<<" "<<t;for(double t:bv)std::cout<<" "<<t;std::cout<<" first_buffer=none\n";
}
"""
    replacements = {
        "DEFINITIONS": definitions,
        "CALLS": calls,
        "MATRIX_INDEX": "true" if case["matrix_index_domain"] else "false",
        "SAMPLES": str(engine.performance_samples),
        "WARMUPS": str(engine.warmup_samples),
        "MAX_SAMPLES": str(
            getattr(engine, "adaptive_max_samples", engine.performance_samples)
        ),
        "ADAPTIVE_CV_TRIGGER": repr(getattr(engine, "adaptive_cv_trigger", 0.1)),
        "ADAPTIVE_ITERATION_MULTIPLIER": str(
            getattr(engine, "adaptive_iteration_multiplier", 3)
        ),
        "REPLAY_HELPERS": CPP_HELPERS if public_replay else "",
        "PUBLIC_REPLAY": "if(argc>1){" + public_input_replay() + "}"
        if public_replay
        else "",
    }
    replacements["INDEPENDENT_SPECIALS"] = (
        """            if(profile>=6&&profile<50&&k==(profile-6)%11&&i>=offset){
                const uint32_t bits[]={0x7fc00000u,0x7f800000u,0xff800000u,0x80000000u};
                uint32_t selected=bits[(profile-6)/11];std::memcpy(&v,&selected,4);
            }
"""
        if independent_specials
        else ""
    )
    return re.sub(
        r"\b(" + "|".join(replacements) + r")\b", lambda m: replacements[m[0]], template
    )


def run_tsvc_job(
    engine,
    original,
    candidate,
    contract,
    on_progress=None,
    *,
    heldout_count=None,
    seed=28592171,
    measure_performance=True,
):
    progress = on_progress or (lambda stage: None)
    case = source_case(original)
    cases = verification_cases(case, heldout_count, seed)
    public_replay = heldout_count is None
    wrapper = build_wrapper(original, candidate, case, engine, public_replay=public_replay)
    args, ids = [v for _, v in cases], [k for k, _ in cases]
    results, sanitizers = [], []
    common = {
        "harness_contract": contract,
        "boundary_cases": args,
        "verification_matrix": {
            "kind": "tsvc151_context",
            "case_ids": ids,
            "floating_point_policy": "exact",
            "verified": False,
        },
        "benchmark_size": 32000,
        "measurement_protocol": {
            **measurement_protocol(engine, measure_performance),
            "benchmark_storage": "original_global_arrays" if measure_performance else None,
            "correctness_storage": "tight_disjoint_arrays_and_typed_matrices_with_skew",
            "scope": "Kernel timing with original 64-byte-aligned global arrays, n=32000, offset=0; not the complete original TSVC driver.",
            "matrix_object_lifetime": "Explicit placement construction of actual float[256][256] members; no flattened row-pointer casts.",
            "public_input_replay_enabled": public_replay,
        },
        "heldout_seed": seed if heldout_count is not None else None,
    }
    for name, flags in engine.sanitizer_flags:
        progress(name.lower())
        config = CompilerConfig("g++ " + name, "g++", flags)
        try:
            row = engine._compile_and_run(
                wrapper,
                config,
                shutil.which("g++"),
                run_arguments=args,
                run_case_ids=ids,
                measure_performance=False,
            )
        except BenchmarkStageError as exc:
            return {
                **common,
                "success": False,
                "validation_passed": False,
                "failure_stage": exc.stage,
                "error": str(exc),
                "execution_failure": exc.details,
                "sanitizers": sanitizers,
                "results": results,
            }
        sanitizers.append(row)
        if not row["valid"]:
            return {
                **common,
                "success": True,
                "validation_passed": False,
                "failure_stage": "sanitizer_correctness",
                "sanitizers": sanitizers,
                "results": results,
            }
    for config in engine.configs:
        progress(config.name)
        try:
            row = engine._compile_and_run(
                wrapper,
                config,
                shutil.which(config.executable),
                run_arguments=args,
                run_case_ids=ids,
                measure_performance=False,
            )
            if measure_performance and row["valid"]:
                from .tsvc_storage import wrapper_with_globals

                progress(config.name + ": original_global_storage_timing")
                measured = engine._compile_and_run(
                    wrapper_with_globals(
                        original, candidate, case, engine, public_replay=public_replay
                    ),
                    config,
                    shutil.which(config.executable),
                    run_arguments=[["32000", "0", "17", "0", "0", str(getattr(engine, "measurement_order_phase", 1))]],
                    run_case_ids=["original_storage_correctness"],
                    measure_performance=True,
                )
                row = {
                    **measured,
                    "valid": row["valid"] and measured["valid"],
                    "cases": row["cases"] + measured["cases"],
                    "benchmark_storage": "original_global_arrays",
                }
        except BenchmarkStageError as exc:
            return {
                **common,
                "success": False,
                "validation_passed": False,
                "failure_stage": exc.stage,
                "error": str(exc),
                "execution_failure": exc.details,
                "sanitizers": sanitizers,
                "results": results,
            }
        row = record_measurement(row, engine, measure_performance)
        if measure_performance:
            common["measurement_protocol"]["actual_sample_counts"][config.name] = row.get(
                "sample_count"
            )
        results.append(row)
    valid = all(
        r["valid"] and len(r["cases"]) == len(cases) + (2 if measure_performance else 0)
        for r in results
    )
    common["verification_matrix"]["verified"] = valid
    return {
        **common,
        "success": True,
        "validation_passed": valid,
        "failure_stage": None if valid else "correctness",
        "results": results,
        "sanitizers": sanitizers,
    }
