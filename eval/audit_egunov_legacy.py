"""Compare existing checked routes on the *same* frozen, unchanged 50 files.

These are route results, including each route's compilation contract. A
preprocessor/context rejection is not evidence that the computation is absent.
No extraction, renaming, include replacement or source adaptation is performed.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from Backend.checked_gramschmidt import discover_gramschmidt_plan
from Backend.checked_leading_vectors import discover_leading_vectors_plans
from Backend.checked_projection_region import discover_projection_plan
from Backend.checked_typed_projection import discover_typed_plan
from Backend.checked_transformations import discover_checked_plans

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', default='/app/eval/egunov_numeric_corpus/frozen-50.json')
    parser.add_argument('--output', default='/results/legacy-route-coverage.json')
    args = parser.parse_args()
    manifest = json.loads(Path(args.manifest).read_text())
    routes = {
        'rows_N1_N4_MVV': discover_leading_vectors_plans,
        'typed_dot_scale_store_update': discover_typed_plan,
        'projection_region': discover_projection_plan,
        'gram_schmidt': discover_gramschmidt_plan,
        'other_checked_templates': discover_checked_plans,
    }
    records = []
    for row in manifest['records']:
        raw = (ROOT / row['source']['path']).read_bytes()
        if hashlib.sha256(raw).hexdigest() != row['source']['sha256']:
            raise ValueError('original changed: ' + row['id'])
        results = {}
        for name, discover in routes.items():
            try:
                plan = discover(raw.decode('utf-8-sig'))
                count = len(plan) if isinstance(plan, (tuple, list)) else int(plan is not None)
                results[name] = {'plans': count, 'status': 'offered' if count else 'not_applicable'}
            except (ValueError, RuntimeError, OSError) as exc:
                results[name] = {'plans': 0, 'status': 'refused',
                                 'code': getattr(exc, 'code', 'unsupported'), 'reason': str(exc)}
        records.append({'id': row['id'], 'source_sha256': row['source']['sha256'], 'routes': results})
        print(row['id'], flush=True)
    result = {
        'scope': 'existing public checked routes on full unchanged original translation units',
        'native_context_computational_recall_not_measured': True,
        'sources': len(records),
        'sources_with_any_plan': sum(any(r['plans'] for r in x['routes'].values()) for x in records),
        'sources_per_route': {name: sum(bool(x['routes'][name]['plans']) for x in records) for name in routes},
        'rejections_per_route': {name: dict(Counter(x['routes'][name].get('code', x['routes'][name]['status']) for x in records)) for name in routes},
        'records': records,
    }
    Path(args.output).write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in result.items() if k != 'records'}))


if __name__ == '__main__':
    main()
