"""Offline prospects audit of the fixed 50-source corpus.

Structural annotations are a manual review of exact hashed source intervals,
not rewrite legality proofs. SPV describes GCC's existing scalar/vector loop
cost ratio; only GS>1 would support an additional modelled improvement.
"""
import argparse,collections,hashlib,json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
RUNS=('egunov-portfolio-50-v3-20261003','egunov-portfolio-row-regions-v6','egunov-portfolio-row-regions-v7')
# Lines reviewed in the original sources, within the frozen function or the
# same-file call closure of main. No annotations enter production generators.
REVIEW={
 1:([62],'dot','Два непрерывных массива; короткая редукция. Уже преобразован, дополнительный выигрыш не подтверждён.'),
 2:([23],'moments','Четыре суммы и произведения массивов; нужны несколько SIMD-аккумуляторов и отдельная модель редукции.'),
 5:([44],'row_axpy','Обновление строк общей ведущей строкой; коэффициент вычисляется до внутреннего цикла. Нужны доказательство непересечения строк и модель подготовки.'),
 6:([60],'row_dot','Jacobi: общий values_old неизменен внутри прохода; диагональ нужно исключить маской или разделением диапазона.'),
 7:([63],'row_dot','Seidel: SIMD только внутри dot; порядок строк сохранить, общий вектор меняется после каждой строки.'),
 9:([89,93],'vector_axpy','Два покомпонентных обновления; нужны доказательство aliasing и представление фазы update без dot.'),
 10:([32,34,38],'projection','QR: dot, обновление и норма; требуется модель vector<vector>, сохранение порядка ортогонализации и проверка округления.'),
 13:([53],'row_dot','Seidel со стандартными контейнерами; исключение диагонали, сохранение порядка строк и модель памяти контейнера.'),
 18:([31,41],'row_axpy_and_dot','Исключение Гаусса и обратный ход: обновления общей ведущей строкой и редукции; внешние зависимости сохраняются.'),
 19:([63],'row_dot','Seidel: inner dot можно исследовать отдельно; преобразование всех строк одновременно недопустимо без анализа зависимостей.'),
 22:([94],'vector_axpy','Покомпонентное обновление с постоянным dx; нужен update-only генератор и проверка aliasing.'),
 26:([48,93],'row_axpy_and_dot','Обновления ведущей строкой и dot обратного хода с убывающим индексом; нужны генераторы обоих направлений.'),
 34:([20],'moments','Суммы x, y, xy, x²; цель — проход по данным, а не отдельное обновление длины 3.'),
 38:([17,45],'row_axpy_and_dot','Исключение и dot обратного хода; печать промежуточных матриц сохраняется и может доминировать во времени программы.'),
 41:([48,58,72,81],'row_dot','LU и треугольные решения: редукции; доступ к столбцу U раздельных строк требует собственного стоимостного анализа.'),
 42:([60],'row_dot','Jacobi: неизменный общий values_old, исключение диагонали и scalar output после полного dot.'),
 45:([53],'row_dot','Jacobi: общий x читается, выход пишется в x_new; нужны модель vector<vector> и сохранение границ.'),
 46:([18,43,65],'moments_and_row_kernels','Моменты аппроксимации и решение системы; большие моменты и маленькая вспомогательная матрица оцениваются раздельно.'),
 49:([54],'multiple_dot','Две редукции для коэффициента Рэлея; потребуется несколько аккумуляторов. Нормализация не считается доказательством эффективности dot.'),
}
CONDITIONAL={
 35:([180],'variance','Есть подходящая FP-редукция дисперсии, но исходная программа не прошла текущую квалификацию; не включена в рабочий shortlist.'),
 39:([132],'variance','Есть FP-редукция квадратов отклонений, но исходная программа не прошла текущую квалификацию; не включена в рабочий shortlist.'),
}
sha=lambda raw:hashlib.sha256(raw).hexdigest()

def reachable_scope(report,usr):
    scope={usr};known={f['usr']:f for f in report['inventory']['function_records']}
    if report['harness'].get('program_harness'):
        queue=list(scope)
        while queue:
            for callee in known.get(queue.pop(),{}).get('callees',[]):
                if callee in known and callee not in scope:scope.add(callee);queue.append(callee)
    return scope

