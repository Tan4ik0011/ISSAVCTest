"""Geometry-aware MVV harness executed only by the isolated benchmark runner."""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import hashlib
from dataclasses import asdict
from pathlib import Path

from .benchmark_stats import summarize_paired_timings
from .benchmarker import BenchmarkPolicyError, BenchmarkStageError, validate_benchmark_source
from .checked_leading_vectors import (
    ATOL, RTOL, analyze_leading_vectors, build_leading_vectors_candidate,
    parse_leading_vectors_plan, extract_leading_kernel, discover_leading_vectors_plans, numeric_config,
)
from .checked_compiler_feedback import _version
from .compiler_report import CompilerReportEngine
from .checked_row_simd import build_row_candidates, ROW_VARIANTS
from .row_simd_selection import select_row_candidate
from .row_scenario import build_row_scenario

FLAGS = ("-O3", "-mavx2", "-std=c++17", "-ffp-contract=off")


def _rename_kernel(code, source, shape, name):
    """Rename the AST-selected identifier; signature-like comments are data."""
    raw = code.encode("utf-8")
    header = b"#include <immintrin.h>\n#include <cstdint>\n"
    shift = 0 if code == source else len(header)
    if shift and not raw.startswith(header):
        raise BenchmarkPolicyError("unexpected candidate header")
    offset = shape.function_offset + shift
    identifier = shape.function.encode("utf-8")
    if raw[offset:offset+len(identifier)] != identifier:
        raise BenchmarkPolicyError("function identifier differs from AST")
    replacement = f"__attribute__((noinline)) {name}".encode()
    return (raw[:offset]+replacement+raw[offset+len(identifier):]).decode("utf-8")


