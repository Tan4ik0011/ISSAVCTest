"""Draw 50 originals before generating a candidate or measuring a speedup."""
import argparse
from collections import Counter,defaultdict
import hashlib
import json
from pathlib import Path
import random

ROOT=Path(__file__).resolve().parents[1]
SEED=2026100205
RULE_FILES=("Backend/numeric_discovery.py","Backend/numeric_harness.py","Backend/numeric_process.py","Backend/egunov_optimizer.py","Backend/egunov_metrics.py","Backend/egunov_compiler_cost.py","Backend/leading_vectors_conditions.py","Backend/benchmark_stats.py","Backend/benchmarker.py")
def sha(raw):return hashlib.sha256(raw).hexdigest()

def main():
 p=argparse.ArgumentParser();p.add_argument("preparation");p.add_argument("--output",default="eval/egunov_numeric_corpus/frozen-50.json");args=p.parse_args()
 prep=json.loads(Path(args.preparation).read_text());eligible=[r for r in prep["records"] if r["eligible"]]
 if len(eligible)<50:raise ValueError(f"only {len(eligible)} baseline-qualified original sources; do not replace with generated variants")
 rng=random.Random(SEED);groups=defaultdict(list)
 for r in eligible:groups[(r["source"]["repo"],r["source"]["language"],bool(r["function"].get("program_harness")))].append(r)
 keys=sorted(groups);rng.shuffle(keys)
 for rows in groups.values():rng.shuffle(rows)
 chosen=[]
 while len(chosen)<50:
  for key in keys:
   if groups[key]:chosen.append(groups[key].pop())
   if len(chosen)==50:break
 records=[]
 for i,r in enumerate(chosen,1):
  source=r["source"];raw=(ROOT/source["path"]).read_bytes()
  if sha(raw)!=source["sha256"]:raise ValueError("original changed")
  fn=r["function"];body=raw[fn["start"]:fn["end"]]
  records.append({"id":f"internet-{i:02d}","source":source,"function_usr":fn["usr"],"function_name":fn["name"],"function_body_sha256":sha(body),
                  "context":r["context"],"cases":r["cases"],"valid_case_indices":r["baseline"]["valid_case_indices"],
                  "harness":r["harness_metadata"],"source_edits":[],"adaptation":"separate invocation/stdin harness only"})
 result={"seed":SEED,"selection":"random round-robin strata: repository, language, callable function/standalone program; baseline qualification only",
         "eligible_pool_size":len(eligible),"sample_size":50,"rule_files":{f:sha((ROOT/f).read_bytes()) for f in RULE_FILES},
         "preparation_sha256":sha(Path(args.preparation).read_bytes()),"timing_consulted":False,"candidates_generated_before_freeze":False,
         "source_count":len(records),"repository_count":len({r["source"]["repo"] for r in records}),"language_counts":dict(Counter(r["source"]["language"] for r in records)),
         "records":records,"scope":"finite sample of eligible snapshotted educational internet C/C++; not a proof covering all possible programs or 50 unrelated authors"}
 output=ROOT/args.output;output.write_text(json.dumps(result,indent=2))
 print(json.dumps({k:v for k,v in result.items() if k not in ("records","rule_files")}))

if __name__=="__main__":main()
