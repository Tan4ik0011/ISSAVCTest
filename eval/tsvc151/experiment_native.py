"""Compiler-backed scalar probes and compiler-header reference, inside runner only."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.benchmarker import BenchmarkEngine
from Backend.experiment_tools import validate_hypothesis, validate_intrinsic
from Backend.numerical_contract import STRICT_FLAGS


def hypothesis_source(request: dict) -> str:
    validate_hypothesis(request)
    dtype = request["dtype"]
    integer = "uint32_t" if dtype == "float" else "uint64_t"
    patterns = (
        "0,0x80000000,0x3f800000,0xbf800000,0x00800000,0x00000001,"
        "0x80000001,0x7f7fffff,0xff7fffff,0x7f800000,0xff800000,"
        "0x7fc00000,0x7f800001,0x3f000000,0x40000000,0xc0000000"
    )
    if dtype == "double":
        patterns = (
            "0,0x8000000000000000ULL,0x3ff0000000000000ULL,"
            "0xbff0000000000000ULL,0x0010000000000000ULL,1,"
            "0x8000000000000001ULL,0x7fefffffffffffffULL,"
            "0xffefffffffffffffULL,0x7ff0000000000000ULL,"
            "0xfff0000000000000ULL,0x7ff8000000000000ULL,"
            "0x7ff0000000000001ULL,0x3fe0000000000000ULL,"
            "0x4000000000000000ULL,0xc000000000000000ULL"
        )
    return f"""#include <cmath>
