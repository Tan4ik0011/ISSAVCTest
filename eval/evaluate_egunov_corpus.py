"""Frozen originals -> broad portfolio -> whole scope verification -> timing."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import tempfile
from Backend.numeric_discovery import CompilationContext
from Backend.egunov_optimizer import NumericExperiment,evaluate_experiment

ROOT=Path(__file__).resolve().parents[1]
def sha(raw):return hashlib.sha256(raw).hexdigest()

def main():
 p=argparse.ArgumentParser();p.add_argument("--manifest",default="/app/eval/egunov_numeric_corpus/frozen-50.json");p.add_argument("--output",default="/results");p.add_argument("--resume",action="store_true");p.add_argument('--ids',help='comma-separated independent correctness shards; manifest and per-source identity stay unchanged');args=p.parse_args()
 if not Path("/.dockerenv").exists():raise RuntimeError("isolated networkless runner required")
 manifest=json.loads(Path(args.manifest).read_text());out=Path(args.output);out.mkdir(exist_ok=True)
 for f,d in manifest["rule_files"].items():
  if sha((ROOT/f).read_bytes())!=d:raise ValueError("rule changed after freeze: "+f)
 results=[];wanted=set(args.ids.split(',')) if args.ids else None
 if wanted and not wanted.issubset({r['id'] for r in manifest['records']}):raise ValueError('unknown corpus IDs')
 with tempfile.TemporaryDirectory(prefix="isac-egunov-final-") as tmp:
  root=Path(tmp);os.chown(root,10002,10002)
  for row in manifest["records"]:
   if wanted and row['id'] not in wanted:continue
   artifact=out/row["id"];dest=artifact/"report.json"
   if args.resume and dest.exists():
    result=json.loads(dest.read_text())
    if result["source_sha256"]!=row["source"]["sha256"]:raise ValueError("stale source result")
    if result.get("manifest_sha256")!=sha(Path(args.manifest).read_bytes()):raise ValueError("stale protocol result; use a new output directory")
   else:
    source=ROOT/row["source"]["path"]
    if sha(source.read_bytes())!=row["source"]["sha256"]:raise ValueError("original edited")
    try:
     exp=NumericExperiment(source,CompilationContext(**row["context"]),root/row["id"],function_usr=row["function_usr"])
     if exp.cases()!=row["cases"]:raise ValueError("frozen input protocol changed")
     result=evaluate_experiment(exp,artifacts=artifact)
     result["frozen_case_qualification_unchanged"]=result["baseline"].get("valid_case_indices")==row["valid_case_indices"]
     if not result["frozen_case_qualification_unchanged"]:
      result["released_variant"]="original";result["selected_code"]=exp.raw.decode("utf-8");result["selected_source_sha256"]=sha(exp.raw)
      (artifact/("selected"+source.suffix)).write_bytes(exp.raw)
    except Exception as exc:
     artifact.mkdir(exist_ok=True);(artifact/("selected"+source.suffix)).write_bytes(source.read_bytes())
     result={"source_sha256":sha(source.read_bytes()),"released_variant":"original","original_preserved":True,"error":str(exc),"attempts":[]}
    result["internet_source"]=row["source"];result["id"]=row["id"];result["manifest_sha256"]=sha(Path(args.manifest).read_bytes())
    dest.write_text(json.dumps(result,indent=2))
   results.append(result)
   print(json.dumps({"id":row["id"],"row_regions":len(result.get('row_regions',[])),"correct_variants":sum(a.get("correctness",{}).get("correct",False) for a in result["attempts"]),"released":result["released_variant"],"error":result.get("error")}),flush=True)
 summary={"sources":len(results),"numerical_checks":sum(a.get("correctness",{}).get("numerical_checks",0) for r in results for a in r["attempts"]),
          "sources_with_correct_candidate":sum(any(a.get("correctness",{}).get("correct") for a in r["attempts"]) for r in results),
          "released_variants":dict(Counter(r["released_variant"] for r in results)),
          "measurement_configurations":sum(len(a.get("timing",{}).get("compilers",{})) if a.get("timing") else 0 for r in results for a in r["attempts"]),
          "confirmation_configurations":sum(len(r.get("independent_confirmation",{}).get("compilers",{})) for r in results),
          "sources_with_row_region":sum(bool(r.get('row_regions')) for r in results),
          "sources_with_phase_generator":sum(any(p.get('generator_available') for p in r.get('kernel_patterns',{}).get('patterns',[])) for r in results),
          "phase_variants_generated":sum(a['strategy'].startswith('phases_') for r in results for a in r['attempts']),
          "sources_with_verified_phase_candidate":sum(any(a['strategy'].startswith('phases_') and a.get('correctness',{}).get('correct') for a in r['attempts']) for r in results),
          "sources_with_exercised_phase_candidate":sum(any(a['strategy'].startswith('phases_') and a.get('correctness',{}).get('correct') and a['correctness'].get('phase_activity',{}).get('fast_path_exercised') for a in r['attempts']) for r in results),
          "row_variants_generated":sum(a['strategy'].startswith('rows_') for r in results for a in r['attempts']),
          "sources_with_verified_row_candidate":sum(any(a['strategy'].startswith('rows_') and a.get('correctness',{}).get('correct') for a in r['attempts']) for r in results),
          "streaming_qualified_sources":sum(bool(r.get('profile_planning',{}).get('touched_bytes_lower_bound')) for r in results),
          "all_originals_preserved":all(sha((ROOT/r["source"]["path"]).read_bytes())==r["source"]["sha256"] for r in manifest["records"])}
 summary_name='summary-shard-'+sha(args.ids.encode())[:12]+'.json' if wanted else 'summary.json'
 (out/summary_name).write_text(json.dumps({"summary":summary,"results":results},indent=2));print(json.dumps(summary))

if __name__=="__main__":main()
