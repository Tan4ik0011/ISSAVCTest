"""Baseline-only eligibility for the internet corpus, before any tuning.

Every exclusion is retained. This does not choose sources by optimization
success or edit source algorithms. Root orchestration only; compiler/program
children run as the existing unprivileged benchmark UID.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
from Backend.numeric_discovery import CompilationContext,discover_numeric_loops
from Backend.numeric_harness import select_harness_function,select_program_harness,build_function_harness,build_program_harness
from Backend.egunov_optimizer import NumericExperiment

ROOT=Path(__file__).resolve().parents[1]

def context(row):
 language=row["language"]
 flags=["-x",language,"-std=c++17" if language=="c++" else "-std=c99","-D_DEFAULT_SOURCE"]
 if language=="c++":flags += ["-isystem","/usr/include/c++/12","-isystem","/usr/include/x86_64-linux-gnu/c++/12"]
 for d in row["include_directories"]:flags += ["-I",str(ROOT/d)]
 return CompilationContext(tuple(flags),str((ROOT/row["path"]).parent),"standalone_harness")

def main():
 p=argparse.ArgumentParser();p.add_argument("--screening",required=True);p.add_argument("--output",default="/results");p.add_argument("--metadata-only",action="store_true");p.add_argument("--resume",action="store_true");p.add_argument("--prior");args=p.parse_args()
 if not Path("/.dockerenv").exists():raise RuntimeError("isolated runner required")
 rows=[r for r in json.loads(Path(args.screening).read_text())["records"] if r.get("candidate_count",0)>0]
 out=Path(args.output);out.mkdir(exist_ok=True);all_results=[]
 with tempfile.TemporaryDirectory(prefix="isac-numeric-prepare-") as tmp:
  root=Path(tmp);os.chown(root,10002,10002)
  for i,row in enumerate(rows):
   dest=out/f"prepare-{i:03d}.json"
   if args.resume and dest.exists():
    record=json.loads(dest.read_text())
    if record["source"]["sha256"]!=row["sha256"]:raise ValueError("stale source eligibility")
   else:
    record={"source":row,"eligible":False,"generation_consulted":False}
    try:
     source=ROOT/row["path"]
     if hashlib.sha256(source.read_bytes()).hexdigest()!=row["sha256"]:raise ValueError("original source hash mismatch")
     ctx=context(row);inventory=discover_numeric_loops(source,ctx)
     try:fn=select_harness_function(inventory,row["language"])
     except ValueError:fn=select_program_harness(inventory)
     builder=build_program_harness if fn.get("program_harness") else build_function_harness
     _,metadata=builder(str(source),fn,row["language"])
     record.update(inventory=inventory,function=fn,harness_metadata=metadata,context={"arguments":ctx.arguments,"directory":ctx.directory,"origin":ctx.origin})
     if args.metadata_only:record["eligible"]=True
     else:
      exp=NumericExperiment(source,ctx,root/f"case-{i:03d}",function_usr=fn["usr"])
      cases=exp.cases();prior=None
      if args.prior and (Path(args.prior)/dest.name).exists():
       candidate=json.loads((Path(args.prior)/dest.name).read_text())
       if candidate.get("source",{}).get("sha256")==row["sha256"] and candidate.get("function",{}).get("usr")==fn["usr"] and candidate.get("harness_metadata")==exp.harness_metadata and candidate.get("cases")==cases and "baseline" in candidate:prior=candidate
      if prior:
       base=prior["baseline"];exp.builds=prior["builds"];record["baseline_reused_from"]=str(Path(args.prior)/dest.name)
      else:base,outputs=exp.baseline(cases)
      active=[cases[j] for j in base.get("valid_case_indices",[]) if cases[j]["n"]>0 and cases[j].get("zero_argument") is None]
      record.update(baseline=base,cases=cases,builds=exp.builds)
      record["eligible"]=bool(base["qualified"] and active)
      if not record["eligible"]:record["reason"]=base.get("reason","no_valid_nonempty_input")
    except Exception as exc:record["reason"]=str(exc)
    dest.write_text(json.dumps(record,indent=2))
   all_results.append(record)
   print(json.dumps({"index":i,"path":row["path"],"eligible":record["eligible"],"reason":record.get("reason"),"qualified":sum(r["eligible"] for r in all_results)}),flush=True)
 (out/"preparation.json").write_text(json.dumps({"metadata_only":args.metadata_only,"records":all_results,"eligible_sources":sum(r["eligible"] for r in all_results),"source_count":len(rows),"selection_uses_optimization_results":False},indent=2))

if __name__=="__main__":main()
