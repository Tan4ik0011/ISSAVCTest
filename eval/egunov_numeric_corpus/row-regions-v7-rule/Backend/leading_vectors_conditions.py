"""Evidence by exact geometry; preparation is never subtracted from total time."""
from collections import Counter,defaultdict
import math
from statistics import median

from .benchmark_stats import summarize_paired_timings

GEOMETRY_FIELDS=('rows','n','lda','start','matrix_offset','vector_offset')


def comparison(reference,candidate):
    try:
        stats=summarize_paired_timings(reference,candidate)
        if len(reference)<9 or len(reference)%2==0: raise ValueError('insufficient samples')
    except (TypeError,ValueError):
        return {'status':'timer_resolution_or_invalid','speedup':None}
    if min(stats['original_median_us'],stats['optimized_median_us'])<1: status='clock_limited'
    elif stats['speedup_cv']>.1: status='unstable'
    elif stats['speedup_ci_low']>1: status='confirmed_gain'
    elif stats['speedup_ci_high']<1: status='confirmed_slowdown'
    else: status='no_confirmed_difference'
    return {'status':status,**stats}


def summarize_reuse_measurement(m):
    channels=m['samples_us']
    if set(channels)!={'N1','N4','M1_prepared','M4_prepared'}: raise ValueError('missing reuse channels')
    comparisons={f'{n}/{prepared}':comparison(channels[n],channels[prepared])
                 for n in ('N1','N4') for prepared in ('M1_prepared','M4_prepared')}
    return {**m,'comparisons':comparisons,'preparation_in_batch':True}


def _geometry(m):
    return tuple(m[field] for field in GEOMETRY_FIELDS)


def summarize_conditions(report,reuse_report=None):
    if report.get('success') is not True or report.get('validation_passed') is not True:
        raise ValueError('verified factorial report required')
    rows=[]
    counts=Counter()
    groups=defaultdict(Counter)
    joint=defaultdict(dict)
    for m in report['measurements']:
        channels=m['samples_us']
        pairs={f'{n}/{v}':comparison(channels[n],channels[v]) for n in ('N1','N4') for v in ('M1','M4','production','M1_reused','M4_reused')}
        estimates={}
        for v in ('M1','M4'):
            estimates[v]={}
            for n in ('N1','N4'):
                p=median(channels['prepare']); reused=median(channels[v+'_reused']); natural=median(channels[n])
                estimates[v][n]={'estimated_calls':math.floor(p/(natural-reused))+1 if p>0 and natural>reused else None,
                    'status':'estimate_only','preparation_clock_limited':p<1,
                    'model':'P + K*R < K*N; separate-channel medians, not a measured batch'}
        row={**{f:m[f] for f in ('compiler',*GEOMETRY_FIELDS)},'comparisons':pairs,'break_even_estimates':estimates}
        rows.append(row)
        for key,pair in pairs.items():
            counts[(m['compiler'],key,pair['status'])]+=1
        category=(m['rows'],m['n'],(m['lda']-m['n']),m['start'],m['matrix_offset'],m['vector_offset'])
        for v in ('M1','M4','production','M1_reused','M4_reused'):
            status='confirmed_gain' if all(pairs[n+'/'+v]['status']=='confirmed_gain' for n in ('N1','N4')) else 'not_confirmed_against_both_native'
            groups[(m['compiler'],m['rows'],m['n'],m['lda']%4,m['start'],v)][status]+=1
            joint[(category,v)][m['compiler']]=status
    joint_wins=[{'geometry':list(key[0]),'variant':key[1]} for key,value in joint.items()
                if value=={'GCC':'confirmed_gain','Clang':'confirmed_gain'}]
    batches=[]; thresholds=[]
    if reuse_report:
        if (reuse_report.get('success') is not True or reuse_report.get('validation_passed') is not True
            or reuse_report.get('experiment_kind')!='reuse_batches'
            or reuse_report.get('source_sha256')!=report['source_sha256']):
            raise ValueError('reuse source/verification identity mismatch')
        verified={(r['compiler']) for r in reuse_report.get('verification',[]) if all(r[k].get('verified') is True for k in ('optimized','asan_ubsan'))}
        if verified!={'GCC','Clang'}: raise ValueError('reuse report lacks both compiler proofs')
        batches=reuse_report['measurements']
        table=defaultdict(dict)
        for m in batches:
            if type(m.get('repeats')) is not int or m['repeats'] not in {1,2,4,8,16,32}: raise ValueError('unexpected repeat count')
            for v in ('M1_prepared','M4_prepared'):
                checks=[comparison(m['samples_us'][n],m['samples_us'][v]) for n in ('N1','N4')]
                key=(_geometry(m),v,m['repeats'])
                if m['compiler'] in table[key]: raise ValueError('duplicate batch geometry')
                table[key][m['compiler']]=all(p['status']=='confirmed_gain' for p in checks)
        by_geometry=defaultdict(list)
        for (geometry,v,k),passes in table.items():
            if passes=={'GCC':True,'Clang':True}: by_geometry[(geometry,v)].append(k)
        for (geometry,v),ks in by_geometry.items():
            # Minimum observed passing batch; no monotonicity assumption.
            thresholds.append({'geometry':list(geometry),'variant':v,'minimum_measured_calls':min(ks),'confirmed_call_counts':sorted(ks)})
    return {'source_sha256':report['source_sha256'],'environment':report.get('environment'),
        'comparison_counts':[{'compiler':k[0],'comparison':k[1],'status':k[2],'count':v} for k,v in sorted(counts.items())],
        'groups':[{'compiler':k[0],'rows':k[1],'n':k[2],'lda_mod4':k[3],'start':k[4],'variant':k[5],'counts':dict(v)} for k,v in sorted(groups.items())],
        'joint_wins_against_both_native':joint_wins,'break_even_confirmed':thresholds,
        'reuse_production_justified':bool(thresholds),'measurements':rows,
        'scope':'measured double/AVX2 geometries only; grouped counts do not prove unmeasured alignments',
        'batch_measurement_count':len(batches)}


