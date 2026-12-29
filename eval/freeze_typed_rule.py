"""Freeze the checked rule and the external assessment driver before scoring."""
import datetime,hashlib,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'eval/learner_numeric_corpus'
def main():
    target=DATA/'rule-freeze.json'
    if target.exists():raise ValueError('rule already frozen')
    paths=set()
    # Include all backend dependencies, so changes to an inherited recognizer,
    # compiler context or deterministic route cannot escape the audit.
    paths.update(p for p in (ROOT/'Backend').rglob('*.py'))
    paths.update(ROOT/p for p in ['eval/evaluate_learner_corpus.py','eval/learner_ast_inventory.py',
        'eval/check_typed_projection.py','eval/typed_projection_development.py',
        'eval/typed_projection_harness.cpp','eval/freeze_typed_rule.py'])
    files={p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths)}
    target.write_text(json.dumps({'frozen_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'files':files,'changes_after_assessment':[],
        'policy':'No source-specific rule edits during scoring. Native inventory is descriptive only; unsupported programs retain their exact original bytes.'},indent=2),encoding='utf-8')
    print(json.dumps({'frozen_files':len(files)}))
if __name__=='__main__':main()
