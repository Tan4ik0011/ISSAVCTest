"""Explicit post-assessment intake hardening, with byte-identity checks.

No timing result is recomputed or presented as a new independent assessment.
The evaluated rule snapshot is preserved and replayable in frozen-v3/Backend.
"""
import hashlib
import importlib.util
import json
from pathlib import Path

from Backend.numeric_discovery import CompilationContext, discover_numeric_loops, build_compiler_tuning_candidate
from Backend.numeric_harness import select_harness_function, select_program_harness, build_function_harness, build_program_harness
from Backend.egunov_optimizer import PORTFOLIO

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'eval/egunov_numeric_corpus'


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def main():
    manifest = json.loads((DATA / 'frozen-50.json').read_text())
    spec = importlib.util.spec_from_file_location('old_numeric_harness', DATA / 'frozen-v3/Backend/numeric_harness.py')
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    records = []
    for row in manifest['records']:
        source = ROOT / row['source']['path']
        raw = source.read_bytes()
        if sha(raw) != row['source']['sha256']:
            raise ValueError('original changed')
        r = json.loads((Path('/results') / row['id'] / 'report.json').read_text())
        ctx = CompilationContext(**row['context'])
        ctx = CompilationContext((*ctx.arguments, '-I', str(source.parent)), ctx.directory, ctx.origin)
        inventory = discover_numeric_loops(source, ctx)
        selector = select_program_harness if row['harness'].get('program_harness') else lambda x: select_harness_function(x, row['source']['language'])
        fn = selector(inventory)
        same_scope = fn['usr'] == row['function_usr']
        old_fn = next(f for f in r['inventory']['function_records'] if f['usr'] == row['function_usr'])
        dummy = '/tmp/source' + source.suffix
        builder = build_program_harness if row['harness'].get('program_harness') else build_function_harness
        old_builder = old.build_program_harness if row['harness'].get('program_harness') else old.build_function_harness
        if row['harness'].get('program_harness'):
            old_fn = {**old_fn, 'program_harness': True}
        current_harness = builder(dummy, fn, row['source']['language'])[0]
        evaluated_harness = old_builder(dummy, old_fn, row['source']['language'])[0]
        starts = tuple(l['start'] for l in inventory['loops'] if l['compiler_tuning_candidate'] and (fn.get('program_harness') or l['function_usr'] == fn['usr']))
        candidates = []
        for label, factor, strategy in PORTFOLIO:
            tested = Path('/results') / row['id'] / (label + source.suffix)
            generated = build_compiler_tuning_candidate(raw, inventory, factor=factor, strategy=strategy, selected_starts=starts)
            candidates.append({'strategy': label, 'same_sha256': sha(generated) == sha(tested.read_bytes())})
        record = {'id': row['id'], 'scope_unchanged': same_scope,
                  'include_main_collisions': inventory['include_harness_main_collisions'],
                  'harness_bytes_unchanged': current_harness == evaluated_harness, 'candidates': candidates}
        records.append(record)
        if not same_scope or current_harness != evaluated_harness or not all(c['same_sha256'] for c in candidates):
            raise ValueError('assessed scope/harness/candidate changed: ' + row['id'])
    result = {'source_count': len(records), 'candidate_byte_identity_checks': 3 * len(records),
              'harness_byte_identity_checks': len(records),
              'post_assessment_rule_change': 'Other identifiers named main require an unchanged linked program harness; the include harness is refused.',
              'new_numeric_assessment': False, 'new_measurements': False,
              'evaluated_rule_snapshot': 'eval/egunov_numeric_corpus/frozen-v3/Backend',
              'records': records}
    (Path('/results') / 'post-assessment-contract-check.json').write_text(json.dumps(result, indent=2))
    hardened = {**manifest, 'rule_files': {name: sha((ROOT / name).read_bytes()) for name in manifest['rule_files']},
                'post_assessment_intake_hardening': result['post_assessment_rule_change'],
                'assessment_rule_snapshot': result['evaluated_rule_snapshot'],
                'assessment_not_repeated': True, 'all_accepted_sources_harnesses_candidates_identical': True}
    (Path('/results') / 'frozen-50-hardened.json').write_text(json.dumps(hardened, indent=2))
    print(json.dumps({k: v for k, v in result.items() if k != 'records'}))


if __name__ == '__main__':
    main()