def conditions_markdown(summary):
    lines=['# Условия выгоды МВВ и окупаемость подготовки','',
        f"Геометрий, где МВВ обгоняет оба N1/N4 на GCC и Clang: {len(summary['joint_wins_against_both_native'])}.",
        f"Прямых измерений серий вызовов: {summary['batch_measurement_count']}.",
        f"Геометрий с подтверждённой окупаемостью серии на обоих компиляторах: {len(summary['break_even_confirmed'])}.",
        '','Отдельные P, N и R дают лишь оценку P + K*R < K*N. Подготовка не вычитается из полного времени.',
        'Подтверждённая окупаемость определяется прямыми замерами подготовки и всей серии; проверяются K=1,2,4,8,16,32.',
        'Если при K=32 выигрыш не подтверждён, это не доказывает невозможность выигрыша при любых K.',
        '', '| Компилятор | Сравнение | Статус | Геометрий |','|---|---|---|---:|']
    for row in summary['comparison_counts']:
        lines.append(f"| {row['compiler']} | {row['comparison']} | {row['status']} | {row['count']} |")
    lines+=['','## Подтверждённые серии','','| rows / n / lda / start / offset A/u | Вариант | Минимальное измеренное K | Все подтверждённые K |','|---|---|---:|---|']
    for row in summary['break_even_confirmed']:
        lines.append(f"| {' / '.join(map(str,row['geometry']))} | {row['variant']} | {row['minimum_measured_calls']} | {row['confirmed_call_counts']} |")
    lines+=['','## Группы геометрии','',
        'Положительное решение в группе — выигрыш над обоими N1/N4 для конкретного компилятора и измеренного размещения. Оно не переносится на все выравнивания группы. Полные статусы отдельных сравнений и точные смещения A/u сохранены в JSON.',
        '', '| Компилятор | rows | n | lda%4 | start | Вариант | Размещений с выигрышем над обоими N | Остальные размещения |','|---|---:|---:|---:|---:|---|---:|---:|']
    for row in summary['groups']:
        count=row['counts']
        lines.append(f"| {row['compiler']} | {row['rows']} | {row['n']} | {row['lda_mod4']} | {row['start']} | {row['variant']} | {count.get('confirmed_gain',0)} | {count.get('not_confirmed_against_both_native',0)} |")
    lines+=['','Группировка по rows/n/lda%4/start и точные смещения сохранены в JSON. Невыгодные, короткие и шумные конфигурации сохранены.']
    return '\n'.join(lines)+'\n'