def metric_record(report):
    pairs=[];decisions=collections.Counter();gs=[]
    for attempt in report.get('attempts',[]):
        if not attempt.get('correctness',{}).get('correct'):continue
        for loop in attempt.get('metrics',{}).get('loops',[]):
            before,after=loop.get('before'),loop.get('after');change=loop.get('change',{})
            decisions[change.get('decision','unknown')]+=1
            if before and after:
                for value in (before,after):
                    assert value['vectorization_applied'] and value['metrics']['evidence']=='compiler_cost_model'
                    metric=value['metrics']
                    assert metric['vector_cost']>0 and abs(metric['SPV']-metric['scalar_cost']/metric['vector_cost'])<1e-12
                if change.get('GS') is not None:
                    assert abs(change['GS']-after['metrics']['SPV']/before['metrics']['SPV'])<1e-12
                item={'loop_start':loop['loop_start'],'line':loop['line'],'model_line':before['line'],
                      'strategy':attempt['strategy'],'SPV_before':before['metrics']['SPV'],
                      'SPV_after':after['metrics']['SPV'],'GS':change.get('GS'),
                      'setup_before':change.get('setup_cost_before'),'setup_after':change.get('setup_cost_after'),
                      'U_before':before['metrics'].get('U'),'U_after':after['metrics'].get('U')}
                pairs.append(item)
                if item['GS'] is not None:gs.append(item['GS'])
    values=[p['SPV_before'] for p in pairs if p['SPV_before'] is not None]
    return {'comparable_cost_pairs':pairs,'max_baseline_SPV':max(values,default=None),
            'max_GS':max(gs,default=None),'GS_gt1':any(x>1 for x in gs),
            'baseline_SIMD_model_positive':any(x>1 for x in values),
            'decision_counts':dict(decisions)}

