"""Audit general discovery on all 50 previously frozen unchanged sources.

This is an unscreened coverage diagnostic. It is not the new eligible random
sample, does not modify the old corpus or recognizers, and executes no source.
"""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import tempfile

from Backend.numeric_discovery import CompilationContext, discover_numeric_loops
from Backend.benchmarker import BenchmarkEngine, BenchmarkError

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "eval/learner_numeric_corpus"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--source")
    p.add_argument("--include", action="append", default=[])
    p.add_argument("--output", default="/results")
    args = p.parse_args()
    if args.source:
        source = Path(args.source)
        cpp = source.suffix.lower() in (".cpp", ".cc", ".cxx")
        flags = ["-x", "c++" if cpp else "c", "-std=c++17" if cpp else "-std=c99"]
        if cpp:
            flags += ["-isystem", "/usr/include/c++/12", "-isystem", "/usr/include/x86_64-linux-gnu/c++/12"]
        for inc in args.include:
            flags += ["-I", inc]
        print(json.dumps(discover_numeric_loops(source, CompilationContext(tuple(flags), str(source.parent)))))
        return
    if not Path("/.dockerenv").exists():
        raise RuntimeError("use the isolated networkless runner")
    manifest = json.loads((DATA / "manifest.json").read_text())
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002)
    records = []
    with tempfile.TemporaryDirectory(prefix="isac-discovery-") as directory:
        scratch = Path(directory); os.chown(scratch,10002,10002)
        for rec in manifest["records"]:
            source = DATA / rec["path"]
            if hashlib.sha256(source.read_bytes()).hexdigest() != rec["sha256"]:
                raise ValueError("source changed")
            includes = []
            # Build dependencies belong to the harness, never to recognition.
            if rec["repo"] == "chrundle/gram-schmidt":
                nested = scratch / "src"; nested.mkdir(exist_ok=True); os.chown(nested,10002,10002)
                (scratch / "linearalgebra.h").write_bytes((source.parent / "linearalgebra.h").read_bytes())
                deployed = nested / source.name; deployed.write_bytes(source.read_bytes()); source = deployed
            if rec["repo"].startswith("twomathematicians-code/"):
                includes = [str(DATA / "upstream/twomathematicians-code/ccp_numerical_methods/include")]
            command = ["python", "-m", "eval.audit_egunov_discovery", "--source", str(source)]
            for inc in includes:
                command += ["--include", inc]
            try:
                run = engine._run_process(command, cwd=ROOT, timeout=60, cpu_limit=50, memory_limit=1536*1024*1024)
                result = json.loads(run.stdout) if not run.returncode else {"parse_success":False,"errors":[run.stderr[-2000:]],"loops":[]}
            except BenchmarkError as exc:
                result = {"parse_success":False,"errors":[str(exc)],"loops":[]}
            records.append({"id":rec["id"], "url":rec["url"], **result})
            print(json.dumps({"id":rec["id"],"parsed":result["parse_success"],"loops":len(result["loops"]),
                              "candidates":result.get("candidate_count",0)}), flush=True)
    summary = {"sources":len(records), "parsed_sources":sum(r["parse_success"] for r in records),
               "loops":sum(len(r["loops"]) for r in records),
               "sources_with_tuning_candidates":sum(r.get("candidate_count",0)>0 for r in records),
               "tuning_candidates":sum(r.get("candidate_count",0) for r in records),
               "custom_replacements_proven":0, "measured_speedups":0,
               "discovery_reasons":dict(Counter(reason for r in records for loop in r["loops"] for reason in loop["discovery_reasons"]))}
    Path(args.output).mkdir(exist_ok=True)
    Path(args.output,"discovery-audit.json").write_text(json.dumps({"summary":summary,"records":records},indent=2))
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