def _harness(original: str, candidate: str, shape, samples: int, *, instrument: bool = True, alternatives=None,scalar_bindings=None) -> str:
    def renamed(code: str, name: str):
        return _rename_kernel(code,original_source,shape,name)

    original_source = original
    original = renamed(original, "mvv_original")
    candidate = renamed(candidate, "mvv_candidate")
    if instrument:
        candidate = candidate.replace(
            "/* ISAC_MVV_FAST_PATH */", "/* ISAC_MVV_FAST_PATH */ ++mvv_fast_hits;",
        ).replace("/* ISAC_MVV_FALLBACK */", "/* ISAC_MVV_FALLBACK */ ++mvv_fallback_hits;")
    args=build_row_scenario(shape,hashlib.sha256(original_source.encode()).hexdigest(),scalar_bindings)['args']
    if alternatives is not None:
        if set(alternatives) != {"N1","N4"}:
            raise BenchmarkPolicyError("row portfolio requires exactly N1/N4 alternatives")
        for variant in ("N1","N4"):
            native = renamed(alternatives[variant],f"mvv_native_{variant}")
            if instrument:
                native = native.replace("/* ISAC_ROW_SIMD_FAST_PATH */","++mvv_fast_hits;")
                native = native.replace("/* ISAC_ROW_SIMD_FALLBACK */","++mvv_fallback_hits;")
            candidate += "\n"+native
    # All indexes, buffers and numerical profiles below are owned by this harness.
    template = r'''
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <limits>
#include <memory>
#include <vector>
static int mvv_fast_hits = 0, mvv_fallback_hits = 0;
ORIGINAL
CANDIDATE
using Kernel = void(*)(double*, const double*, int, int, int, int, double);
static void baseline(double* a, const double* v, int rows, int lda, int start, int n, double gamma) {
    mvv_original(ARGS);
}
static void transformed(double* a, const double* v, int rows, int lda, int start, int n, double gamma) {
    mvv_candidate(ARGS);
}
static bool equal_number(double a, double b) {
    if (std::isnan(a) || std::isnan(b)) return std::isnan(a) && std::isnan(b);
    if (std::isinf(a) || std::isinf(b)) return a == b;
    return std::fabs(a-b) <= ATOL + RTOL * std::fabs(a);
}
static double value(int i, int profile) {
    if (profile == 0) return double((i * 17 % 113) - 56) / 64.0;
    if (profile == 1) return std::sin(double(i) * 1.31) * 0.37;
    if (profile == 2) return (i % 2 ? -1.0 : 1.0) * (1.0 + (i % 7) * 1e-9);
    switch(i % 11) {
        case 0: return -0.0;
        case 1: return std::numeric_limits<double>::denorm_min();
        case 2: return std::numeric_limits<double>::infinity();
        case 3: return -std::numeric_limits<double>::infinity();
        case 4: return std::numeric_limits<double>::quiet_NaN();
        default: return double(i % 17) / 16.0;
    }
}
static int verified_cases = 0, fast_cases = 0, fallback_cases = 0;
static double max_abs_diff = 0.0;
static bool check(int rows, int lda, int start, int n, int offset, int mode, int profile, bool tight=false) {
    const int span = std::max(rows * lda, n + 8);
    const int count = tight ? rows * lda : span + offset + 16;
    if (tight) offset = 0;
    std::unique_ptr<double[]> ref(new double[count]), opt(new double[count]);
    std::vector<double> vr(n + 8), vo(n + 8);
    for (int i=0; i<count; ++i) ref[i] = opt[i] = value(i, profile);
    for (int i=0; i<n+8; ++i) vr[i] = vo[i] = value(i + 71, profile);
    double* ar = ref.get() + offset;
    double* ao = opt.get() + offset;
    const double* br = mode == 0 ? vr.data() : ref.get() + offset + (mode == 2 ? 1 : mode == 3 ? -1 : 0);
    const double* bo = mode == 0 ? vo.data() : opt.get() + offset + (mode == 2 ? 1 : mode == 3 ? -1 : 0);
    int fast_before = mvv_fast_hits, fallback_before = mvv_fallback_hits;
    const double gamma = 0.13 / std::max(1,n);
    baseline(ar, br, rows, lda, start, n, gamma);
    transformed(ao, bo, rows, lda, start, n, gamma);
    const bool eligible = rows >= 2 && lda > 0 && start >= 0 && start < n
        && n <= lda && n <= 8192 && n-start >= 8 && mode == 0;
    if (eligible ? mvv_fast_hits != fast_before+1 : mvv_fallback_hits != fallback_before+1) {
        std::cerr << "path coverage failed"; return false;
    }
    for (int i=0; i<count; ++i) {
        const int rel = i-offset;
        const bool active = rel >= 0 && lda > 0 && rel / lda < rows
            && rel % lda >= start && rel % lda < n;
        const bool ok = active ? equal_number(ref[i], opt[i]) : std::memcmp(ref.get()+i, opt.get()+i, sizeof(double)) == 0;
        if (!ok) {
            std::cerr << "mismatch rows=" << rows << " lda=" << lda << " start=" << start
                      << " n=" << n << " offset=" << offset << " alias=" << mode << " profile=" << profile << " index=" << i;
            return false;
        }
        if (std::isfinite(ref[i]) && std::isfinite(opt[i])) max_abs_diff = std::max(max_abs_diff, std::fabs(ref[i]-opt[i]));
    }
    if (std::memcmp(vr.data(), vo.data(), vr.size()*sizeof(double))) return false;
    ++verified_cases;
    eligible ? ++fast_cases : ++fallback_cases;
    return true;
}
static bool verify() {
    for (int n : {0,1,2,3,4,5,7,8,9,10,11,12,15,16,17,31,32,33,63,64,65,127})
      for (int rows : {0,1,2,3,4,7})
       for (int pad : {0,1,2,3})
        for (int start : {0,1,n/2,n,n+1})
         for (int offset : {4,5,6,7})
          for (int profile : {0,1,2})
           if (!check(rows,std::max(1,n)+pad,start,n,offset,0,profile)) return false;
    for (int n : {8,9,10,11,17,33,65})
     for (int mode : {1,2,3})
      for (int start : {0,1,n/2})
       for (int profile : {0,1,3})
        if (!check(4,n+3,start,n,5,mode,profile)) return false;
    for (int n : {8,9,10,11,16,17,31,33,65})
     for (int pad : {0,1,2,3}) {
      if (!check(3,n+pad,1,n,0,0,1,true)) return false;
      if (!check(3,n+pad,0,n,5,0,3)) return false;
     }
    if (!check(3,8,0,9,5,0,1)) return false; // overlapping rows require fallback
    if (!check(2,8193,0,8193,4,0,1)) return false; // bounded stack workspace
    std::cout << "{\"verified\":true,\"cases\":" << verified_cases << ",\"fast_cases\":" << fast_cases
              << ",\"fallback_cases\":" << fallback_cases << ",\"max_abs_diff\":" << max_abs_diff << "}";
    return true;
}
static volatile double sink = 0;
static double timed(Kernel f, const std::vector<double>& input, std::vector<double>& work,
                    const std::vector<double>& v, int rows,int lda,int start,int n) {
    double total=0;
    for(int i=0;i<4;++i) {
        std::copy(input.begin(),input.end(),work.begin());
        auto t0=std::chrono::steady_clock::now();
        f(work.data()+5,v.data(),rows,lda,start,n,0.13/n);
        auto t1=std::chrono::steady_clock::now();
        total += std::chrono::duration<double,std::micro>(t1-t0).count();
        sink += work[5+i];
    }
    return total/4;
}
static void bench() {
    std::cout << "["; bool comma=false;
    for(int n : {64,256,1024}) for(int pad : {0,1,2}) {
        const int rows=64,lda=n+pad,start=1;
        std::vector<double> input(rows*lda+16),work(input.size()),v(n);
        for(std::size_t j=0;j<input.size();++j) input[j]=value(j,1);
        for(int j=0;j<n;++j) v[j]=value(j+71,1);
        for(int w=0;w<3;++w) { timed(baseline,input,work,v,rows,lda,start,n); timed(transformed,input,work,v,rows,lda,start,n); }
        std::vector<double> a,b;
        for(int j=0;j<SAMPLES;++j) {
            double x,y;
            if(j%2) { y=timed(transformed,input,work,v,rows,lda,start,n); x=timed(baseline,input,work,v,rows,lda,start,n); }
            else { x=timed(baseline,input,work,v,rows,lda,start,n); y=timed(transformed,input,work,v,rows,lda,start,n); }
            a.push_back(x); b.push_back(y);
        }
        if(comma) std::cout << ","; comma=true;
        std::cout << "{\"rows\":" << rows << ",\"n\":" << n << ",\"lda\":" << lda << ",\"start\":" << start
                  << ",\"original_samples_us\":[";
        for(std::size_t j=0;j<a.size();++j) { if(j)std::cout<<","; std::cout<<a[j]; }
        std::cout << "],\"candidate_samples_us\":[";
        for(std::size_t j=0;j<b.size();++j) { if(j)std::cout<<","; std::cout<<b[j]; }
        std::cout << "]}";
    }
    std::cout << "]";
}
int main(int argc,char**) {
    std::cout << std::setprecision(17);
    if(argc==1) return verify()?0:2;
    bench(); return 0;
}
'''
    if alternatives is not None:
        template = template.replace("#include <algorithm>","#include <algorithm>\n#include <array>")
        wrappers = "\n".join(
            f"static void native_{variant}(double* a,const double* v,int rows,int lda,int start,int n,double gamma) {{ mvv_native_{variant}(ARGS); }}"
            for variant in ("N1","N4"))
        template = template.replace("static bool equal_number",wrappers+"\nstatic Kernel active_kernel=transformed;\nstatic bool equal_number",1)
        template = template.replace("transformed(ao, bo, rows, lda, start, n, gamma);","active_kernel(ao, bo, rows, lda, start, n, gamma);",1)
        template = template.replace("static bool verify() {", "static bool verify_one(Kernel f) {\n    active_kernel=f; verified_cases=fast_cases=fallback_cases=mvv_fast_hits=mvv_fallback_hits=0; max_abs_diff=0.0;",1)
        template = template.replace("        auto t0=std::chrono::steady_clock::now();","        asm volatile(\"\" : : \"g\"(work.data()) : \"memory\");\n        auto t0=std::chrono::steady_clock::now();",1)
        template = template.replace("        auto t1=std::chrono::steady_clock::now();","        asm volatile(\"\" : : \"g\"(work.data()) : \"memory\");\n        auto t1=std::chrono::steady_clock::now();",1)
        bench = r'''
static bool verify() {
    const Kernel variants[]={native_N1,native_N4,transformed};
    const char* names[]={"N1","N4","MVV"};
    std::cout << "[";
    for(int k=0;k<3;++k) {
        if(k)std::cout<<",";
        std::cout<<"{\"variant\":\""<<names[k]<<"\",\"result\":";
        if(!verify_one(variants[k])) return false;
        std::cout<<"}";
    }
    std::cout<<"]"; return true;
}
static void bench() {
    const Kernel variants[]={baseline,native_N1,native_N4,transformed};
    const char* names[]={"original","N1","N4","MVV"};
    std::cout<<"["; bool comma=false;
    for(int n:{64,256,1024}) for(int pad:{0,1,2}) {
        const int rows=64,lda=n+pad,start=1;
        std::vector<double> input(rows*lda+16),work(input.size()),v(n);
        for(std::size_t j=0;j<input.size();++j) input[j]=value(j,1);
        for(int j=0;j<n;++j) v[j]=value(j+71,1);
        for(int w=0;w<3;++w) for(auto f:variants) timed(f,input,work,v,rows,lda,start,n);
        std::array<std::vector<double>,4> samples;
        for(int j=0;j<SAMPLES;++j) {
            double times[4]={};
            for(int pass=0;pass<2;++pass) for(int pos=0;pos<4;++pos) {
                int k=(j+(pass?3-pos:pos))%4;
                times[k]+=timed(variants[k],input,work,v,rows,lda,start,n)/2;
            }
            for(int k=0;k<4;++k) samples[k].push_back(times[k]);
        }
        if(comma)std::cout<<","; comma=true;
        std::cout<<"{\"rows\":"<<rows<<",\"n\":"<<n<<",\"lda\":"<<lda<<",\"start\":"<<start<<",\"samples_us\":{";
        for(int k=0;k<4;++k) {
            if(k)std::cout<<","; std::cout<<"\""<<names[k]<<"\":[";
            for(std::size_t j=0;j<samples[k].size();++j) { if(j)std::cout<<","; std::cout<<samples[k][j]; }
            std::cout<<"]";
        }
        std::cout<<"}}";
    }
    std::cout<<"]";
}
'''
        template = template[:template.index("static void bench() {")]+bench+template[template.index("int main(int argc,char**)"):]
    config = numeric_config(shape.scalar_type)
    if shape.scalar_type=="float":
        template = re.sub(r"\bdouble\b","float",template)
        template = template.replace("static float max_abs_diff","static double max_abs_diff")
        template = template.replace("static float timed(","static double timed(").replace("float total=0","double total=0")
        template = template.replace("duration<float,std::micro>","duration<double,std::micro>")
        template = template.replace("std::array<std::vector<float>,4> samples","std::array<std::vector<double>,4> samples")
        template = template.replace("float times[4]","double times[4]").replace("std::vector<float> a,b","std::vector<double> a,b")
        template = template.replace("std::fabs(a-b)","std::fabs(double(a)-double(b))")
        template = template.replace("std::fabs(ref[i]-opt[i])","std::fabs(double(ref[i])-double(opt[i]))")
        template = template.replace("for (int pad : {0,1,2,3})","for (int pad : {0,1,2,3,4,5,6,7})")
        template = template.replace("for (int offset : {4,5,6,7})","for (int offset : {8,9,10,11,12,13,14,15})")
        template = template.replace("n-start >= 8","n-start >= 16").replace("* 1e-9","* 1e-5")
    replacements = {"ORIGINAL":original, "CANDIDATE":candidate, "ARGS":args,
                    "ATOL":repr(config["atol"]), "RTOL":repr(config["rtol"]), "SAMPLES":str(samples)}
    return re.sub(r"\b(ORIGINAL|CANDIDATE|ARGS|ATOL|RTOL|SAMPLES)\b", lambda m: replacements[m.group()], template)


