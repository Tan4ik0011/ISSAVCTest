"""Compare both distributions of the normalized TSVC s212 with its original."""
import json
import os
import subprocess
import tempfile
from pathlib import Path

from Backend.analysis_pipeline import AnalysisPipeline
from Backend.analyzer import setup_clang

CHECK = """
#include <array>
#include <cstdio>
#include <cstring>
float *a,*b,*c,*d,tsvc_observed_scalar;
float s212(int,void*);
float candidate(int,void*);
using Buffers = std::array<std::array<float, 129>,4>;
void bind_arrays(Buffers &v) {
    a=v[0].data(); b=v[1].data(); c=v[2].data(); d=v[3].data();
}
int main() {
    for(int n: {0,1,2,3,4,8,17,32,65,129}) {
        Buffers ref;
        for(int i=0;i<129;++i) {
            ref[0][i]=1+i; ref[1][i]=0; ref[2][i]=2; ref[3][i]=1;
        }
        auto out=ref;
        bind_arrays(ref); tsvc_observed_scalar=-1; float r=s212(n,nullptr);
        float obs=tsvc_observed_scalar;
        bind_arrays(out); tsvc_observed_scalar=-1; float v=candidate(n,nullptr);
        bool ok=r==v && obs==tsvc_observed_scalar;
        for(int k=0;k<4;++k) ok &= !std::memcmp(ref[k].data(),out[k].data(),129*sizeof(float));
        std::printf("%d %d %.0f %.0f\\n", n,ok,ref[1][0],out[1][0]);
    }
}
"""


def run(*args):
    return subprocess.run(args, capture_output=True, text=True, check=True).stdout


def experiment():
    setup_clang()
    source = Path("/corpus/s212.cpp").read_text().split("// ISAC_TSVC_KERNEL_BEGIN\n")[1]
    source = "extern float *a,*b,*c,*d,tsvc_observed_scalar;\n" + source
    path = Path("source.cpp").resolve()
    path.write_text(source)
    flags = ["clang++", "-std=c++17", "-O3", "-march=native", "-ffp-contract=off"]
    run(*flags, "-c", str(path), "-o", "original.o")
    Path("check.cpp").write_text(CHECK)
    start = source.index("for (")
    end = source.index("}", start) + 1
    header, body = source[start:end-1].split("{")
    first, second = body.strip().splitlines()
    results = {}
    for order, statements in [("a_then_b", [first, second]), ("b_then_a", [second, first])]:
        loops = [header + "{\n    " + statement.strip() + "\n}" for statement in statements]
        edited = source[:start] + "\n".join(loops) + source[end:]
        verification = AnalysisPipeline()._verify_rewrite(source, edited, path)
        Path("edited.cpp").write_text(edited)
        run(*flags, "-Ds212=candidate", "-c", "edited.cpp", "-o", "edited.o")
        run(*flags, "original.o", "edited.o", "check.cpp", "-o", "check")
        cases = []
        for row in run("./check").splitlines():
            n, same, ref, out = map(int, row.split())
            cases.append(dict(n=n, equal=bool(same), reference_b0=ref, candidate_b0=out))
        from dataclasses import asdict
        results[order] = dict(source=edited, verification=asdict(verification), cases=cases)
    return dict(original=source, compiler=run("clang++","--version").splitlines()[0],
                flags=flags[1:], results=results)


with tempfile.TemporaryDirectory() as directory:
    os.chdir(directory)
    print(json.dumps(experiment(), ensure_ascii=False, indent=2))
