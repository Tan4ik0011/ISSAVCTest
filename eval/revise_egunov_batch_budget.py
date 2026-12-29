"""Disclosed protocol revision: identical corpus, cost-bounded measurement bank."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    path = ROOT / 'eval/egunov_numeric_corpus/frozen-50.json'
    raw = path.read_bytes()
    old = json.loads(raw)
    if old.get('protocol_version') != 2:
        raise ValueError('expected frozen protocol 2')
    archive = path.with_name('frozen-50-v2.json')
    if archive.exists():
        raise ValueError('protocol 2 archive already exists; no silent overwriting')
    archive.write_bytes(raw)
    rules = {**old['rule_files'], 'Backend/numeric_profile.py': None}
    current = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in rules}
    notes = [
        'A fixed bank of 128 invocations caused timeouts for expensive recursive functions and left very short functions below timer resolution. The bank is now calibrated on one complete original call per compiler, capped at 4096 calls and 4 MiB of observations, targeting 200 us. Inputs remain independent and every bank output is verified. Main remains single-call.',
        'Calibration, bank-validation and timing timeouts preserve completed correctness evidence and return the original with a specific reason instead of discarding the whole report.',
        'No source transformation rule, corpus source/scope, regular correctness input, tolerance, compiler flag or speedup acceptance threshold changed.',
    ]
    old.update(protocol_version=3,
               previous_manifest_sha256=hashlib.sha256(raw).hexdigest(),
               previous_rule_files=old['rule_files'], rule_files=current,
               second_evaluation='work/egunov-portfolio-50-v2-20261003/summary.json',
               previous_protocol_revisions=old['post_evaluation_revisions'],
               post_evaluation_revisions=notes,
               sources_scopes_and_correctness_cases_unchanged=True,
               replacement_sources_after_evaluation=0)
    path.write_text(json.dumps(old, indent=2), encoding='utf-8')
    if json.loads(path.read_text())['records'] != json.loads(raw)['records']:
        raise AssertionError('source/scopes/cases unexpectedly changed')
    print(json.dumps({'version': 3, 'sources': len(old['records']), 'replaced': 0, 'revisions': notes}))


if __name__ == '__main__':
    main()
