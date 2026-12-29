"""Ordinary bounded C++ probe bodies under the existing isolated runner."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.benchmarker import BenchmarkEngine
from Backend.candidate_patch import PatchRejected, function_contract, validate_candidate
from Backend.numerical_contract import STRICT_FLAGS
from eval.tsvc151.cpp_probe_tools import (
    ARRAYS,
    body_tokens,
    validate_request,
    without_comments,
)
from eval.tsvc151.experiment_native import _compiler

KERNEL_HEADERS = ("immintrin.h", "cstdint", "cstddef", "cstring")
KERNEL_PREFIX = "".join("#include <" + name + ">\n" for name in KERNEL_HEADERS)


def definition(body):
    return (
        "void probe(float* a,float* b,float* c,float* d,float* e,float* f,int n)"
        "{using real_t = float;\n" + body + "\n}"
    )


def validate_bodies(request):
    # AST/policy validation happens only here, inside the isolated runner.
    for body in (request["original"], request["proposed"]):
        source = KERNEL_PREFIX + definition(without_comments(body))
        diagnostics = validate_candidate(source, source)
        if diagnostics:
            # Incomplete recovery ASTs cannot establish absence of writes.
            # Actual GCC/Clang compilation supplies diagnostics, execution remains blocked.
            raise PatchRejected("Kernel AST validation failed: " + "\n".join(diagnostics))
        if not observable_writes(source):
            return False
    return True


def observable_writes(source):
    """Conservative syntactic write witness; does not prove semantic relevance."""
    _, function, _ = function_contract(source)
    nodes = list(function.walk_preorder())
    aliases = set(ARRAYS)
    for _ in range(len(nodes)):
        added = {
            node.spelling
            for node in nodes
            if node.kind.name == "VAR_DECL"
            and node.type.kind.name == "POINTER"
            and any(
                child.kind.name == "DECL_REF_EXPR" and child.spelling in aliases
                for child in node.walk_preorder()
            )
        } - aliases
        if not added:
            break
        aliases.update(added)

    def memory_lvalue(node):
        tokens = [token.spelling for token in node.get_tokens()]
        return bool(set(tokens) & aliases) and ("[" in tokens or "*" in tokens)

    raw = source.encode()
    for node in nodes:
        children = list(node.get_children())
        if (
            node.kind.name in {"BINARY_OPERATOR", "COMPOUND_ASSIGNMENT_OPERATOR"}
            and len(children) == 2
        ):
            between = raw[
                children[0].extent.end.offset : children[1].extent.start.offset
            ].decode()
            between = re.sub(r"//[^\n]*|/\*.*?\*/", "", between, flags=re.S).strip()
            if (
                between == "=" or node.kind.name == "COMPOUND_ASSIGNMENT_OPERATOR"
            ) and memory_lvalue(children[0]):
                return True
        if node.kind.name == "UNARY_OPERATOR":
            # In *a++, the ++ belongs to child a++, not to the dereference.
            # Only the direct operation may witness an update of its operand.
            direct = [
                token.spelling
                for token in node.get_tokens()
                if not any(
                    child.extent.start.offset <= token.extent.start.offset
                    and token.extent.end.offset <= child.extent.end.offset
                    for child in children
                )
            ]
            if (
                any(op in direct for op in ("++", "--"))
                and len(children) == 1
                and memory_lvalue(children[0])
            ):
                return True
        if node.kind.name == "CALL_EXPR" and (
            node.spelling in {"memcpy", "memmove", "memset"}
            or re.fullmatch(
                r"_mm(?:256)?_(?:store[a-z0-9_]*|maskstore[a-z0-9_]*)", node.spelling
            )
        ):
            arguments = list(node.get_arguments())
            if arguments and any(
                token.spelling in aliases for token in arguments[0].get_tokens()
            ):
                return True
    return False


def probe_source(request):
    request = validate_request(request)
    declarations = "\n".join(
        "namespace "
        + name
        + " {\n__attribute__((noinline)) "
        + definition(request[name])
        + "\n}"
        for name in ("original", "proposed")
    )
    explicit = []
    for index, row in enumerate(request["inputs"]):
        lines = [f"State state({row['n']}); state.fill(0);"]
        for j, name in enumerate(ARRAYS):
            if name in row:
                values = ",".join("0x" + v + "u" for v in row[name])
                lines += [
                    f"uint32_t {name}[] = {{{values}}};",
                    f"for(int i=0;i<state.n;++i) state.v[{j}][i]=value({name}[i]);",
                ]
        lines += [f'test(state,"explicit",{index});']
        explicit.append("{\n" + "\n".join(lines) + "\n}")
    return (
        KERNEL_PREFIX
        + """
#include <cmath>
#include <cfenv>
#include <cstdio>
#include <vector>
#include <array>
"""
        + declarations
        + """
