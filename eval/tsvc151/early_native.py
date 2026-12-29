"""Runner-only scalar/SIMD differential probes and compiler-backed availability."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.benchmarker import BenchmarkEngine
from Backend.numerical_contract import STRICT_FLAGS
from eval.tsvc151.early_tools import validate_hypothesis
from eval.tsvc151.experiment_native import _compiler
from eval.tsvc151.experiment_native import lookup as header_lookup

PATTERNS = {
    "float": [
        "0",
        "80000000",
        "3f800000",
        "bf800000",
        "00800000",
        "00000001",
        "80000001",
        "7f7fffff",
        "ff7fffff",
        "7f800000",
        "ff800000",
        "7fc00000",
        "7f800001",
        "3f000000",
        "40000000",
        "c0000000",
    ],
    "double": [
        "0",
        "8000000000000000",
        "3ff0000000000000",
        "bff0000000000000",
        "0010000000000000",
        "1",
        "8000000000000001",
        "7fefffffffffffff",
        "ffefffffffffffff",
        "7ff0000000000000",
        "fff0000000000000",
        "7ff8000000000000",
        "7ff0000000000001",
        "3fe0000000000000",
        "4000000000000000",
        "c000000000000000",
    ],
}


def hypothesis_source(request):
    request = validate_hypothesis(request)
    dtype, kind = request["dtype"], request["kind"]
    lanes = 1 if kind == "scalar" else (8 if dtype == "float" else 4)
    integer = "uint32_t" if dtype == "float" else "uint64_t"
    patterns = ",".join("0x" + value + "ULL" for value in PATTERNS[dtype])
    bodies = {}
    for name in ("original", "proposed"):
        body = request[name]
        if kind == "scalar":
            body = f"T x=X[0],y=Y[0],z=Z[0]; out[0]=({body});"
            args = "const T* X,const T* Y,const T* Z,T* out"
        else:
            args = "const T* x,const T* y,const T* z,T* out"
        bodies[name] = f"__attribute__((noinline)) void {name}({args}) {{ {body} }}"
    explicit = []
    for row in request["inputs"]:
        for coordinate in ("x", "y", "z"):
            values = ",".join("0x" + value + "ULL" for value in row[coordinate])
            explicit.append(f"U {coordinate}_bits[] = {{{values}}};")
        explicit.append(
            "for(int lane=0;lane<LANES;++lane) {x[lane]=value(x_bits[lane]);"
            "y[lane]=value(y_bits[lane]);z[lane]=value(z_bits[lane]);}"
            'test(x,y,z,"explicit");'
        )
    explicit_code = "\n".join(
        "{" + "\n".join(explicit[i : i + 4]) + "}" for i in range(0, len(explicit), 4)
    )
    return f"""#include <immintrin.h>
