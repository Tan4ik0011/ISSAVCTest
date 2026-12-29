"""Supplemental protocol freeze, no changes to the assessed transformation rule."""
import datetime,json,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];DATA=ROOT/'eval/typed_projection_coverage'
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def main():
    path=DATA/'measurement-freeze.json'
    if path.exists():raise ValueError('measurement protocol already frozen')
    protocol=json.loads((ROOT/'eval/gramschmidt_protocol.json').read_text())
    protocol.update({'benchmarks':[[256,192,3],[1024,512,1]],
        'profiles':['smooth finite matrix and shared vector; seed=.25, scale=.25','zero matrix, constant vector; seed=.25, scale=.25'],
        'quality':'All four owner buffers and live-out scalars via auxiliary output compared to the original; agreed tolerances, matching NaN/Inf. Empty column range checked bitwise.',
        'scope_note':'Full raw control function with prefix/suffix, pointer bindings, guards and conversions; separate allocation/init/function/free scope. Four-column SIMD for both types.',
        'supplemental_measurements_after_numeric_rule_freeze':True})
    protocol['verification']['cases_per_build']=22464
    (DATA/'measurement-protocol.json').write_text(json.dumps(protocol,indent=2),encoding='utf-8')
    files=['eval/measure_typed_projection.py','eval/projection_region_harness.cpp','eval/run_row_study.py',
        'eval/typed_projection_coverage/measurement-protocol.json','eval/typed_projection_coverage/manifest.json',
        'eval/learner_numeric_corpus/rule-freeze.json','eval/freeze_typed_measurements.py']
    path.write_text(json.dumps({'frozen_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'rule_changed':False,'files':{p:sha(ROOT/p) for p in files}},indent=2),encoding='utf-8')
if __name__=='__main__':main()
