"""Keep the same 50 sources/scopes/inputs; archive and explain post-eval changes."""
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
def main():
 p=ROOT/"eval/egunov_numeric_corpus/frozen-50.json";first=p.read_bytes();old=json.loads(first)
 archive=p.with_name("frozen-50-v1.json")
 if archive.exists():raise ValueError("initial freeze already archived; no silent rewriting")
 archive.write_bytes(first)
 revisions=["Short callable functions: time a bank of <=128 independent prepared inputs; compare every bank output on GCC/Clang including sanitizer and forced fallback. Main remains single-call. Timer threshold, CV, CI, samples and independent confirmation unchanged.",
            "Decimal console real tokens use the already approved double tolerances; integer tokens, layout and text stay exact. Untyped console values never get the wider float tolerance.",
            "Assembly collector accepts Clang labels with trailing comments. This is evidence collection, not a new source transformation.",
            "Reference-to-array is no longer mistaken for a scalar reference. Translation-unit-sensitive macros require a linked harness and are refused in the include harness."]
 current={f:hashlib.sha256((ROOT/f).read_bytes()).hexdigest() for f in old["rule_files"]}
 old.update(protocol_version=2,initial_manifest_sha256=hashlib.sha256(first).hexdigest(),previous_rule_files=old["rule_files"],rule_files=current,
            post_evaluation_revisions=revisions,sources_scopes_and_correctness_cases_unchanged=True,
            initial_evaluation="work/egunov-portfolio-50-20261002/summary.json",replacement_sources_after_evaluation=0)
 p.write_text(json.dumps(old,indent=2));print(json.dumps({"version":2,"sample_size":len(old["records"]),"replacement_sources":0,"revisions":revisions}))

if __name__=="__main__":main()
