"""Evaluate the frozen region population inside the isolated runner.

Legacy recognition is reported separately; its earlier correctness evidence
is not added to the new region campaign's counts.
"""
from dataclasses import asdict
import argparse, difflib, json, sys
from pathlib import Path
from Backend.benchmarker import BenchmarkEngine
from Backend.checked_gramschmidt import ROOT, GSContext, sha, _parse, inspect_gramschmidt
from Backend.gramschmidt_ast import K, walk
from Backend.checked_projection_region import analyze_projection_region
from Backend.projection_region_runner import run_region_job, select_region_contexts

DATA = ROOT / 'eval/projection_region_coverage'

def validate_frozen():
    manifest = json.loads((DATA/'manifest.json').read_text())
    protocol = json.loads((DATA/'protocol.json').read_text())
    if sha((DATA/'rule-freeze.json').read_bytes()) != manifest['rule_freeze_sha256']:
        raise ValueError('rule freeze changed')
    for path, digest in json.loads((DATA/'rule-freeze.json').read_text())['files'].items():
        if sha((ROOT/path).read_bytes()) != digest:
            raise ValueError('frozen rule/harness changed: '+path)
    if sha((DATA/'protocol.json').read_bytes()) != manifest['protocol_sha256']:
        raise ValueError('protocol changed')
    for rec in manifest['records']:
        if sha((ROOT/rec['path']).read_bytes()) != rec['sha256']:
            raise ValueError('frozen source changed: '+rec['id'])
    return manifest, protocol

def inspect(source, ctx):
    found = False
    try:
        name = '/app/isac_projection_region.c'
        tu = _parse(source, ctx, name)
        found = any(f.kind == K.FUNCTION_DECL and f.is_definition()
                    and f.location.file and f.location.file.name == name
                    and sum(n.kind == K.FOR_STMT for n in walk(f)) >= 3
                    for f in tu.cursor.get_children())
        binding = analyze_projection_region(source, ctx)
        return {'found': found, 'legal': True, 'ir': asdict(binding.ir)}
    except ValueError as exc:
        return {'found': found, 'legal': False,
                'reason_code': getattr(exc, 'code', 'unsupported'), 'reason': str(exc)}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', default='/results')
    parser.add_argument('--only')
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args()
    out = Path(args.output); out.mkdir(exist_ok=True)
    manifest, protocol = validate_frozen()
    manifest_sha = sha((DATA/'manifest.json').read_bytes())
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002, performance_samples=31)
    records = []; ctx = GSContext('double', 32, 33, 0)
    for rec in manifest['records']:
        if args.only and args.only != rec['id']: continue
        dest = out/(rec['id']+'.json'); source = (ROOT/rec['path']).read_text()
        if args.resume and dest.exists():
            record = json.loads(dest.read_text())
            if record['source_sha256'] != rec['sha256'] or record['manifest_sha256'] != manifest_sha:
                raise ValueError('stale checkpoint')
            records.append(record); continue
        inspection = inspect(source, ctx)
        legacy = inspect_gramschmidt(source, ctx)
        record = {**rec, 'source_sha256': rec['sha256'], 'manifest_sha256': manifest_sha,
                  'before': legacy, 'new_region': inspection,
                  'combined_legal': inspection['legal'] or legacy['legal'],
                  'correctly_replaced': False, 'confirmed_acceleration': False,
                  'numeric_cases': 0, 'verification_builds': 0,
                  'timing_configurations': 0, 'timing_processes': 0,
                  'timing_sample_series': 0, 'selected_contexts': 0}
        if inspection['legal']:
            print(json.dumps({'stage': 'source', 'id': rec['id']}), file=sys.stderr, flush=True)
            report = run_region_job(engine, source, protocol)
            if not report['success'] or report['selection'] != select_region_contexts(report, protocol):
                raise ValueError('selection mismatch')
            record['report'] = report
            record['correctly_replaced'] = report['validation_passed']
            record['numeric_cases'] = sum(r['cases'] for r in report['verification'])
            record['verification_builds'] = len(report['verification'])
            measurements = report['measurements']
            keys = ('scalar_type','m_capacity','n_capacity','padding','compiler')
            record['timing_configurations'] = len({tuple(r[k] for k in (*keys,'profile','scope')) for r in measurements})
            record['timing_processes'] = len({tuple(r[k] for k in (*keys,'run_index')) for r in measurements})
            record['timing_sample_series'] = len(measurements)
            record['selected_contexts'] = sum(s['selected_variant'] == 'columns_avx2' for s in report['selection'])
            record['confirmed_acceleration'] = bool(record['selected_contexts'])
            for selection in report['selection']:
                c = selection['context']; candidate = report['candidates'][json.dumps(c,sort_keys=True)]
                stem = f"{rec['id']}.{c['scalar_type']}.M{c['m_capacity']}.N{c['n_capacity']}.P{c['padding']}"
                selected = candidate['code'] if selection['selected_variant'] == 'columns_avx2' else source
                (out/(stem+'.candidate.c')).write_text(candidate['code'])
                (out/(stem+'.selected.c')).write_text(selected)
                (out/(stem+'.diff')).write_text(''.join(difflib.unified_diff(source.splitlines(True),candidate['code'].splitlines(True),fromfile=rec['id']+'.c',tofile=stem+'.candidate.c')))
                (out/(stem+'.context.json')).write_text(json.dumps({**selection, 'source_sha256': sha(source.encode()),
                    'selected_sha256': sha(selected.encode()), 'plan': candidate['plan'], 'ir': candidate['ir'],
                    'region': candidate['region'], 'compile_flags': GSContext(**c).flags()}, indent=2))
        else:
            (out/(rec['id']+'.selected.c')).write_text(source)
            if legacy['legal']:
                record['preserved_legacy_evidence'] = 'work/gramschmidt-semantic-20261002/polybench_original.json'
        record['expectation_met'] = inspection['legal'] == rec['expected_new_region'] and legacy['legal'] == rec.get('expected_legacy',False)
        dest.write_text(json.dumps(record,indent=2)); records.append(record)
        print(json.dumps({'stage':'source_complete','id':rec['id'],'legal':inspection['legal'],
                         'correct':record['correctly_replaced'],'selected_contexts':record['selected_contexts']}),file=sys.stderr,flush=True)
    validate_frozen()
    summary = {'schema_version':1,'manifest_sha256':manifest_sha,'rule_unchanged':True,
               'records': [{k:v for k,v in r.items() if k!='report'} for r in records]}
    (out/'summary.json').write_text(json.dumps(summary,indent=2)); print(json.dumps(summary,indent=2))

if __name__ == '__main__': main()
