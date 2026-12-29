"""Evidence ledger; count implementations, comparisons and timing separately."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def summarize(manifest, directory):
    records = []
    timing_status = Counter()
    for row in manifest['records']:
        path = directory / row['id'] / 'report.json'
        r = json.loads(path.read_text())
        attempts = r.get('attempts', [])
        passed = [a for a in attempts if a.get('correctness', {}).get('correct')]
        inventory = r.get('inventory', row['source'])
        harness = r.get('harness', row['harness'])
        tested_loops = [l for l in inventory.get('loops', [])
                        if l.get('compiler_tuning_candidate') and
                        (harness.get('program_harness') or l['function_usr'] == row['function_usr'])]
        changed = {c: any(a.get('metrics', {}).get('compiler_application', {}).get(c, {}).get('function_instructions_changed') for a in passed)
                   for c in ('GCC', 'Clang')}
        timings = [a['timing'] for a in attempts if a.get('timing')]
        for t in timings:
            timing_status.update(x['status'] for x in t.get('compilers', {}).values())
        batches = [a['batch_correctness'] for a in attempts if a.get('batch_correctness')]
        reasons = sorted({r['error']} if r.get('error') else
                         {a['correctness'].get('reason', 'unknown') for a in attempts if not a.get('correctness', {}).get('correct')})
        reasons = sorted(set(reasons) | {
            b.get('reason', 'batch_validation_failed') for b in batches
            if not b.get('correct')
        })
        qualified = r.get('baseline', {}).get('qualified', False)
        if not qualified and not reasons:
            reasons = [r.get('baseline', {}).get('reason', 'baseline_input_contract_failed')]
        exported = directory / row['id'] / ('selected' + Path(row['source']['path']).suffix)
        originals_unchanged = sha(ROOT / row['source']['path']) == row['source']['sha256']
        selected_original_exact = r.get('released_variant') != 'original' or sha(exported) == row['source']['sha256']
        regular_comparisons = sum(len(a.get('correctness', {}).get('checks', [])) for a in attempts)
        batch_comparisons = sum(len(b['checks']) for b in batches)
        batch_invocations = sum(sum(bool(c.get('correct')) for c in b['checks']) * b['batch_count'] for b in batches)
        modelled = any(l.get('before') and l.get('after') for a in attempts for l in a.get('metrics', {}).get('loops', []))
        records.append({
            'id': row['id'], 'source_path': row['source']['path'], 'url': row['source']['url'],
            'repository': row['source']['repo'], 'language': row['source']['language'],
            'previously_seen_repository': row['source']['previously_seen'],
            'source_sha256': row['source']['sha256'], 'source_unchanged': originals_unchanged,
            'scope': harness.get('function', row['function_name']),
            'standalone_program': harness.get('program_harness', False),
            'found_loops': len(tested_loops), 'all_loop_count': len(inventory.get('loops', [])),
            'baseline_qualified': qualified, 'candidate_attempts': len(attempts),
            'compiler_candidate_constructed': any(a.get('candidate_sha256') for a in attempts) or any((directory / row['id']).glob('vector_unroll_2.*')),
            'correct_candidates': len(passed), 'changed_instructions': changed,
            'complete_cost_model_before_after': modelled,
            'regular_observable_comparisons': regular_comparisons,
            'batch_observable_comparisons': batch_comparisons,
            'batch_candidate_function_invocations': batch_invocations,
            'measurement_configurations': sum(len(t.get('compilers', {})) for t in timings),
            'measurement_pairs': sum(x.get('sample_count', 0) for t in timings for x in t.get('compilers', {}).values()),
            'confirmation_configurations': len(r.get('independent_confirmation', {}).get('compilers', {})),
            'released_variant': r.get('released_variant', 'original'),
            'confirmed_speedup': r.get('released_variant', 'original') != 'original',
            'original_fallback_byte_exact': selected_original_exact,
            'reasons': reasons, 'baseline_invalid_cases': len(r.get('baseline', {}).get('invalid_baseline_inputs', [])),
            'report': str(path.relative_to(ROOT)),
        })
    counts = {
        'source_files': len(records), 'repositories': len({r['repository'] for r in records}),
        'languages': dict(Counter(r['language'] for r in records)),
        'scope_counts': dict(Counter('standalone_program' if r['standalone_program'] else 'called_function' for r in records)),
        'new_repository_sources': sum(not r['previously_seen_repository'] for r in records),
        'sources_found': sum(bool(r['found_loops']) for r in records),
        'sources_baseline_qualified': sum(r['baseline_qualified'] for r in records),
        'sources_with_constructed_candidate': sum(r['compiler_candidate_constructed'] for r in records),
        'sources_with_correct_candidate': sum(bool(r['correct_candidates']) for r in records),
        'sources_with_changed_instructions': {c: sum(r['changed_instructions'][c] for r in records) for c in ('GCC', 'Clang')},
        'sources_with_both_cost_models': sum(r['complete_cost_model_before_after'] for r in records),
        'confirmed_speedup_sources': sum(r['confirmed_speedup'] for r in records),
        'regular_observable_comparisons': sum(r['regular_observable_comparisons'] for r in records),
        'batch_observable_comparisons': sum(r['batch_observable_comparisons'] for r in records),
        'batch_candidate_function_invocations': sum(r['batch_candidate_function_invocations'] for r in records),
        'measurement_configurations': sum(r['measurement_configurations'] for r in records),
        'measurement_pairs': sum(r['measurement_pairs'] for r in records),
        'confirmation_configurations': sum(r['confirmation_configurations'] for r in records),
        'timing_statuses': dict(timing_status),
        'all_original_sources_byte_exact': all(r['source_unchanged'] for r in records),
        'all_released_originals_byte_exact': all(r['original_fallback_byte_exact'] for r in records),
    }
    return {'counts': counts, 'records': records}


def markdown(result):
    lines = [
        '| № | Оригинал / проверяемая область | Найдено циклов | Допустима генерация подсказок; кандидат построен | Корректных вариантов | Машинный код области GCC / Clang изменён | Ускорение подтверждено | Отказ / ограничение |',
        '|---|---|---:|---|---:|---|---|---|',
    ]
    yn = lambda x: 'да' if x else 'нет'
    for r in result['records']:
        source = Path(r['source_path']).name
        scope = r['scope'].replace('|', '\\|')
        reason = '; '.join(r['reasons']).replace('|', '\\|').replace('\n', ' ') or 'выигрыш не подтверждён на обоих компиляторах'
        code = ' / '.join(yn(r['changed_instructions'][c]) for c in ('GCC', 'Clang'))
        url = quote(r['url'], safe=':/%')
        lines.append(f"| {r['id']} | [{source}]({url}) / `{scope}` | {r['found_loops']} | {yn(r['compiler_candidate_constructed'])} | {r['correct_candidates']} | {code} | {yn(r['confirmed_speedup'])} | {reason} |")
    return '\n'.join(lines) + '\n'


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--manifest', default='eval/egunov_numeric_corpus/frozen-50.json')
    p.add_argument('--results', required=True)
    p.add_argument('--output', required=True)
    args = p.parse_args()
    result = summarize(json.loads((ROOT / args.manifest).read_text()), ROOT / args.results)
    output = ROOT / args.output
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
    output.with_suffix('.coverage.md').write_text(markdown(result), encoding='utf-8')
    print(json.dumps(result['counts'], ensure_ascii=False))


if __name__ == '__main__':
    main()