uint32_t bits(float x){uint32_t u;std::memcpy(&u,&x,4);return u;}
float value(uint32_t u){float x;std::memcpy(&x,&u,4);return x;}
constexpr uint32_t edges[]={0,0x80000000u,0x3f800000u,0xbf800000u,
0x00800000u,1,0x80000001u,0x7f7fffffu,0xff7fffffu,0x7f800000u,
0xff800000u,0x7fc00000u,0x7f800001u,0x3f000000u,0x40000000u,0xc0000000u};
struct State {
 int n;std::array<std::vector<float>,6> v;
 explicit State(int size):n(size){for(auto& a:v)a.resize(size);}
 void fill(unsigned p){for(int j=0;j<6;++j)for(int i=0;i<n;++i){
  unsigned k=j<3?((p>>(4*j))&15u):((p+unsigned(3*j))&15u);
  if(p>=4096)k=(p+unsigned(i)+unsigned(3*j))&15u;
  v[j][i]=value(edges[k]);}}
};
unsigned tested=0,differences=0;bool printed=false;
void test(const State& input,const char* origin,int explicit_index){
 State reference=input,candidate=input;
 original::probe(reference.v[0].data(),reference.v[1].data(),reference.v[2].data(),
 reference.v[3].data(),reference.v[4].data(),reference.v[5].data(),input.n);
 proposed::probe(candidate.v[0].data(),candidate.v[1].data(),candidate.v[2].data(),
 candidate.v[3].data(),candidate.v[4].data(),candidate.v[5].data(),input.n);
 unsigned local=0;
 for(int a=0;a<6;++a)for(int i=0;i<input.n;++i){
  float x=reference.v[a][i],y=candidate.v[a][i];
  bool equal=(std::isnan(x)&&std::isnan(y))||bits(x)==bits(y);
  if(!equal){++local;if(!printed){printed=true;
   std::printf("counterexample %s %d %d %c %d %08x %08x\\n",origin,explicit_index,
    input.n,'a'+a,i,bits(x),bits(y));
   for(int j=0;j<6;++j){std::printf("input %c",'a'+j);
    for(float val:input.v[j])std::printf(" %08x",bits(val));std::printf("\\n");}
  }}
 }
 differences+=local;++tested;
 if(explicit_index>=0)std::printf("explicit %d %u\\n",explicit_index,local);
}
int main(){std::fesetround(FE_TONEAREST);
 _mm_setcsr(_mm_getcsr()&~((1u<<15)|(1u<<6)));
 for(int n:{40,80}){
  State joint(n);for(auto& a:joint.v)for(float& x:a)x=0.0f;
  for(int i=0;i<n;++i){joint.v[0][i]=value(0x80000000u);joint.v[2][i]=1.0f;}
  test(joint,"joint_inactive_zero",-1);
  for(auto& a:joint.v)for(float& x:a)x=0.0f;
  for(int i=0;i<n;++i){joint.v[3][i]=value(0x80000000u);joint.v[4][i]=1.0f;}
  test(joint,"joint_unary_zero",-1);
  for(unsigned p=0;p<4160;++p){State s(n);s.fill(p);test(s,"standard",-1);}
 }
"""
        + "\n".join(explicit)
        + """
 std::printf("tested %u differences %u\\n",tested,differences);
}
"""
    )


def parse_counterexample(output):
    match = re.search(
        r"counterexample (\w+) (-?\d+) (\d+) ([a-f]) (\d+) (\w+) (\w+)", output
    )
    if not match:
        return None
    origin, explicit_index, n, array, index, expected, actual = match.groups()
    state = {"n": int(n)}
    for name, values in re.findall(r"(?m)^input ([a-f]) ([0-9a-f ]+)$", output):
        state[name] = values.split()
    if set(state) != {"n", *ARRAYS} or any(len(state[a]) != int(n) for a in ARRAYS):
        raise RuntimeError("Native counterexample input state incomplete")
    return {
        "origin": origin,
        "explicit_index": int(explicit_index),
        "array": array,
        "index": int(index),
        "expected_bits": expected,
        "actual_bits": actual,
        "inputs": [state],
    }


def run_probe(request):
    request = validate_request(request)
    if body_tokens(request["original"]) == body_tokens(request["proposed"]):
        return {
            "status": "non_distinguishing_hypothesis",
            "executed": False,
            "proof": False,
        }
    policy_error = None
    try:
        if not validate_bodies(request):
            return {
                "status": "non_observable_hypothesis",
                "executed": False,
                "proof": False,
                "error": "Both C++ bodies must write at least one backing array a..f. "
                "A computed but unused scalar/vector is not an experiment output.",
            }
    except PatchRejected as error:
        # Compile-only diagnostics remain useful for unresolved/bad signatures.
        # No executable is run unless the independent AST policy passed.
        policy_error = str(error)
    code = probe_source(request)
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002)
    reports = []
    with tempfile.TemporaryDirectory(prefix="isac-cpp-probe-") as temp:
        directory = Path(temp)
        os.chown(directory, 10002, 10002)
        source = directory / "probe.cpp"
        source.write_text(code, encoding="utf-8")
        for executable in ("g++", "clang++"):
            compiler, version = _compiler(executable)
            binary = directory / executable.replace("+", "p")
            flags = (
                *STRICT_FLAGS,
                "-fsanitize=address,undefined",
                "-fno-sanitize-recover=all",
                "-fno-omit-frame-pointer",
                "-fno-pie",
                "-no-pie",
            )
            try:
                compiled = engine._run_process(
                    [compiler, *flags, str(source), "-o", str(binary)],
                    cwd=directory,
                    timeout=30,
                    memory_limit=1024**3,
                    cpu_limit=25,
                )
            except subprocess.TimeoutExpired:
                reports.append(
                    {
                        "compiler": compiler,
                        "status": "compile_timeout",
                        "flags": list(flags),
                    }
                )
                continue
            report = {
                "compiler": compiler,
                "version": version,
                "flags": list(flags),
                "compile_returncode": compiled.returncode,
                "diagnostics": compiled.stderr[:16000],
            }
            if not compiled.returncode and policy_error is None:
                try:
                    run = engine._run_process(
                        [str(binary)],
                        cwd=directory,
                        timeout=12,
                        memory_limit=None,
                        cpu_limit=10,
                    )
                    report.update(
                        returncode=run.returncode,
                        stderr=run.stderr[:16000],
                        output=run.stdout[:20000],
                    )
                    sanitizer_kind = (
                        "address"
                        if "AddressSanitizer" in run.stderr
                        else "undefined"
                        if (
                            "runtime error:" in run.stderr
                            or "UndefinedBehaviorSanitizer" in run.stderr
                        )
                        else None
                    )
                    if run.returncode or sanitizer_kind is not None:
                        report["status"] = (
                            "memory_error"
                            if sanitizer_kind is not None
                            else "execution_failed"
                        )
                        report["sanitizer_kind"] = sanitizer_kind
                        report["location"] = (
                            "proposed"
                            if "proposed::probe" in run.stderr
                            else "original"
                            if "original::probe" in run.stderr
                            else "unknown"
                        )
                    else:
                        counts = re.search(r"tested (\d+) differences (\d+)", run.stdout)
                        if not counts:
                            raise RuntimeError("Probe process omitted completion counters")
                        report.update(
                            tested=int(counts[1]),
                            differences=int(counts[2]),
                            counterexample=parse_counterexample(run.stdout),
                        )
                        report["explicit_results"] = [
                            {
                                "input_index": int(i),
                                "differences": int(d),
                                "passed": int(d) == 0,
                                "inputs": [request["inputs"][int(i)]],
                            }
                            for i, d in re.findall(
                                r"(?m)^explicit (\d+) (\d+)$", run.stdout
                            )
                        ]
                except subprocess.TimeoutExpired:
                    report["status"] = "execution_timeout"
            reports.append(report)
    complete = all("differences" in r for r in reports)
    differs = any(r.get("differences", 0) > 0 for r in reports)
    status = (
        "memory_error"
        if any(r.get("status") == "memory_error" for r in reports)
        else "compile_failed"
        if any(r.get("compile_returncode", 1) != 0 for r in reports)
        else "policy_rejected"
        if policy_error is not None
        else "counterexample"
        if complete and differs
        else "no_counterexample"
        if complete
        else "experiment_failed"
    )
    return {
        "status": status,
        "executed": any("returncode" in r for r in reports),
        "proof": False,
        "claim": request["claim"],
        "policy_error": policy_error,
        "reports": reports,
        "source_sha256": hashlib.sha256(code.encode()).hexdigest(),
        "scope": "Float32, six disjoint tight arrays a..f, n40/80. 8324 boundary/mixed "
        "states plus explicit inputs. Not whole-TSVC equivalence or a memory-alias proof.",
        "explicit_input_count": len(request["inputs"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    if os.name != "posix" or os.environ.get("LLM_ENABLED") != "0":
        raise RuntimeError("Use existing isolated runner")
    request = json.loads((output / "request.json").read_text("utf-8"))
    request = validate_request(request)
    (output / "probe.cpp").write_text(probe_source(request), encoding="utf-8")
    result = run_probe(request)
    result["request_sha256"] = hashlib.sha256(
        json.dumps(request, sort_keys=True).encode()
    ).hexdigest()
    result["tool_implementation_sha256"] = hashlib.sha256(
        Path(__file__).read_bytes()
    ).hexdigest()
    write_json(output / "result.json", result)


if __name__ == "__main__":
    main()
