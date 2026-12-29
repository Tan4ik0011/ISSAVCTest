"""Own positive controls, kept distinct from the 50 external source files."""
import datetime,hashlib,json
from pathlib import Path
from eval.typed_projection_development import FIXTURES
ROOT=Path(__file__).resolve().parents[1];DATA=ROOT/'eval/typed_projection_coverage'
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def main():
    if (DATA/'manifest.json').exists():raise ValueError('controls already frozen')
    freeze=ROOT/'eval/learner_numeric_corpus/rule-freeze.json';rules=json.loads(freeze.read_text())
    for path,sha in rules['files'].items():
        if digest(ROOT/path)!=sha:raise ValueError('frozen rule changed')
    records=[]
    for name,source in FIXTURES.items():
        path=DATA/(name+'.c');path.write_text(source,encoding='utf-8',newline='\n')
        records.append({'id':name,'path':path.relative_to(ROOT).as_posix(),'sha256':digest(path),'category':'own_development_control','held_out':False})
    for name in ('heldout_product_rounding','heldout_multistage'):
        path=DATA/(name+'.c');records.append({'id':name,'path':path.relative_to(ROOT).as_posix(),'sha256':digest(path),
            'category':'own_implementation_after_rule_freeze','held_out':True,'independence_note':'Same author; not an external or blinded independent realization.'})
    (DATA/'manifest.json').write_text(json.dumps({'frozen_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'rule_freeze_sha256':digest(freeze),'records':records},indent=2),encoding='utf-8')
    print(json.dumps({'own_controls':len(records),'after_rule_freeze':2,'external_examples':0}))
if __name__=='__main__':main()
