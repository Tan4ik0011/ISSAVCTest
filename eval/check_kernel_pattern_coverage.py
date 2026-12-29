"""Read-only recognition pass of the unchanged frozen corpus; no timings."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from Backend.numeric_discovery import CompilationContext
from Backend.numeric_kernel_patterns import discover_kernel_patterns, selected_function_scope

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', default='/results/kernel-pattern-coverage.json')
    args = parser.parse_args()
    manifest_path = ROOT/'eval/egunov_numeric_corpus/frozen-50.json'
    manifest = json.loads(manifest_path.read_text())
    records = []
    review = json.loads((ROOT/'work/egunov-prospects-20261003.json').read_text())
    reviewed = {r['id']: r for r in review['records'] if r['structural_shortlist'] or r['conditional_structure_only']}
    for row in manifest['records']:
        source = ROOT/row['source']['path']
        assert hashlib.sha256(source.read_bytes()).hexdigest() == row['source']['sha256']
        previous = json.loads((ROOT/'work/egunov-portfolio-row-regions-v7'/row['id']/'report.json').read_text())
        assert previous['source_sha256'] == row['source']['sha256']
        assert previous['harness']['function_usr'] == row['function_usr']
        assert previous['cases'] == row['cases']
        fn = {'usr': row['function_usr'], 'program_harness': previous['harness'].get('program_harness', False)}
        result = discover_kernel_patterns(source, CompilationContext(**row['context']),
            function_usrs=selected_function_scope(previous['inventory'], fn))
        expected = reviewed.get(row['id'], {}).get('reviewed_loops', [])
        found = {p['line']: p for p in result['patterns']}
        matches = [{'line': e['line'], 'matched': e['line'] in found and found[e['line']]['source_sha256'] == e['snippet_sha256']}
                   for e in expected]
        records.append({'id': row['id'], 'source': row['source']['path'], 'source_sha256': row['source']['sha256'],
                        'reviewed_target': bool(expected), 'reviewed_matches': matches,
                        'function_usr': row['function_usr'], 'context': row['context'],
                        'original_qualified_previously': previous['baseline']['qualified'], **result})
        print(row['id'], [(p['line'],p['family']) for p in result['patterns']], flush=True)
    summary = {'sources': len(records), 'recognized_sources': sum(bool(r['patterns']) for r in records),
               'phases_by_family': dict(Counter(p['family'] for r in records for p in r['patterns'])),
               'parse_failures': sum(bool(r['errors']) for r in records), 'new_timings_run': False,
               'reviewed_21_sources_fully_recognized': sum(r['reviewed_target'] and all(m['matched'] for m in r['reviewed_matches']) for r in records),
               'recognition_is_not_transformation_or_gain': True}
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    provenance = {'manifest_sha256': hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
                  'rule_sha256': {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
                                  for name in ('Backend/numeric_kernel_patterns.py','Backend/numeric_discovery.py',
                                               'eval/check_kernel_pattern_coverage.py')},
                  'scope': 'frozen callable function; main and its same-file reachable callees',
                  'original_and_candidate_qualification_reused_from': 'row-regions-v7; no new qualification claimed'}
    output.write_text(json.dumps({'summary': summary, 'provenance': provenance, 'records': records}, ensure_ascii=False, indent=2))
    print(json.dumps(summary), flush=True)
    assert summary['reviewed_21_sources_fully_recognized'] == 21
    assert summary['parse_failures'] == 0


if __name__ == '__main__':
    main()
