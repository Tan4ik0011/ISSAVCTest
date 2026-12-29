"""Screen educational source files by a generic AST criterion, before tuning.

Criterion: native parse succeeds; a standalone main exists; at least one
rewriteable innermost loop has direct floating arithmetic and array access.
No generated candidate, correctness outcome or speed measurement is consulted.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from Backend.numeric_discovery import CompilationContext, discover_numeric_loops
from Backend.benchmarker import BenchmarkEngine, BenchmarkError

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "eval/egunov_numeric_corpus"


def main():
    p = argparse.ArgumentParser(); p.add_argument("--batch"); p.add_argument("--output",default="/results"); p.add_argument("--resume",action="store_true"); args=p.parse_args()
    if args.batch:
        rows=json.loads(Path(args.batch).read_text());results=[]
        for rec in rows:
            source=ROOT/rec["path"]
            flags=["-x",rec["language"],"-std=c++17" if rec["language"]=="c++" else "-std=c99", "-D_DEFAULT_SOURCE"]
            if rec["language"]=="c++": flags += ["-isystem","/usr/include/c++/12","-isystem","/usr/include/x86_64-linux-gnu/c++/12"]
            for include in rec["include_directories"]:flags += ["-I",str(ROOT/include)]
            try: diagnostic=discover_numeric_loops(source,CompilationContext(tuple(flags),str(source.parent),"standalone_harness"))
            except Exception as exc:diagnostic={"parse_success":False,"errors":[str(exc)],"loops":[],"candidate_count":0}
            # The corpus deploys originals unchanged. Only build dependencies
            # are provided; missing dependencies remain logged, not patched.
            results.append({**rec,**diagnostic})
        print(json.dumps(results))
        return
    if not Path("/.dockerenv").exists():raise RuntimeError("isolated runner required")
    pool=json.loads((DATA/"pool.json").read_text()); candidates=[];seen=set()
    old_manifest=json.loads((ROOT/"eval/learner_numeric_corpus/manifest.json").read_text())
    old_by_hash={r["sha256"]:r for r in old_manifest["records"]}
    for snap in pool["snapshots"]:
        header_dirs=sorted({str(Path(f["path"]).parent) for f in snap["files"] if Path(f["path"]).suffix in (".h",".hpp",".hh")})
        for f in snap["files"]:
            suffix=Path(f["path"]).suffix.lower()
            if suffix not in (".c",".cpp",".cc",".cxx") or f["sha256"] in seen:continue
            raw=(ROOT/f["path"]).read_bytes()
            if hashlib.sha256(raw).hexdigest()!=f["sha256"]:raise ValueError("immutable source changed")
            text=raw.decode("utf-8-sig",errors="replace")
            # Cheap pre-screening only; acceptance below requires native AST.
            if not re.search(r"\bmain\s*\(",text) or not re.search(r"\b(?:double|float)\b",text) or "[" not in text or not re.search(r"\b(?:for|while|do)\b",text):continue
            seen.add(f["sha256"])
            candidates.append({**f,"repo":snap["repo"],"commit":snap["commit"],"previously_seen":snap["previously_seen"],
                               "url":"https://github.com/"+snap["repo"]+"/blob/"+snap["commit"]+"/"+f["upstream_path"],
                               "language":"c" if suffix==".c" else "c++","include_directories":header_dirs,
                               "previous_harness":old_by_hash.get(f["sha256"]),"source_edits":[]})
    out=Path(args.output);out.mkdir(exist_ok=True)
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002);all_rows=[]
    with tempfile.TemporaryDirectory(prefix="isac-pool-scan-") as directory:
        tmp=Path(directory);os.chown(tmp,10002,10002)
        # Small batches keep startup overhead down while retaining process
        # time/memory limits. A failed batch is retained for individual diagnosis.
        for offset in range(0,len(candidates),5):
            batch=candidates[offset:offset+5];dest=out/f"scan-{offset:04d}.json"
            if args.resume and dest.exists():
                rows=json.loads(dest.read_text())
                if [r["sha256"] for r in rows]!=[r["sha256"] for r in batch]:raise ValueError("stale batch")
            else:
                inp=tmp/"batch.json";inp.write_text(json.dumps(batch))
                try:
                    run=engine._run_process(["python","-m","eval.scan_egunov_pool","--batch",str(inp)],cwd=ROOT,
                                            timeout=120,cpu_limit=100,memory_limit=1536*1024*1024)
                    rows=json.loads(run.stdout) if not run.returncode else [{**r,"parse_success":False,"errors":[run.stderr[-2000:]],"loops":[],"candidate_count":0} for r in batch]
                except BenchmarkError as exc:rows=[{**r,"parse_success":False,"errors":[str(exc)],"loops":[],"candidate_count":0} for r in batch]
                dest.write_text(json.dumps(rows,indent=2))
            all_rows.extend(rows)
            print(json.dumps({"screened":len(all_rows),"pool":len(candidates),"eligible":sum(r.get("candidate_count",0)>0 for r in all_rows)}),flush=True)
    summary={"prescreened_files":len(candidates),"parsed_files":sum(r["parse_success"] for r in all_rows),
             "eligible_files":sum(r.get("candidate_count",0)>0 for r in all_rows),
             "eligibility_frozen_before_generation":True,"selection_consults_optimization_outcomes":False}
    (out/"screening.json").write_text(json.dumps({"summary":summary,"records":all_rows},indent=2))
    print(json.dumps(summary),flush=True)


if __name__=="__main__":main()