#include <cmath>
#include <cfenv>
#include <cstdint>
#include <cstring>
#include <cstdio>
using T={dtype}; using U={integer}; constexpr int LANES={lanes};
{bodies["original"]}
{bodies["proposed"]}
U bits(T x) {{ U u; std::memcpy(&u,&x,sizeof u); return u; }}
T value(U bits) {{ T x; std::memcpy(&x,&bits,sizeof x); return x; }}
unsigned cases=0,differences=0;
void print_input(const char* name,const T* values) {{
 std::printf("%s",name);
 for(int i=0;i<LANES;++i) std::printf(" %llx",(unsigned long long)bits(values[i]));
 std::printf("\\n");
}}
void test(const T* x,const T* y,const T* z,const char* origin) {{
 alignas(32) T expected[LANES],actual[LANES];
 std::memcpy(expected,z,sizeof expected); std::memcpy(actual,z,sizeof actual);
 original(x,y,z,expected); proposed(x,y,z,actual);
 unsigned case_differences=0;
 for(int lane=0;lane<LANES;++lane) {{
  T a=expected[lane],b=actual[lane];
  bool equal=(std::isnan(a) && std::isnan(b)) || bits(a)==bits(b);
  if(!equal) {{
   if(origin[0]=='e' && case_differences==0)
    std::printf("explicit_failure %u %d %llx %llx\\n",cases,lane,
        (unsigned long long)bits(a),(unsigned long long)bits(b));
   ++case_differences;
  }}
  if(!equal && differences++==0) {{
   std::printf("counterexample %u %d %s %llx %llx\\n",cases,lane,origin,
       (unsigned long long)bits(a),(unsigned long long)bits(b));
   print_input("x",x); print_input("y",y); print_input("z",z);
  }}
 }}
 if(origin[0]=='e') std::printf("explicit_test %u %u\\n",cases,case_differences);
 ++cases;
}}
int main() {{
 _mm_setcsr(_mm_getcsr() & ~((1u<<15)|(1u<<6)));
 std::fesetround(FE_TONEAREST);
 U patterns[] = {{{patterns}}};
 alignas(32) T x[LANES],y[LANES],z[LANES];
 for(int i=0;i<16;++i) for(int j=0;j<16;++j) for(int k=0;k<16;++k) {{
  for(int lane=0;lane<LANES;++lane) {{
   x[lane]=value(patterns[i]); y[lane]=value(patterns[j]);z[lane]=value(patterns[k]);
  }}
  test(x,y,z,"standard");
  if(LANES>1) {{
   for(int lane=0;lane<LANES;++lane) {{
    x[lane]=value(patterns[(i+lane)%16]);
    y[lane]=value(patterns[(j+lane*3)%16]);z[lane]=value(patterns[(k+lane*5)%16]);
   }}
   test(x,y,z,"standard_mixed_lanes");
  }}
 }}
{explicit_code}
 std::printf("tested %u differences %u\\n",cases,differences);
}}
"""


def _counterexample(output, dtype):
    match = re.search(
        r"counterexample (\d+) (\d+) (\w+) (\w+) (\w+)\n"
        r"x ([0-9a-f ]+)\ny ([0-9a-f ]+)\nz ([0-9a-f ]+)\n",
        output,
    )
    if not match:
        return None
    width = 8 if dtype == "float" else 16
    return {
        "case_index": int(match[1]),
        "lane": int(match[2]),
        "origin": match[3],
        "expected_bits": match[4].zfill(width),
        "actual_bits": match[5].zfill(width),
        "inputs": [
            {
                name: [value.zfill(width) for value in match[i].split()]
                for i, name in ((6, "x"), (7, "y"), (8, "z"))
            }
        ],
    }


def _explicit_results(output, request):
    width = 8 if request["dtype"] == "float" else 16
    failures = {
        int(case): {
            "lane": int(lane),
            "expected_bits": expected.zfill(width),
            "actual_bits": actual.zfill(width),
        }
        for case, lane, expected, actual in re.findall(
            r"explicit_failure (\d+) (\d+) (\w+) (\w+)", output
        )
    }
    rows = []
    for index, (case, differences) in enumerate(
        re.findall(r"explicit_test (\d+) (\d+)", output)
    ):
        rows.append(
            {
                "input_index": index,
                "case_index": int(case),
                "differences": int(differences),
                "passed": int(differences) == 0,
                "first_mismatch": failures.get(int(case)),
                "inputs": [request["inputs"][index]],
            }
        )
    return rows


def hypothesis(request):
    request = validate_hypothesis(request)
    code = hypothesis_source(request)
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002)
    reports = []
    with tempfile.TemporaryDirectory(prefix="isac-early-probe-") as temp:
        directory = Path(temp)
        os.chown(directory, 10002, 10002)
        source = directory / "probe.cpp"
        source.write_text(code, encoding="utf-8")
        for executable in ("g++", "clang++"):
            compiler, version = _compiler(executable)
            target = directory / executable.replace("+", "p")
            command = [compiler, *STRICT_FLAGS, str(source), "-o", str(target)]
            compiled = engine._run_process(
                command, cwd=directory, timeout=30, memory_limit=1024**3, cpu_limit=30
            )
            report = {
                "compiler": compiler,
                "version": version,
                "flags": list(STRICT_FLAGS),
                "compile_returncode": compiled.returncode,
                "diagnostics": compiled.stderr[:12000],
            }
            if not compiled.returncode:
                run = engine._run_process(
                    [str(target)],
                    cwd=directory,
                    timeout=5,
                    memory_limit=128 * 1024**2,
                    cpu_limit=3,
                )
                report.update(
                    returncode=run.returncode,
                    output=run.stdout[:8000],
                    stderr=run.stderr[:2000],
                )
                counts = re.search(r"tested (\d+) differences (\d+)", run.stdout)
                if counts and not run.returncode:
                    report.update(tested=int(counts[1]), differences=int(counts[2]))
                example = _counterexample(run.stdout, request["dtype"])
                if example:
                    report["counterexample"] = example
                report["explicit_results"] = _explicit_results(run.stdout, request)
            reports.append(report)
    complete = all("differences" in row for row in reports)
    differences = any(row.get("differences", 0) > 0 for row in reports)
    compiled = all(row["compile_returncode"] == 0 for row in reports)
    return {
        "status": "counterexample"
        if differences
        else (
            "no_counterexample"
            if complete
            else ("compile_failed" if not compiled else "experiment_failed")
        ),
        "executed": compiled,
        "proof": False,
        "claim": request["claim"],
        "reports": reports,
        "source_sha256": hashlib.sha256(code.encode()).hexdigest(),
        "scope": "4096 scalar or 8192 SIMD boundary combinations plus explicit inputs; "
        "not all inputs; signed zeros distinguished; NaN payload/fenv excluded",
        "explicit_input_count": len(request["inputs"]),
    }


def availability_source(name, signature):
    """Compile a real call, not a mere address that could hide target restrictions."""
    marker = name + "("
    normalized = re.sub(r"\s+\(", "(", signature)
    if marker not in normalized or signature.lstrip().startswith("#define"):
        # The immediate-bearing comparison is a Clang macro with documented args.
        if name in {"_mm256_cmp_ps", "_mm256_cmp_pd"}:
            vector = "__m256" if name.endswith("ps") else "__m256d"
            arguments = [vector + "{}", vector + "{}", "0"]
        else:
            return None
    else:
        params = normalized.rsplit(marker, 1)[1].split(")", 1)[0].split(",")
        arguments = []
        for param in params:
            param = re.sub(
                r"\b(?:const|volatile|__restrict|__restrict__)\b", "", param
            ).strip()
            if param in {"", "void"}:
                continue
            match = re.fullmatch(
                r"(__m(?:128|256|512)[a-z0-9]*|__mmask\d+|float|double|int|unsigned int|"
                r"long long|short|char|void)\s*(\*)?\s*[_a-zA-Z]\w*",
                param,
            )
            if not match:
                return None
            dtype, pointer = match.groups()
            arguments.append("(" + dtype + "*)nullptr" if pointer else dtype + "{}")
    return (
        "#include <immintrin.h>\n__attribute__((used,noinline)) auto isac_probe() {\n"
        "return " + name + "(" + ", ".join(arguments) + ");\n}\n"
    )


def lookup(request):
    result = header_lookup(request)
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002)
    with tempfile.TemporaryDirectory(prefix="isac-early-reference-") as temp:
        directory = Path(temp)
        os.chown(directory, 10002, 10002)
        for report in result["reports"]:
            report["flags"] = list(STRICT_FLAGS)
            if not report["entries"]:
                report["availability"] = "not_found"
                continue
            source = next(
                (
                    value
                    for entry in report["entries"]
                    if (value := availability_source(request["name"], entry["signature"]))
                ),
                None,
            )
            if source is None:
                report.update(
                    availability="unknown", reason="No safe typed-call probe available"
                )
                continue
            path = directory / "availability.cpp"
            path.write_text(source, encoding="utf-8")
            compiled = engine._run_process(
                [
                    report["compiler"],
                    *STRICT_FLAGS,
                    "-c",
                    str(path),
                    "-o",
                    str(directory / "availability.o"),
                ],
                cwd=directory,
                timeout=30,
                memory_limit=1024**3,
                cpu_limit=30,
            )
            target_error = re.search(
                r"target specific option mismatch|requires target feature|"
                r"needs target feature|"
                r"without '(?:avx|fma)|requires .*(?:avx|fma)|needs .*(?:avx|fma)",
                compiled.stderr,
                re.IGNORECASE,
            )
            report.update(
                availability="available"
                if not compiled.returncode
                else ("unavailable" if target_error else "unknown"),
                availability_probe={
                    "source": source,
                    "compile_returncode": compiled.returncode,
                    "diagnostics": compiled.stderr[:12000],
                },
            )
    states = {r["availability"] for r in result["reports"]}
    result["availability"] = (
        "available"
        if states == {"available"}
        else (
            "unavailable"
            if "unavailable" in states
            else ("not_found" if states == {"not_found"} else "unknown")
        )
    )
    result["scope"] = (
        "Actual compiler headers and typed call under STRICT_FLAGS; "
        "availability applies to this call/immediates, not arbitrary arguments"
    )
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    if os.name != "posix" or os.environ.get("LLM_ENABLED") != "0":
        raise RuntimeError("Experiments require the existing isolated Linux runner")
    request = json.loads((output / "request.json").read_text(encoding="utf-8"))
    if request.get("tool") == "hypothesis":
        value = {key: item for key, item in request.items() if key != "tool"}
        code = hypothesis_source(value)
        (output / "probe.cpp").write_text(code, encoding="utf-8")
        result = hypothesis(value)
    elif request.get("tool") == "lookup":
        result = lookup(request)
    else:
        raise ValueError("Unknown tool")
    result["request_sha256"] = hashlib.sha256(
        json.dumps(request, sort_keys=True).encode()
    ).hexdigest()
    result["tool_implementation_sha256"] = hashlib.sha256(
        Path(__file__).read_bytes()
    ).hexdigest()
    write_json(output / "result.json", result)


if __name__ == "__main__":
    main()
