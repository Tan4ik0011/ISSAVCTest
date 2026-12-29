import hashlib
import json
from pathlib import Path
import pytest
from Backend.numeric_discovery import CompilationContext, discover_numeric_loops, build_compiler_tuning_candidate


def inventory(tmp_path, source):
    p = tmp_path / "input.cpp"
    p.write_bytes(source.encode())
    return source.encode(), discover_numeric_loops(p, CompilationContext(("-x","c++","-std=c++17"),str(tmp_path)))


def test_namespaces_overloads_methods_while_and_do(tmp_path):
    raw, inv = inventory(tmp_path, '''namespace study {
void kernel(double* a, int n) { for(int i=0;i<n;++i) a[i]*=2; }
void kernel(float* a, int n) { int j=0; while(j<n) { a[j]+=3; ++j; } }
struct M { void f(double* a, int n) { int k=0; if(n>0) do { a[k]-=4; ++k; } while(k<n); } };
}''')
    assert inv["parse_success"]
    assert inv["loop_count"] == 3 and inv["candidate_count"] == 3
    assert len({v["id"] for v in inv["loops"]}) == 3
    assert {v["function"] for v in inv["loops"]} == {"study::kernel", "study::M::f"}
    candidate = build_compiler_tuning_candidate(raw, inv)
    assert candidate.count(b"#pragma GCC unroll 4") == 3
    assert b"ivdep" not in candidate and b"restrict" not in candidate


def test_pointer_iteration_and_reference_elements_are_discovered(tmp_path):
    _,inv=inventory(tmp_path,'''void f(double*a,int n){for(double*p=a;p<a+n;++p)*p=*p*2.0;}
void g(double(&a)[8]){for(double&x:a)x*=0.5;}''')
    assert inv["parse_success"] and inv["candidate_count"]==2
    assert {m.get("access_kind") for l in inv["loops"] for m in l["memory_references"]}>={"pointer_dereference","reference_lvalue"}


def test_real_compile_context_and_failed_parse(tmp_path):
    inc = tmp_path / "include"; inc.mkdir()
    (inc / "data.h").write_text("typedef double element;\n")
    p = tmp_path / "source.cpp"
    p.write_text('#include "data.h"\nvoid f(element* a){for(int i=0;i<LIMIT;++i)a[i]+=1;}')
    db = tmp_path / "compile_commands.json"
    db.write_text(json.dumps([{"directory":str(tmp_path), "file":"source.cpp", "arguments":["clang++","-std=c++17","-Iinclude","-DLIMIT=16","-c","source.cpp","-o","source.o"]}]))
    ctx = CompilationContext.from_database(p, db)
    assert discover_numeric_loops(p, ctx)["candidate_count"] == 1
    bad = discover_numeric_loops(p, CompilationContext(("-x","c++"),str(tmp_path)))
    assert not bad["parse_success"] and bad["loops"] == []


def test_nested_loops_and_context_calls_are_visible(tmp_path):
    raw, inv = inventory(tmp_path, '''void trace(double);
void f(double* a, int n) { trace(1); for(int r=0;r<n;++r) {
for(int c=0;c<n;++c) { if(c%2) a[r*n+c] *= 2; trace(a[r*n+c]); }
} trace(2); }''')
    assert inv["loop_count"] == 2
    assert inv["candidate_count"] == 1
    leaf = inv["loops"][1]
    assert leaf["branches"] == 1 and "trace" in leaf["calls"]
    assert leaf["custom_rewrite_legality"] == "not_proven"
    candidate = build_compiler_tuning_candidate(raw, inv)
    assert candidate.count(b"#pragma clang loop") == 1
    assert candidate.count(b"trace(") == raw.count(b"trace(")


def test_stale_source_and_existing_pragma(tmp_path):
    raw, inv = inventory(tmp_path,"void f(double* a,int n){for(int i=0;i<n;++i)a[i]+=1;}")
    with pytest.raises(ValueError, match="stale"):
        build_compiler_tuning_candidate(raw+b" ",inv)
    with pytest.raises(ValueError, match="unoffered"):
        build_compiler_tuning_candidate(raw,inv,selected_starts=(0,))
    raw, inv = inventory(tmp_path,"void f(double* a,int n){\n#pragma clang loop unroll(disable)\n/* keep */\nfor(int i=0;i<n;++i)a[i]+=1;}")
    with pytest.raises(ValueError, match="existing loop pragma"):
        build_compiler_tuning_candidate(raw,inv)