def run_leading_vectors_job(engine, original, candidate, payload,*,scalar_bindings=None):
    plan = parse_leading_vectors_plan(payload)
    validate_benchmark_source(original, max_bytes=engine.max_code_bytes)
    expected = build_leading_vectors_candidate(original, plan)
    if candidate != expected:
        raise BenchmarkPolicyError("MVV candidate differs from regenerated plan output")
    from .row_portfolio_runner import run_row_portfolio
    return run_row_portfolio(engine,original,plan,scalar_bindings)


def _historical_leading_vectors_job(engine,original,candidate,plan,scalar_bindings=None):
    shape = analyze_leading_vectors(original,loop_offset=plan.loop_offset)
    config = numeric_config(shape.scalar_type)
    scenario=build_row_scenario(shape,plan.source_sha256,scalar_bindings)
    candidates = build_row_candidates(original, plan)
    alternatives = {v: candidates[v] for v in ("N1", "N4")}
    result = {"success": False, "validation_passed": False, "source_sha256": plan.source_sha256,
              "candidate_hashes": {v: hashlib.sha256(c.encode()).hexdigest() for v,c in candidates.items()},
              "numeric_policy": {"absolute_tolerance": config["atol"], "relative_tolerance": config["rtol"]},
              "scalar_type":shape.scalar_type,"vector_width":config["width"],
              "performance": [], "vectorization": [], "verification": [], "toolchain": {}}
    result['scenario']=scenario['contract'];result['scenario_sha256']=scenario['sha256']
    result["context"] = {"embedded":shape.embedded,"surrounding_loops":shape.context_loops,
                         "timing_scope":"whole_function","isolated_kernel_checked":shape.embedded}
    result["kernel_verification"] = []
    result["schema_version"] = 2
    result["environment"] = {
        "cpu_model":None,
        "affinity":sorted(os.sched_getaffinity(0)) if hasattr(os,"sched_getaffinity") else None,
        "cpu_quota":Path("/sys/fs/cgroup/cpu.max").read_text().strip() if Path("/sys/fs/cgroup/cpu.max").exists() else None,
    }
    if Path("/proc/cpuinfo").exists():
        model = re.search(r"^model name\s*:\s*(.+)$",Path("/proc/cpuinfo").read_text(),re.M)
        if model:
            result["environment"]["cpu_model"] = model.group(1)
    result["timing_protocol"] = {"samples":engine.performance_samples,"warmups":3,
        "calls_per_channel_per_sample":8,"order":"rotating forward and reverse",
        "cache":"warm; restore input outside timer", "matrix_offset_elements":5,"scalar_type":shape.scalar_type,
        "vector_storage":"std::vector", "includes":"whole function, guards and preparation if MVV"}
    compilers = (("GCC", "g++"), ("Clang", "clang++"))
    if any(shutil.which(binary) is None for _,binary in compilers):
        raise BenchmarkStageError("compile", "MVV verification requires GCC and Clang")
    with tempfile.TemporaryDirectory(prefix="isac-mvv-") as directory:
        cwd = Path(directory)
        if os.name == "posix" and engine.sandbox_uid is not None:
            os.chown(cwd, engine.sandbox_uid, engine.sandbox_gid or engine.sandbox_uid)
        def run(command, *, timeout=60, memory=1024*1024*1024, stage="compile"):
            completed = engine._run_process(command, cwd=cwd, timeout=timeout, memory_limit=memory, cpu_limit=timeout)
            if completed.returncode:
                raise BenchmarkStageError(stage, (completed.stderr or completed.stdout)[-2500:])
            return completed.stdout
        probe = cwd / "cpu.cpp"
        probe.write_text('int main(){return __builtin_cpu_supports("avx2")?0:1;}')
        run(["g++", str(probe), "-o", str(cwd/"cpu")])
        run([str(cwd/"cpu")], stage="cpu")
        wrapper = cwd / "wrapper.cpp"
        wrapper.write_text(_harness(original, candidate, shape, engine.performance_samples, alternatives=alternatives,scalar_bindings=scalar_bindings), encoding="utf-8")
        isolated_wrapper = None
        if shape.embedded:
            isolated = extract_leading_kernel(original,plan)
            isolated_plan, = discover_leading_vectors_plans(isolated)
            isolated_candidates = build_row_candidates(isolated,isolated_plan)
            isolated_wrapper = cwd / "isolated.cpp"
            isolated_wrapper.write_text(_harness(isolated,isolated_candidates["MVV"],analyze_leading_vectors(isolated),engine.performance_samples,
                alternatives={v:isolated_candidates[v] for v in ("N1","N4")},scalar_bindings=scalar_bindings),encoding="utf-8")
        for name, binary in compilers:
            result["toolchain"][name] = {"version": _version(binary), "flags": list(FLAGS)}
            sanitizer = cwd / f"{name}-sanitizer"
            run([binary, "-O1", "-mavx2", "-std=c++17", "-ffp-contract=off", "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-omit-frame-pointer", "-fno-pie", "-no-pie", str(wrapper), "-o", str(sanitizer)])
            sanitary = json.loads(run([str(sanitizer)], memory=None, stage="sanitizer"))
            exe = cwd / name
            run([binary, *FLAGS, str(wrapper), "-o", str(exe)])
            checked = json.loads(run([str(exe)], stage="correctness"))
            def decoded_verification(records):
                if not isinstance(records,list) or len(records)!=3 or {r.get("variant") for r in records} != set(ROW_VARIANTS):
                    raise BenchmarkStageError("correctness", "row verification matrix is incomplete")
                decoded = {r["variant"]:r["result"] for r in records}
                if any(r.get("verified") is not True or r.get("cases") != config["cases"]
                       or r.get("fast_cases",0)<=0 or r.get("fallback_cases",0)<=0 for r in decoded.values()):
                    raise BenchmarkStageError("correctness", "row verification coverage is incomplete")
                return decoded
            sanitary, checked = decoded_verification(sanitary), decoded_verification(checked)
            if isolated_wrapper:
                kernel_checks = {}
                for mode in ("optimized","asan_ubsan"):
                    isolated_exe = cwd / f"{name}-kernel-{mode}"
                    flags = FLAGS if mode=="optimized" else ("-O1","-mavx2","-std=c++17","-ffp-contract=off",
                        "-fsanitize=address,undefined","-fno-sanitize-recover=all","-fno-omit-frame-pointer","-fno-pie","-no-pie")
                    run([binary,*flags,str(isolated_wrapper),"-o",str(isolated_exe)])
                    kernel_checks[mode] = decoded_verification(json.loads(run([str(isolated_exe)],memory=None if mode=="asan_ubsan" else 1024*1024*1024,stage="kernel_correctness")))
                for variant in ROW_VARIANTS:
                    result["kernel_verification"].append({"compiler":name,"variant":variant,
                        **{mode:checks[variant] for mode,checks in kernel_checks.items()}})
            simd = {}
            for variant in ROW_VARIANTS:
                result["verification"].append({"compiler":name, "variant":variant,
                                                "optimized":checked[variant], "asan_ubsan":sanitary[variant]})
                src = cwd / f"candidate-{variant}.cpp"
                src.write_text(candidates[variant],encoding="utf-8")
                assembly = cwd / f"{name}-{variant}.s"
                run([binary, *FLAGS, "-S", str(src), "-o", str(assembly)])
                asm = assembly.read_text()
                suffix = "ps" if shape.scalar_type=="float" else "pd"
                operations = [op for op in ("vmul"+suffix, "vadd"+suffix, "vsub"+suffix) if re.search(r"\b"+op+r"\b[^\n]*%ymm",asm)]
                if len(operations) != 3 or re.search(r"\bvfm(?:add|sub)\w*",asm):
                    raise BenchmarkStageError("simd", f"{variant}: AVX2 dot/update instructions missing or unexpected FMA")
                simd[variant] = {"status":"explicit_simd", "instructions":operations, "width":config["width"]}
            reporter = CompilerReportEngine(sandbox_uid=engine.sandbox_uid, sandbox_gid=engine.sandbox_gid)
            report_flags = ("-fopt-info-vec-all",) if name=="GCC" else ("-Rpass=loop-vectorize","-Rpass-missed=loop-vectorize")
            reporter.compilers = [(name,binary,(*FLAGS,*report_flags))]
            baseline, = reporter.analyze(original)
            if not baseline.compile_ok:
                raise BenchmarkStageError("compiler_report", baseline.compile_error)
            result["vectorization"].append({"compiler": name, "baseline": {"status": "see_loop_remarks", "report": asdict(baseline)},
                                           "candidates": simd})
            # Timings use the production candidate without verification counters.
            timed_source = cwd / "timed.cpp"
            timed_source.write_text(_harness(original, candidate, shape, engine.performance_samples, instrument=False, alternatives=alternatives,scalar_bindings=scalar_bindings), encoding="utf-8")
            timed_exe = cwd / f"{name}-timed"
            run([binary, *FLAGS, str(timed_source), "-o", str(timed_exe)])
            measurements = json.loads(run([str(timed_exe),"bench"], stage="benchmark"))
            for measurement in measurements:
                samples = measurement.pop("samples_us")
                for variant in ROW_VARIANTS:
                    row = {"compiler":name, "variant":variant, **measurement,
                           "preparation_in_timing":variant=="MVV",
                           "original_samples_us":samples["original"], "optimized_samples_us":samples[variant]}
                    try:
                        stats = summarize_paired_timings(samples["original"],samples[variant])
                    except ValueError:
                        row.update(valid=False,gain_status="timer_resolution")
                    else:
                        row.update(valid=True, **stats, original_us=stats["original_median_us"], candidate_us=stats["optimized_median_us"],
                            gain_status="clock_limited" if min(stats["original_median_us"],stats["optimized_median_us"])<1 else
                            "unstable" if stats["speedup_cv"]>0.10 else
                            "confirmed_gain" if stats["speedup_ci_low"]>1 else "no_confirmed_gain")
                    result["performance"].append(row)
    result["selection"] = select_row_candidate(result["performance"],ROW_VARIANTS)
    selected = result["selection"]["selected_variant"]
    for report in result["vectorization"]:
        report["candidate"] = report["candidates"].get(selected,{"status":"original_retained"})
    result.update(success=True, validation_passed=True)
    return result
