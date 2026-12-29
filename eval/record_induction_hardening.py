"""Record a post-assessment narrowing without rewriting historical artifacts."""
import datetime,hashlib,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def main():
    data=ROOT/'eval/learner_numeric_corpus';initial=data/'rule-freeze.json';updated=data/'rule-freeze-v2.json'
    if updated.exists():raise ValueError('post-assessment rule already recorded')
    record=json.loads(initial.read_text());path='Backend/checked_typed_projection.py';before=record['files'][path]
    archive=ROOT/'eval/frozen_rules/pre-induction-20261002/Backend/checked_typed_projection.py'
    if sha(archive)!=before:raise ValueError('historical rule archive mismatch')
    for other,digest in record['files'].items():
        if other!=path and sha(ROOT/other)!=digest:raise ValueError('unexpected rule change')
    change={'changed_after_assessment':True,'recorded_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'path':path,'old_sha256':before,'new_sha256':sha(ROOT/path),
        'reason':'Column induction was misclassified as invariant FP value; generated fast branch referenced an out-of-scope variable. Reject induction-dependent FP values until lane-wise lowering is supported.',
        'counterexample':'work/induction-invariance-counterexample-20261002.json',
        'historical_replay':'Overlay the archived typed module when replaying initial typed/corpus freezes. Preserve earlier artifacts; revalidate emitted candidate bytes separately.'}
    record['files'][path]=change['new_sha256'];record['initial_freeze_sha256']=sha(initial);record['changes_after_assessment']=[change]
    (archive.parent.parent/'change-record.json').write_text(json.dumps(change,indent=2),encoding='utf-8')
    updated.write_text(json.dumps(record,indent=2),encoding='utf-8')
if __name__=='__main__':main()