#include <cstdint>
#include <cstring>
#include <cstdio>
using T = {dtype}; using U = {integer};
__attribute__((noinline)) T original(T x,T y) {{ (void)y; return ({request["original"]}); }}
__attribute__((noinline)) T proposed(T x,T y) {{ (void)y; return ({request["proposed"]}); }}
U bits(T x) {{ U u; std::memcpy(&u,&x,sizeof u); return u; }}
int main() {{
 U values[] = {{{patterns}}}; unsigned tested=0, differences=0;
 for(U ux:values) for(U uy:values) {{
  T x,y; std::memcpy(&x,&ux,sizeof x); std::memcpy(&y,&uy,sizeof y);
  volatile T vx=x,vy=y; T a=original(vx,vy),b=proposed(vx,vy); ++tested;
  bool equal=(std::isnan(a) && std::isnan(b)) || bits(a)==bits(b);
  if(!equal) {{
   if(differences++==0) std::printf(
    "counterexample %llx %llx %llx %llx\\n",(unsigned long long)ux,
    (unsigned long long)uy,(unsigned long long)bits(a),(unsigned long long)bits(b));
  }}
 }}
 std::printf("tested %u differences %u\\n",tested,differences);
}}
"""


def _compiler(executable: str) -> tuple[str, str]:
    compiler = shutil.which(executable)
    if not compiler:
        raise RuntimeError(f"Required compiler unavailable: {executable}")
    version = subprocess.run(
        [compiler, "--version"], capture_output=True, text=True, check=True, timeout=10
    ).stdout.splitlines()[0]
    return compiler, version


def hypothesis(request: dict) -> dict:
    expression = {key: request[key] for key in ("original", "proposed", "dtype")}
    code = hypothesis_source(expression)
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002)
    reports = []
    with tempfile.TemporaryDirectory(prefix="isac-hypothesis-") as temp:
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
                    output=run.stdout[:6000],
                    stderr=run.stderr[:2000],
                )
                counts = re.search(r"tested (\d+) differences (\d+)", run.stdout)
                if counts and not run.returncode:
                    report.update(tested=int(counts[1]), differences=int(counts[2]))
                example = re.search(r"counterexample (\w+) (\w+) (\w+) (\w+)", run.stdout)
                if example:
                    report["counterexample_bits"] = dict(
                        zip(
                            ("x", "y", "original", "proposed"),
                            example.groups(),
                            strict=True,
                        )
                    )
            reports.append(report)
    complete = all("differences" in report for report in reports)
    differs = any(report.get("differences", 0) > 0 for report in reports)
    return {
        "status": "counterexample"
        if differs
        else ("no_counterexample" if complete else "experiment_failed"),
        "reports": reports,
        "proof": False,
        "comparison": "strict bits including zero sign; NaN payload/signaling excluded",
        "scope": "256 fixed input pairs, not all inputs; fenv excluded",
        "source_sha256": hashlib.sha256(code.encode()).hexdigest(),
    }


def header_entry(text: str, name: str) -> dict | None:
    # Definitions and macro declarations are authoritative; calls are not declarations.
    pattern = re.compile(r"(?m)^(?:#define[ \t]+)?" + re.escape(name) + r"\s*\(")
    for match in pattern.finditer(text):
        start = max(0, text.rfind("\n\n", 0, match.start()))
        opening = text.find("(", match.start())
        closing = text.find(")", opening)
        if closing < 0 or closing - opening > 2000:
            continue
        chunk = text[start : closing + 1].strip()
        documented = re.match(r"((?:///[^\n]*\n)+)", chunk)
        documentation = documented[1].strip() if documented else ""
        signature = chunk[len(documented[1]) :].strip() if documented else chunk
        if text[match.start() :].startswith("#define"):
            signature = text[match.start() : closing + 1].strip()
        if not signature.startswith("#define") and not re.search(
            r"(__m(?:128|256|512)[a-z]*|int|float|double|void)", signature
        ):
            continue
        lanes = re.findall(r"\[(\d+) x (float|double|i\d+)\]", documentation)
        return {
            "signature": signature[-4000:],
            "header_documentation": documentation[-4000:],
            "argument_semantics": "Use header documentation; unspecified if absent",
            "documented_lane_types": sorted(set(lanes)),
            "lane_count": "See documented_lane_types; unknown when header does not say",
        }
    return None


def lookup(request: dict) -> dict:
    name = validate_intrinsic(request["name"])
    reports = []
    for executable in ("g++", "clang++"):
        compiler, version = _compiler(executable)
        args = (
            [compiler, "-print-file-name=include"]
            if executable == "g++"
            else [compiler, "-print-resource-dir"]
        )
        folder = Path(
            subprocess.run(
                args, capture_output=True, text=True, timeout=10, check=True
            ).stdout.strip()
        )
        if executable == "clang++":
            folder /= "include"
        entries = []
        for path in sorted(folder.glob("*intrin*.h")):
            raw = path.read_bytes()
            entry = header_entry(raw.decode("utf-8", errors="replace"), name)
            if entry:
                entries.append(
                    {
                        **entry,
                        "header": str(path),
                        "header_sha256": hashlib.sha256(raw).hexdigest(),
                    }
                )
        reports.append({"compiler": compiler, "version": version, "entries": entries})
    return {
        "status": "found" if any(row["entries"] for row in reports) else "not_found",
        "name": name,
        "reports": reports,
        "scope": "Installed compiler headers only; target compatibility is separate",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    if os.name != "posix" or os.environ.get("LLM_ENABLED") != "0":
        raise RuntimeError("Experiments require the isolated runner entrypoint")
    request = json.loads((output / "request.json").read_text(encoding="utf-8"))
    if request.get("tool") == "hypothesis":
        expression = {key: request[key] for key in ("original", "proposed", "dtype")}
        (output / "probe.cpp").write_text(hypothesis_source(expression), encoding="utf-8")
        result = hypothesis(request)
    elif request.get("tool") == "lookup":
        result = lookup(request)
    else:
        raise ValueError("Unknown experiment tool")
    result["request_sha256"] = hashlib.sha256(
        json.dumps(request, sort_keys=True).encode()
    ).hexdigest()
    result["tool_implementation_sha256"] = hashlib.sha256(
        Path(__file__).read_bytes()
    ).hexdigest()
    write_json(output / "result.json", result)


if __name__ == "__main__":
    main()
