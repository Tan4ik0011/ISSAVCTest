"""Run inside benchmark-runner with the normalized TSVC kernel at /corpus/s272.cpp."""
import hashlib
import json
import os
import re
import subprocess
import tempfile
from dataclasses import asdict
from pathlib import Path

from Backend.ast.extractor import LoopIRExtractor
from Backend.compiler_report import CompilerReportEngine, compiler_evidence_for_loop
from Backend.verification.ast_compare import ASTComparator
from Backend.verification.split_simd import compare_split_revisions


class Trace(ASTComparator):
    def __init__(self):
        self.pairs = []

    def _compare_loops(self, orig, opt, result):
        self.pairs.append((orig, opt))
        super()._compare_loops(orig, opt, result)


DECL = "extern float *a, *b, *c, *d, *e, tsvc_observed_scalar;\n"
HELPER = "float product(float x, float y) { return x * y; }\n"
FLAGS = ["-O3", "-march=native", "-std=c++17", "-ffp-contract=off"]


def run(*args):
    return subprocess.run(args, check=True, text=True, capture_output=True).stdout.strip()


def vector_updates(source):
    """Independent Clang check for these single-line float accumulation statements."""
    Path("evidence.cpp").write_text(source)
    ir = run("clang++", *FLAGS, "-gline-tables-only", "-S", "-emit-llvm",
             "evidence.cpp", "-o", "-")
    lines = source.splitlines()
    locations = dict(re.findall(r"^!(\d+) = !DILocation\(line: (\d+)", ir, re.M))
    evidence = {}
    for instruction in ir.splitlines():
        match = re.search(r"\bfadd <\d+ x float>.*!dbg !(\d+)", instruction)
        if match and match[1] in locations:
            line = int(locations[match[1]])
            update = re.search(r"\b(\w+)\[\w+\] \+=", lines[line-1]) if line else None
            if update:
                evidence[update[1]] = dict(line=line, instruction=instruction.strip())
    return evidence


def inspect(source):
    path = Path("kernel.cpp")
    path.write_text(source)
    function = LoopIRExtractor(path).extract().functions["s272"]
    engine = CompilerReportEngine()
    engine.compilers = [(name, exe, (*flags, "-ffp-contract=off"))
                        for name, exe, flags in engine.compilers]
    reports = engine.analyze(source)
    assert len(reports) == 2 and all(report.compile_ok for report in reports)
    statuses = {}
    for loop in function.loops:
        evidence = compiler_evidence_for_loop(reports, start_line=loop.line, end_line=loop.line)
        statuses[loop.id] = {c["compiler"]: c["status"] for c in evidence["compilers"]}
    return function, statuses


def study():
    corpus = Path("/corpus/s272.cpp").read_bytes()
    original = DECL + corpus.decode().replace("\r\n", "\n").split("// ISAC_TSVC_KERNEL_BEGIN\n")[1]
    fused = re.search(r"for \(int i = 0; i < n; i\+\+\) \{.*?\n        }", original, re.S)[0]
    updates = re.findall(r"[ab]\[i\] \+= [^;]+;", fused)
    assert len(updates) == 2 and "if (e[i] >= t)" in fused
    declaration = DECL + "float product(float, float);\n"

    def split(order, opaque="", distinct=False):
        blocks = []
        for index in order:
            body = updates[index]
            if body[0] == opaque:
                body = re.sub(r"c\[i\] \* (\w\[i\])", r"product(c[i], \1)", body)
            block = "for (int i = 0; i < n; i++) {\n    if (e[i] >= t) {\n        " + body + "\n    }\n}"
            blocks.append(re.sub(r"\bi\b", "j", block) if distinct and index else block)
        return original.replace(DECL, declaration).replace(fused, "\n".join(blocks))

    Path("original.cpp").write_text(original)
    Path("product.cpp").write_text(HELPER)
    run("clang++", *FLAGS, "-c", "original.cpp", "-o", "original.o")
    def verify():
        run("clang++", *FLAGS, "-Ds272=candidate", "-c", "kernel.cpp", "-o", "edited.o")
        run("clang++", *FLAGS, "original.o", "edited.o", "product.cpp", "/study/check.cpp", "-o", "check")
        return run("./check")

    fused_function, fused_status = inspect(original)
    fused_ir = vector_updates(original)
    rows = []
    for distinct in (False, True):
        baseline = split([0, 1], distinct=distinct)
        old, before = inspect(baseline)
        baseline_check = verify()
        for opaque in ("", "a", "b"):
            candidate = split([1, 0], opaque, distinct)
            new, after = inspect(candidate)
            check = verify()
            direct = Trace()
            direct_result = direct.compare(fused_function, new, helper_definitions=HELPER)
            attribution = compare_split_revisions(original, candidate, helper_definitions=HELPER)
            comparator = Trace()
            comparison = comparator.compare(old, new)
            pairs = []
            for src, dst in comparator.pairs:
                pairs.append(dict(old=src.source_text, new=dst.source_text,
                                  before=before[src.id], after=after[dst.id]))
            rows.append(dict(distinct_indices=distinct, opaque=opaque, pairs=pairs,
                             attribution=attribution, clang_vector_adds=vector_updates(candidate),
                             fused_to_edited=dict(
                                 pairs=[(a.id, b.id) for a, b in direct.pairs],
                                 diffs=[asdict(d) for d in direct_result.diffs],
                                 edited_loops=[dict(source=l.source_text, status=after[l.id])
                                               for l in new.loops]),
                             diagnostics=[x.explanation for x in comparison.diffs],
                             baseline_check=baseline_check, edited_check=check))
    return dict(source_sha256=hashlib.sha256(corpus).hexdigest(), flags=FLAGS,
                clang=run("clang++", "--version").splitlines()[0],
                gcc=run("g++", "--version").splitlines()[0], fused_status=fused_status,
                original=original, fused_clang_vector_adds=fused_ir, rows=rows)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        os.chdir(directory)
        print(json.dumps(study(), indent=2))
