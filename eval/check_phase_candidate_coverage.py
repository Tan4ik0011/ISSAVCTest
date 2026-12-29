"""Construct candidates on exact frozen sources without running timings."""
import argparse
import hashlib
import json
import tempfile
from pathlib import Path
from Backend.egunov_optimizer import NumericExperiment
from Backend.numeric_discovery import CompilationContext

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',default='/results/phase-preflight.json');args=parser.parse_args()
    manifest=json.loads((ROOT/'eval/egunov_numeric_corpus/frozen-50.json').read_text())
    review=json.loads((ROOT/'work/egunov-prospects-20261003.json').read_text())
    wanted={r['id'] for r in review['records'] if r['structural_shortlist'] or r['conditional_structure_only']}
    rows=[]
    with tempfile.TemporaryDirectory() as temp:
        for record in manifest['records']:
            if record['id'] not in wanted:continue
            source=ROOT/record['source']['path'];assert hashlib.sha256(source.read_bytes()).hexdigest()==record['source']['sha256']
            exp=NumericExperiment(source,CompilationContext(**record['context']),Path(temp)/record['id'],function_usr=record['function_usr'])
            assert exp.cases()==record['cases'],'frozen cases changed'
            candidates=[]
            for label,generate in exp.candidate_portfolio():
                try:
                    raw=generate();candidates.append({'strategy':label,'sha256':hashlib.sha256(raw).hexdigest()})
                except ValueError as exc:candidates.append({'strategy':label,'error':str(exc)})
            item={'id':record['id'],'source_sha256':record['source']['sha256'],'candidates':candidates,
                  'kernel_patterns':exp.kernel_patterns,'rows':len(exp.row_regions)}
            rows.append(item);print(record['id'],candidates,flush=True)
    result={'sources':len(rows),'sources_with_manual_candidate':sum(any('error' not in c and c['strategy'].startswith(('rows_','phases_')) for c in r['candidates']) for r in rows),'new_timings':False,'records':rows}
    Path(args.output).write_text(json.dumps(result,indent=2))
    print(json.dumps({k:v for k,v in result.items() if k!='records'}))


if __name__=='__main__':main()