def audit(output):
    manifest_path=ROOT/'eval/egunov_numeric_corpus/frozen-50.json'
    manifest=json.loads(manifest_path.read_text());records=[]
    for row in manifest['records']:
        number=int(row['id'].split('-')[1]);source=ROOT/row['source']['path'];raw=source.read_bytes()
        assert sha(raw)==row['source']['sha256']
        reports={run:json.loads((ROOT/'work'/run/row['id']/'report.json').read_text()) for run in RUNS}
        for report in reports.values():
            assert report['source_sha256']==sha(raw)
            assert report['harness']['function_usr']==row['function_usr']
            assert report['cases']==row['cases']
        report=reports[RUNS[-1]];scope=reachable_scope(report,row['function_usr'])
        annotation=REVIEW.get(number) or CONDITIONAL.get(number);evidence=[]
        if annotation:
            for line in annotation[0]:
                loop,=[l for l in report['inventory']['loops'] if l['line']==line and l['function_usr'] in scope]
                snippet=raw[loop['start']:loop['end']]
                evidence.append({'line':line,'function':loop['function'],'start':loop['start'],'end':loop['end'],
                                 'snippet_sha256':sha(snippet),'original_code':snippet.decode('utf-8')})
        qualified=bool(report['baseline']['qualified']) and any(a['correctness']['correct'] for a in report['attempts'])
        if number in REVIEW:assert qualified,row['id']
        if number in CONDITIONAL:assert not qualified,row['id']
        models={run:metric_record(r) for run,r in reports.items()}
        model=models[RUNS[-1]]
        kernel_pairs=[p for p in model['comparable_cost_pairs'] if annotation and p['line'] in annotation[0]]
        kernel_spv=max((p['SPV_before'] for p in kernel_pairs if p['SPV_before'] is not None),default=None)
        records.append({'id':row['id'],'source':row['source'],'scope':report['harness']['function'],
            'report_sha256_by_run':{run:sha((ROOT/'work'/run/row['id']/'report.json').read_bytes()) for run in RUNS},
            'baseline_and_candidate_qualified':qualified,
            'structural_shortlist':number in REVIEW,'conditional_structure_only':number in CONDITIONAL,
            'kernel_family':annotation[1] if annotation else None,'structural_note':annotation[2] if annotation else 'В проверяемой области не выделен кандидат выбранных dot/update/moments семейств; это не запрет любой другой SIMD-оптимизации.',
            'reviewed_loops':evidence,'metrics_by_run':models,
            'max_reviewed_kernel_SPV':kernel_spv,
            'metric_supported_shortlist':number in REVIEW and kernel_spv is not None and kernel_spv>1,
            'released_variant':report['released_variant'],'measured_gain_confirmed':report['released_variant']!='original'})
    assert len(records)==50
    counts={'sources':50,'structural_shortlist':sum(r['structural_shortlist'] for r in records),
        'metric_supported_structural_shortlist':sum(r['metric_supported_shortlist'] for r in records),
        'structural_shortlist_without_comparable_model':sum(r['structural_shortlist'] and not r['metric_supported_shortlist'] for r in records),
        'conditional_unqualified_sources':sum(r['conditional_structure_only'] for r in records),
        'outside_reviewed_kernel_families':sum(not r['structural_shortlist'] and not r['conditional_structure_only'] for r in records),
        'confirmed_whole_operation_gains':sum(r['measured_gain_confirmed'] for r in records),
        'modelled_additional_GS_gt1':sum(any(m['GS_gt1'] for m in r['metrics_by_run'].values()) for r in records),
        'alignment_U_known':sum(any(p['U_before'] is not None and p['U_after'] is not None for m in r['metrics_by_run'].values() for p in m['comparable_cost_pairs']) for r in records)}
    runs={run:{'comparable_model_sources':sum(bool(r['metrics_by_run'][run]['comparable_cost_pairs']) for r in records),
        'positive_baseline_SPV_sources':sum(r['metrics_by_run'][run]['baseline_SIMD_model_positive'] for r in records),
        'additional_GS_gt1_sources':sum(r['metrics_by_run'][run]['GS_gt1'] for r in records)} for run in RUNS}
    result={'counts':counts,'run_counts':runs,'criteria':{'structural':'manual exact-source review: qualified source with dot, independent linear update, projection or FP moments; outer dependencies retained',
        'metric_supported':'structural shortlist plus an applied, comparable original/candidate GCC cost model on a reviewed kernel with original SPV>1',
        'additional_improvement':'GS=SPV_after/SPV_before >1, not original SPV>1',
        'not_a_legality_or_speedup_proof':True,'new_timings_run':False,
        'missing_inputs':['runtime alignment U','calibrated cache miss probabilities','whole-operation dynamic weights','cost of future N1/N4/MVV preparation and tails']},
        'manifest_sha256':sha(manifest_path.read_bytes()),'records':records}
    output.write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf-8')
    lines=['# Перспективность N1/N4/МВВ по 50 исходникам',
        '',f'Структурный shortlist: {counts["structural_shortlist"]}/50. Из них положительная исходная модель SIMD есть у {counts["metric_supported_structural_shortlist"]}; для {counts["structural_shortlist_without_comparable_model"]} сопоставимой модели нет.',
        '', 'SPV исходника характеризует уже выбранную GCC векторизацию. Это не оценка дополнительного ускорения N1/N4/МВВ относительно текущего -O3. Во всех трёх прогонах GS не вырос; U и модель кеш-промахов отсутствуют. Shortlist задаёт очередь для проверки, не обещание выигрыша.',
        '', 'Два дополнительных источника содержат похожую редукцию, но не прошли текущую квалификацию оригинала. Они не добавлены к 19 рабочим кандидатам. Остальные 29 требуют других преобразований либо не дают подходящего dot/update ядра в сохранённой области.',
        '', '| ID | Исходник | Кандидат | SPV выбранного ядра, максимум | GS, максимум | Область и ограничение |',
        '|---|---|---|---:|---:|---|']
    for r in records:
        model=r['metrics_by_run'][RUNS[-1]];fmt=lambda x:'—' if x is None else f'{x:.6f}'
        label='да, есть модель' if r['metric_supported_shortlist'] else 'да, пока без модели' if r['structural_shortlist'] else 'условный, оригинал не квалифицирован' if r['conditional_structure_only'] else 'не выбран'
        refs=', '.join(f'L{l["line"]}' for l in r['reviewed_loops'])
        note=(refs+'; ' if refs else '')+r['structural_note']
        lines.append(f'| {r["id"]} | [{Path(r["source"]["path"]).name}](../{r["source"]["path"]}) | {label} | {fmt(r["max_reviewed_kernel_SPV"])} | {fmt(model["max_GS"])} | {note} |')
    output.with_suffix('.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps({'counts':counts,'run_counts':runs}))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',default='work/egunov-prospects-20261003.json');args=p.parse_args()
    audit(ROOT/args.output)
