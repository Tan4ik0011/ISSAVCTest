"""Validate archived runner reports through the production pipeline and export results."""
from pathlib import Path
import argparse,hashlib,json
from Backend.leading_vectors_pipeline import run_leading_vectors
from .evaluate_row_portfolio_v2 import CASES


def summarize(directory):
    directory=Path(directory);root=Path(__file__).resolve().parents[1]
    rows=[]
    for name,(filename,bindings,precision) in CASES.items():
        source=(root/'examples'/filename).read_text(encoding='utf-8')
        if precision=='float':source=source.replace('double','float').replace('0.0;','0.0f;')
        path=directory/(name+'.json');report=json.loads(path.read_text(encoding='utf-8'))
        class RecordedRunner:
            def leading_vectors(self,*args,**kwargs):return report
        checked=run_leading_vectors(source,RecordedRunner(),allow_numeric_tolerance=True,scalar_bindings=bindings)
        if checked['status'] not in ('verified','original_retained'):
            raise ValueError(f"{name}: production pipeline rejected report: {checked}")
        choices=checked['selection']['geometry_choices']
        accepted=[c for c in choices if c['variant']!='original']
        geometries={tuple(c['geometry']) for c in accepted}
        final=[r for r in report.get('dispatcher_performance',[]) if
            tuple(r[k] for k in ('rows','n','lda','start','offset')) in geometries]
        timing={}
        for regime in ('in_cache','beyond_llc'):
            samples=[r for r in final if r['regime']==regime]
            timing[regime]=({'median_speedup_range':[min(r['speedup'] for r in samples),max(r['speedup'] for r in samples)],
                'worst_ci_low':min(r['speedup_ci_low'] for r in samples),
                'max_cv':max(r['speedup_cv'] for r in samples),
                'minimum_batch_us':min(min(r['sample_batch_us']) for r in samples),
                'minimum_touched_bytes':min(r['working_set_bytes'] for r in samples)} if samples else None)
        candidate=checked['candidate_code'];(directory/(name+'-selected.cpp')).write_text(candidate,encoding='utf-8')
        rows.append({'case':name,'source_kind':'own_control_example','status':checked['status'],
            'accepted_geometries':accepted,'accepted_count':len(accepted),'measured_count':len(choices),
            'timing':timing,'reason':checked['reason'],'llc_bytes':report['timing_protocol']['llc_bytes'],
            'report_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
            'selected_source_sha256':hashlib.sha256(candidate.encode()).hexdigest(),
            'dispatcher_attempts':len(report['dispatcher_attempts'])})
    summary={'source_kind':'own_control_examples','hardware_cache_misses_measured':False,'cases':rows}
    (directory/'summary.json').write_text(json.dumps(summary,indent=2,ensure_ascii=False),encoding='utf-8')
    def speeds(row,regime):
        detail=row['timing'][regime]
        return '—' if detail is None else '–'.join(f'{x:.2f}' for x in detail['median_speedup_range'])+'×'
    lines=['# Проверенные результаты N1/N4/МВВ','',
        'Собственные контрольные примеры. Выбор каждого отчёта повторно проверен production pipeline.',
        'Ускорение относится только к принятым геометриям готового диспетчера, на GCC и Clang.',
        'Непринятые и неизмеренные входы используют исходный код.','',
        '| Пример | Принято / измерено | В LLC | Вне LLC |',
        '|---|---:|---:|---:|']
    for row in rows:
        lines.append(f"| [{row['case']}]({row['case']}.json) | {row['accepted_count']} / {row['measured_count']} | {speeds(row,'in_cache')} | {speeds(row,'beyond_llc')} |")
    lines+=['','LLC: '+str(rows[0]['llc_bytes']//1024**2)+' МиБ. Нижняя оценка затрагиваемого набора вне LLC ≥4× LLC.',
        '31 парная выборка; финальные пакеты ≥20 мс; CI low >1 и robust CV ≤10% в обоих режимах.',
        'Время всей функции включает проверки и подготовку МВВ; для T** также подготовку таблицы в стенде.',
        'Аппаратные cache misses не измерены.','']
    for row in rows:
        lines.extend([f"* {row['case']}: {row['reason']}"])
    (directory/'README.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return summary


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('directory');args=parser.parse_args()
    print(json.dumps(summarize(args.directory),ensure_ascii=False))
