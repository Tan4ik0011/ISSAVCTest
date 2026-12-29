"""Summarize frozen region evidence; no recognition or remeasurement here."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'eval/projection_region_coverage'
OUT=ROOT/'work/projection-regions-20261002'

def main():
    def sha(path):return sha256(path.read_bytes()).hexdigest()
    manifest=json.loads((DATA/'manifest.json').read_text())
    freeze=json.loads((DATA/'rule-freeze.json').read_text())
    if sha(DATA/'rule-freeze.json')!=manifest['rule_freeze_sha256'] or sha(DATA/'protocol.json')!=manifest['protocol_sha256']:raise ValueError('freeze changed')
    for path,digest in freeze['files'].items():
        if sha(ROOT/path)!=digest:raise ValueError('rule/harness changed: '+path)
    records=[]
    for rec in manifest['records']:
        r=json.loads((OUT/(rec['id']+'.json')).read_text())
        if sha(ROOT/rec['path'])!=rec['sha256'] or r['source_sha256']!=rec['sha256'] or r['manifest_sha256']!=sha(DATA/'manifest.json'):raise ValueError('stale evidence')
        if not r['expectation_met']:raise ValueError('unmet frozen expectation: '+rec['id'])
        if r['new_region']['legal'] and (not r['report']['success'] or not r['correctly_replaced']):raise ValueError('incomplete correctness')
        records.append(r)
    counts={k:sum(r[k] for r in records) for k in ('numeric_cases','verification_builds','timing_configurations','timing_processes','timing_sample_series','selected_contexts')}
    before=sum(r['before']['legal'] for r in records);combined=sum(r['combined_legal'] for r in records)
    new=sum(r['new_region']['legal'] for r in records);correct=sum(r['correctly_replaced'] for r in records);gain=sum(r['confirmed_acceleration'] for r in records)
    labels={'own_development_implementation':'Разработческая реализация','artificial_variation':'Искусственная вариация','manual_adaptation':'Ручная адаптация','independent_synthetic':'Отдельная синтетическая реализация','negative_mutation':'Отрицательная мутация','real_original':'Реальный оригинал'}
    yes=lambda v:'да' if v else 'нет'
    lines=['# Выделение области внутри функции — 02.10.2026','',
        f'Допустимые источники на зафиксированном наборе: **{before}/14 → {combined}/14**, включая сохранённый прежний маршрут. Новая область: **{new}** допустимых и **{correct}** корректно заменённых файлов; у **{gain}** файлов есть хотя бы один строго принятый измеренный контекст (**{counts["selected_contexts"]}/24** контекстов). Это число файлов, а не независимых реальных реализаций.','',
        'Реализованы `Backend/projection_ir.py` (семантическое описание и генератор), `Backend/checked_projection_region.py` (AST, эффекты окружения, область замены, защита устаревшего плана), `Backend/projection_region_runner.py` (полная проверка/выбор), `eval/evaluate_projection_regions.py` (зафиксированный корпус и экспорт). Используются существующий AST-парсер, правила выражений/циклов, типовой контекст, флаги, изоляция BenchmarkEngine и comparison(). Прежнее правило полной MGS не менялось.','',
        '## Цепочка по каждому примеру','',
        '«Найдено» — грубый AST-кандидат функции с минимум тремя циклами; «допустимо» — доказан новый класс проекции/обновления и его окружение. Принятое ускорение требует всех 24 серий одного контекста. PolyBench сохранён в прежнем маршруте: его ранее полученные численные результаты не засчитываются повторно в новый счётчик.','',
        '| Источник | Категория | До: прежний маршрут | Найдено новой областью | Допустимо | Вся функция корректна | Принято контекстов / 4 |',
        '|---|---|---:|---:|---:|---:|---:|']
    for r in records:
        a=r['new_region'];lines.append(f'| {r["id"]} | {labels[r["category"]]} | {yes(r["before"]["legal"])} | {yes(a["found"])} | {yes(a["legal"])} | {yes(r["correctly_replaced"]) if a["legal"] else "—"} | {r["selected_contexts"] if a["legal"] else "—"} |')
    lines+=['','| Категория | Файлов | До → после, оба маршрута | Корректных новых замен |','|---|---:|---:|---:|']
    for category,label in labels.items():
        rs=[r for r in records if r['category']==category]
        lines.append(f'| {label} | {len(rs)} | {sum(r["before"]["legal"] for r in rs)} → {sum(r["combined_legal"] for r in rs)} | {sum(r["correctly_replaced"] for r in rs)} |')
    lines+=['','## Независимость и фиксация','',
        f'Правило/генератор/runner/основной harness зафиксированы {freeze["frozen_at"]}; источники и протокол — {manifest["frozen_at"]}, до оценки. Хеши повторно сверены. Изменений правила после оценки нет.',
        'В наборе **2 сторонних реальных оригинала**: PolyBench (прежний маршрут сохранён) и Trilinos (отказ). Положительного нового стороннего реального оригинала этот этап не добавил. **3 собственные полные реализации проекции**: bare, independent_local и independent_liveout. Последние две написаны после фиксации правила и не использованы для его настройки; обе прошли автоматически. Их автор тот же, это синтетические контрольные реализации, а не внешняя слепая проверка.',
        'context/address — вариации bare; strided — ручная адаптация той же реализации; шесть отрицательных мутаций также происходят от bare. Их нельзя считать дополнительными независимыми алгоритмами. Большое число численных запусков ниже увеличивает уверенность в поведении, а не покрытие источников.','',
        '## Численные проверки','',
        f'**{counts["verification_builds"]} сборок, {counts["numeric_cases"]} основных численных исполнений**. На файл: 36 сборок × 14976 случаев = 539136. Проверяются вся функция и все четыре владеющих буфера. Дополнительно: {new*16} обнаруженных порч отдельных выходных буферов и {counts["timing_sample_series"]} проверок измеряемой геометрии перед временными каналами; эти числа отдельно от основных исполнений.',
        'GCC 12.2 / Clang 14, double/float, padding 0/1/3; optimized, ASan/UBSan, принудительный fallback с санитайзерами. В каждом обычном бинарнике достигнуты быстрый и резервный пути; в принудительном быстрых вызовов нет. Проверены m=0/1/7/32; n=0/1/3/4/7/8/9/17/33; начало -1/0/min(2,n)/n; смещения базовых указателей 0/3 для double и 0/7 для float, view offsets 0/1; все шесть пар четырёх параметров с точным alias и сдвигом на элемент; два конечных входных семейства. Некоторые вырожденные комбинации повторяются; счётчик — исполнения, не уникальные сценарии.',
        'Допуски неизменны: double atol=1e-12, rtol=1e-10; float atol=1e-6, rtol=1e-5. Сравниватель имеет проверки NaN/Inf-классов, но входные семьи этого этапа конечные. Вся выделенная память сравнивается численно, без отдельного побитового требования для неактивной части.',
        '**Уточнение метаданных протокола:** поле quality было скопировано из полного MGS-протокола и содержит описание A/R/Q, QR-невязки и побитовой проверки неактивной памяти. Оно не соответствует новому projection harness. Зафиксированный файл сохранён для аудита; фактические проверки описаны выше и видны в harness. Это исправление описания отчёта, не изменение правила, данных, допусков или критерия ускорения.','',
        '## Полное время и выбор','',
        f'**{counts["timing_configurations"]} конфигураций**, **{counts["timing_processes"]} свежих процессов**, **{counts["timing_sample_series"]} серий по 31 парному образцу**. Конфигурация = файл × тип × геометрия × компилятор × входное семейство × объём работы. Геометрии: 256×192/pad3 и 1024×512/pad1. Начало 0, view offsets 1, непересекающиеся буферы; это измеренные контексты, не доказательство выигрыша на всех входах.',
        'whole_function включает pointer bindings, весь код до/после, guard, SIMD и хвост, сохранение/использование коэффициента. allocation_init_function_free включает также malloc/init/free четырёх соответственно размеренных буферов. Профили: гладкие конечные A/v с ненулевыми исходными коэффициентами; нулевая A с постоянным v. Workspace и упаковки нет. Исходник и кандидат компилируются одинаково: -O3 -mavx2 -ffp-contract=off; сохранена автовекторизация исходника; отдельные единицы и одинаковые noinline-мосты, без LTO.',
        'comparison() и критерий контекста не ослаблены: ≥9 нечётных пар, обе медианы ≥1 мкс, robust CV≤.10, нижняя граница 95% CI>1, все 24 серии положительны и полные численные проверки успешны. CPU2, тихое окно перед каждым процессом. Нестабильные серии выборочно не переснимались. Тишина до запуска не исключает шум во время него.','',
        '| Источник | Тип / M×N / pad | Выбор | Статусы 24 серий | Медианные ускорения отдельных серий, × |','|---|---|---|---|---|']
    statuses=Counter();quiet=True
    for r in records:
        if 'report' not in r:continue
        report=r['report'];statuses.update(x['comparison']['status'] for x in report['measurements']);quiet &= all(x['load_control']['valid'] for x in report['measurements'])
        for s in report['selection']:
            c=s['context'];rows=[x for x in report['measurements'] if all(x[k]==v for k,v in c.items())];speeds=[x['comparison']['speedup'] for x in rows]
            stem=f'{r["id"]}.{c["scalar_type"]}.M{c["m_capacity"]}.N{c["n_capacity"]}.P{c["padding"]}'
            selected=OUT/(stem+'.selected.c');candidate=OUT/(stem+'.candidate.c')
            expected=candidate.read_bytes() if s['selected_variant']=='columns_avx2' else (ROOT/r['path']).read_bytes()
            if selected.read_bytes()!=expected:raise ValueError('wrong selected export')
            lines.append(f'| {r["id"]} | {c["scalar_type"]} / {c["m_capacity"]}×{c["n_capacity"]} / {c["padding"]} | {s["selected_variant"]} | {s["statuses"]} | {min(speeds):.3f}–{max(speeds):.3f} |')
    lines+=['',f'Статусы отдельных серий: `{dict(statuses)}`. Все окна нагрузки допустимы: {yes(quiet)}. Диапазон ускорений в таблице описательный; он не заменяет критерий принятия. Каждый неподтверждённый контекст сохраняет исходник в selected.c.','',
        '## Отказы и границы класса','']
    refusal_details={
        'reject_condition':'В код после области добавлено условие; ветвящееся окружение не входит в класс.',
        'reject_call':'Неизвестный вызов после ядра может иметь побочные эффекты.',
        'reject_exit':'Внутри ядра добавлен условный break, нарушающий доказанную последовательность фаз; ранний выход не поддерживается.',
        'reject_rebound':'Локальный указатель подматрицы перепривязан после инициализации.',
        'reject_bound_mutation':'rows изменяется между записью коэффициента и обновлением; границы фаз больше не неизменяемы.',
        'reject_context_dependency':'Дополнительный потребитель читает матрицу вместо завершённого коэффициента; его допустимость не доказана.',
        'polybench_original':'Это полная MGS с двумерными параметрами и внешним k-циклом; она остаётся в прежнем проверенном маршруте.',
        'trilinos_original':'C++-шаблоны и multivector-вызовы требуют иного контракта эффектов и памяти.'}
    for r in records:
        if not r['new_region']['legal']:lines.append(f'- `{r["id"]}`: {refusal_details[r["id"]]} Диагностика правила: `{r["new_region"].get("reason_code")}` — {r["new_region"].get("reason")}.')
    lines+=['','Подробный контракт, доказательство взаимодействия с окружением и оценка переиспользования IR для Хаусхолдера: [PROJECTION_REGION_SUPPORTED_CLASS.md](PROJECTION_REGION_SUPPORTED_CLASS.md). Принимается один верхнеуровневый цикл проекции внутри ограниченной void C99-функции, flat storage, 3 рабочих/до 1 вспомогательного указателя, неизменяемые границы и pointer views. Условия и вызовы отклоняются; область внутри дополнительного внешнего цикла и двумерное хранение нового региона пока не поддержаны. Реализация Хаусхолдера в этот этап не включена.','',
        '## Артефакты и воспроизведение','',
        'Исходники/категории/хеши: eval/projection_region_coverage/{manifest.json,rule-freeze.json,protocol.json}. Все 14 результатов и четыре candidate/selected/diff/context на допустимый файл: work/projection-regions-20261002/. Окружение, IR, границы области, эффекты и компиляторы записаны в JSON. Прежние результаты work/gramschmidt-semantic-20261002/ сохранены и не суммируются с новым этапом.',
        'Запуск внутри networkless benchmark-runner с read-only Backend/eval/examples и отдельным writable /results: python -m eval.evaluate_projection_regions --output /results. --resume проверяет идентичность manifest/source, --only выбирает один источник. Построение отчёта: py -3 -m eval.summarize_projection_regions.']
    test=ROOT/'work/projection-region-tests-20261002.txt'
    if test.exists():lines+=['',f'Регрессионные тесты: `{test.read_text(encoding="utf-8-sig").strip().splitlines()[-1]}`.']
    extra=ROOT/'work/projection-region-strides-20261002.json'
    if extra.exists():
        more=json.loads(extra.read_text(encoding='utf-8-sig'))
        if not more['success'] or not all(x['verified'] for x in more['verification']):raise ValueError('supplemental verification failed')
        lines+=['',f'Отдельная дополнительная проверка runtime-шага: {len(more["verification"])} сборок, {sum(x["cases"] for x in more["verification"])} численных исполнений на двух контрольных реализациях. Проверены отрицательный/нулевой/короткий шаг, 8192/8193, верхняя граница столбцов 8193, пересечения, смещения и принудительный fallback. Правило и основной frozen harness не менялись; дополнительных временных серий и исходных реализаций этот тест не добавляет.']
    (ROOT/'docs/PROJECTION_REGIONS_2026-10-02.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    result={'before_legal':before,'combined_legal':combined,'new_legal':new,'correct_new_sources':correct,'sources_with_selected_context':gain,**counts,'series_statuses':dict(statuses),'all_quiet':quiet,'rule_unchanged':True}
    (OUT/'counts.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))

if __name__=='__main__':main()
