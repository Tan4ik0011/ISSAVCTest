"""Report extracted-kernel gains separately from full-function release."""
import argparse
import json
from pathlib import Path
from statistics import median


def both_gain(stats):
    return set(stats)=={'GCC','Clang'} and all(stats[c]['status']=='confirmed_gain' for c in ('GCC','Clang'))


def summarize(directory,supplement=None):
    study=json.loads((directory/'summary.json').read_text(encoding='utf-8'))
    if supplement:
        extra=json.loads((supplement/'summary.json').read_text(encoding='utf-8'))
        replacement={r['key']:r for r in extra['records']}
        assert set(replacement)<={r['key'] for r in study['records']}
        study=copy_study={**study,'records':[{**replacement[r['key']],'report_directory':str(supplement),
                                          'alternative_stride_report_directory':str(directory)} if r['key'] in replacement else r for r in study['records']]}
        (directory/'summary-primary.json').write_text(json.dumps(copy_study,indent=2))
    records=study['records'];sources=[]
    for sid in sorted({r['id'] for r in records}):
        blocks=[r for r in records if r['id']==sid];total=[];core=[];primary=[]
        for r in blocks:
            if r['status']!='measured':continue
            for name,stats in r.get('independent_confirmation',{}).items():
                if both_gain(stats):
                    item={'block':r['key'],'variant':name.rsplit('_',1)[0],
                          'GCC':stats['GCC']['speedup'],'Clang':stats['Clang']['speedup']}
                    (core if name.endswith('_core') else total).append(item)
            for variant in r['variants']:
                for channel in ('total','core'):
                    stats={c:r['compilers'][c]['variants'][variant].get(channel,{}) for c in ('GCC','Clang')}
                    if all(s.get('status')=='confirmed_gain' for s in stats.values()):
                        primary.append({'block':r['key'],'variant':variant,'channel':channel,
                                        'GCC':stats['GCC']['speedup'],'Clang':stats['Clang']['speedup']})
        sources.append({'id':sid,'blocks':len(blocks),'measured':sum(r['status']=='measured' for r in blocks),
                        'confirmed_total':total,'confirmed_mvv_core':core,'primary_gains':primary})
    result={'source_count':len(sources),'block_count':len(records),
            'distinct_measured_harnesses':len({r['harness_sha256'] for r in records if r['status']=='measured'}),
            'measured_blocks':sum(r['status']=='measured' for r in records),
            'blocks_with_independent_total_gain':sum(any(name.endswith('_total') and both_gain(stats) for name,stats in r.get('independent_confirmation',{}).items()) for r in records),
            'blocks_with_independent_mvv_core_gain':sum(any(name.endswith('_core') and both_gain(stats) for name,stats in r.get('independent_confirmation',{}).items()) for r in records),
            'sources_with_independent_total_gain':sum(bool(s['confirmed_total']) for s in sources),
            'sources_with_independent_mvv_core_gain':sum(bool(s['confirmed_mvv_core']) for s in sources),
            'sources_with_primary_gain':sum(bool(s['primary_gains']) for s in sources),
            'whole_program_gain_count':None,'scope':study['scope'],'sources':sources}
    (directory/'analysis.json').write_text(json.dumps(result,indent=2))
    lines=['# Выделенные ядра: результаты','',study['scope'],'',
           '| Источник | Блоков | Подтверждённый вариант с подготовкой | GCC | Clang | МВВ без подготовки |',
           '|---|---:|---|---:|---:|---|']
    for s in sources:
        best=max(s['confirmed_total'],key=lambda x:min(x['GCC'],x['Clang']),default=None)
        core=max(s['confirmed_mvv_core'],key=lambda x:min(x['GCC'],x['Clang']),default=None)
        lines.append(f'| {s["id"]} | {s["measured"]}/{s["blocks"]} | '+
                     (f'{best["variant"]} ({best["block"]}) | {best["GCC"]:.3f}× | {best["Clang"]:.3f}×' if best else '— | — | —')+
                     ' | '+(f'{core["GCC"]:.3f}× / {core["Clang"]:.3f}×' if core else '—')+' |')
    lines += ['','## МВВ: прямое полное время и отдельные составляющие','',
              '| Блок | Компилятор | Ядро, мс | Подготовка и освобождение, мс | Их сумма, мс | Прямой полный замер, мс |',
              '|---|---|---:|---:|---:|---:|']
    seen=set()
    for r in records:
        if r['status']!='measured' or 'MVV' not in r['variants'] or r['harness_sha256'] in seen:continue
        seen.add(r['harness_sha256'])
        for compiler in ('GCC','Clang'):
            m=r['compilers'][compiler]['variants']['MVV'];core=median(m['core']['optimized_samples_us'])/1000
            prep=median(m['preparation_and_free_samples_us'])/1000;total=median(m['total']['optimized_samples_us'])/1000
            lines.append(f'| {r["key"]} | {compiler} | {core:.3f} | {prep:.3f} | {core+prep:.3f} | {total:.3f} |')
    lines += ['','Сумма отдельно измеренных составляющих — оценка. Полный замер измерен напрямую.',
              'В ядре МВВ буферы подготовлены для всей серии заранее; в полном замере они создаются и освобождаются при каждом вызове.',
              'Различие времени также отражает размещение буферов и состояние кеша.',
              'Здесь измерены параметризованные формулы блоков на новой геометрии. Это не ускорение всей исходной программы.']
    if supplement:lines += ['','В основной сводке столбцы LU измерены при шаге 4096. Исходная серия с шагом 17 сохранена отдельно в summary.json.']
    (directory/'results.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return result


def main():
    parser=argparse.ArgumentParser();parser.add_argument('directory');parser.add_argument('--supplement');args=parser.parse_args()
    result=summarize(Path(args.directory),Path(args.supplement) if args.supplement else None);print(json.dumps({k:v for k,v in result.items() if k not in {'sources','scope'}}))


if __name__=='__main__':main()
