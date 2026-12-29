"""Re-run numeric proofs under the explicitly recorded current rule freeze."""
import json,sys
from Backend.checked_gramschmidt import ROOT,sha
from eval import check_typed_projection as proof
def main():
    rules=json.loads((ROOT/'eval/learner_numeric_corpus/rule-freeze-v2.json').read_text())
    for path,digest in rules['files'].items():
        if sha((ROOT/path).read_bytes())!=digest:raise ValueError('current rule/driver changed')
    manifest=json.loads((ROOT/'eval/typed_projection_coverage/manifest.json').read_text());fixtures={}
    for record in manifest['records']:
        raw=(ROOT/record['path']).read_bytes()
        if sha(raw)!=record['sha256']:raise ValueError('frozen positive control changed')
        fixtures[record['id']]=raw.decode()
    proof.FIXTURES=fixtures;sys.argv=[sys.argv[0]];proof.main()
if __name__=='__main__':main()
