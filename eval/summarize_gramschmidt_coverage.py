"""Produce coverage/evidence tables without mixing source and execution counts."""
from collections import Counter
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'eval/gramschmidt_coverage'
OUT=ROOT/'work/gramschmidt-semantic-20261002'

def main():
    manifest=json.loads((DATA/'manifest.json').read_text());freeze=json.loads((DATA/'rule-freeze.json').read_text())
    from hashlib import sha256
    def sha(path):return sha256(path.read_bytes()).hexdigest()
    for path,value in freeze['files'].items():
        if sha(ROOT/path)!=value:raise ValueError('frozen rule/harness changed: '+path)
    if sha(DATA/'rule-freeze.json')!=manifest['rule_freeze_sha256'] or sha(DATA/'protocol.json')!=manifest['protocol_sha256']:raise ValueError('freeze/protocol mismatch')
    records=[]
    for source in manifest['records']:
        if sha(ROOT/source['path'])!=source['sha256']:raise ValueError('source mismatch')
        r=json.loads((OUT/(source['id']+'.json')).read_text())
        if r['source_sha256']!=source['sha256'] or r['manifest_sha256']!=sha(DATA/'manifest.json'):raise ValueError('checkpoint mismatch')
        records.append(r)
    labels={'real_original':'Реальный оригинал','syntactic_variation':'Вариация PolyBench','manual_adaptation':'Ручная адаптация','independent_synthetic':'Самостоятельная синтетическая','negative_mutation':'Отрицательная мутация'}
    counts={k:sum(r[k] for r in records) for k in ['numeric_cases','verification_builds','timing_configurations','timing_processes','timing_sample_series','selected_contexts']}
    before=sum(r['before_v1']['legal'] for r in records);after=sum(r['after_v2']['legal'] for r in records)
    correct=sum(r['correctly_replaced'] for r in records);gain=sum(r['confirmed_acceleration'] for r in records)
    lines=['# Семантическое покрытие Gram-Schmidt — 02.10.2026','',
        f'Допустимые автоматические замены на зафиксированном наборе: **{before}/12 → {after}/12**. Корректная полная замена подтверждена для **{correct}** источников. Хотя бы один строго принятый измеренный контекст есть у **{gain}** источников. Эти числа относятся к файлам набора, а не к независимым реальным реализациям.','',
        'Изменения кода: `Backend/gramschmidt_ast.py` проверяет роли и зависимости через AST; `Backend/checked_gramschmidt.py` строит план без сравнения с известным релизом; прежний генератор SIMD обобщён на роли и два хранения; `Backend/gramschmidt_runner.py` переиспользует прежние проверки, статистику и изолированный запуск целых C-функций. Имя и порядок параметров связываются по вычисленным ролям. Исходные объявления, внешний цикл, норма и нормализация сохраняются.','',
        '## До/после и цепочка каждого источника','',
        '«Найдено» — грубый AST-кандидат (шесть циклов и массивы); «допустимо» — доказаны все вычисления/зависимости поддерживаемого класса. «Ускорение» — существует хотя бы один контекст со всеми 24 положительными сериями, а не одна удачная серия. Прочерк означает, что замена не выполнялась после отказа.','',
        '| Источник | Категория | v1 допустимо | v2 найдено | v2 допустимо | Вся функция корректна | Принято контекстов из 4 |',
        '|---|---|---:|---:|---:|---:|---:|']
    def yes(x):return 'да' if x else 'нет'
    for r in records:
        a=r['after_v2'];lines.append(f"| {r['id']} | {labels[r['category']]} | {yes(r['before_v1']['legal'])} | {yes(a['found'])} | {yes(a['legal'])} | {yes(r['correctly_replaced']) if a['legal'] else '—'} | {r['selected_contexts'] if a['legal'] else '—'} |")
    lines+=['','Отдельные группы, без объединения независимых реализаций и вариантов:','',
        '| Группа | Источников | Допустимо v1 → v2 | Корректно | Источников с принятым контекстом |','|---|---:|---:|---:|---:|']
    for category,label in labels.items():
        rs=[r for r in records if r['category']==category]
        lines.append(f"| {label} | {len(rs)} | {sum(r['before_v1']['legal'] for r in rs)} → {sum(r['after_v2']['legal'] for r in rs)} | {sum(r['correctly_replaced'] for r in rs)} | {sum(r['confirmed_acceleration'] for r in rs)} |")
    lines+=['','## Независимость и заморозка','',
        f"Правило и драйвер закреплены **{freeze['frozen_at']}**; корпус/протокол — **{manifest['frozen_at']}**, до итоговой оценки. Правило после оценки не менялось; хеши сверены при запуске и построении этого отчёта. Историческая v1 измеряется её условием совпадения полных токенов релиза, включая контекст; прежние численные/временные результаты здесь повторно не засчитываются.",
        'Разработка использовала PolyBench, отдельные unit-вариации и собственный плоский development fixture. `independent_2d.c` и `independent_flat.c` написаны после фиксации правила, как отдельные полные реализации фаз MGS; они не редактировались по результатам оценки. Это два контрольных источника вне набора разработки, написанные тем же автором, а не независимыми внешними авторами. Они явно отмечены как синтетические.',
        'Реальных исходных реализаций **2**: PolyBench и [Trilinos 17.0.0](https://github.com/trilinos/Trilinos/blob/trilinos-release-17-0-0/packages/thyra/core/example/operator_vector/sillyModifiedGramSchmidt.hpp). Только PolyBench принят. Оригинал Trilinos сохранён неизменённым вместе с лицензией и отклонён: шаблоны C++, multivector-вызовы, Q поверх входной матрицы, другой контракт памяти. Получено положительное подтверждение на двух контрольных реализациях поддерживаемого класса; положительной проверки на новом стороннем реальном оригинале пока нет.',
        'Три синтаксические вариации и один плоский адаптер происходят от одной исходной реализации PolyBench. Четыре отрицательные мутации не увеличивают число реализаций. Таблица 7 допустимых источников не означает семь независимых реальных алгоритмов.','',
        '## Численные проверки отдельно от покрытия','',
        f"Проверочных сборок/запусков: **{counts['verification_builds']}**. Основных численных случаев: **{counts['numeric_cases']}**. На один допустимый источник — 36 сборок × 4704 случая = 169344. Геометрических/численных сценариев на тип/сборку 4704; повторение этих сценариев компиляторами и режимами входит в число исполнений, а не новых исходных реализаций. Дополнительно перед временными сериями выполнено {counts['timing_sample_series']} проверок всей функции на измеряемой геометрии (одна на канал процесса); они учитываются отдельно.",
        'Для каждого допустимого файла проверялась вся исходная функция против автоматически сгенерированной функции, со всеми A/R/Q, GCC 12.2 и Clang 14: double/float, шаги строки N+0/N+1/N+3, optimized, ASan/UBSan, принудительный fallback с санитайзерами. Принудительный путь имеет нулевое число быстрых вызовов; обычные сборки достигают обоих путей. Все пары aliasing проверены в точном пересечении и со смещением на элемент. Смещения указателей, хвосты SIMD, m/n=0/1, разный ранг и нулевые нормы присутствуют.',
        'Допуски сохранены: double atol=1e-12, rtol=1e-10; float atol=1e-6, rtol=1e-5. NaN/Inf проверяются по классам/знаку, неактивная память побитово. Отдельная порча A, R, Q должна обнаруживаться; 12 запусков таких мутаций на источник — положительный контроль самого проверяющего драйвера, отдельно от основного численного счётчика.',
        'Невязка и ортогональность проверяются для известного хорошо обусловленного полнорангового семейства [I;0]+E при m≥n. Для широких и вырожденных матриц требуется численная эквивалентность исходнику; безусловная идеальная ортогональность не предполагается.','',
        '## Измерения и выбор','',
        f"Конфигураций измерения: **{counts['timing_configurations']}** = {after} источников × 2 типа × 2 геометрии × 2 компилятора × 2 семейства × 2 объёма работы. Новых процессов: **{counts['timing_processes']}**; отдельных серий из 31 парного образца: **{counts['timing_sample_series']}**. Один процесс измеряет четыре канала (2 семейства × 2 объёма). Две геометрии до запуска: 200×240/pad0 и 128×96/pad1. Данные не объединяются между процессами.",
        'Прежний критерий comparison() сохранён: обе медианы ≥1 мкс, ≥9 нечётных парных образцов, robust CV≤0.10, нижняя граница 95% CI>1. Контекст требует полного численного допуска и всех 24 положительных серий: GCC/Clang × 3 процесса × 2 семейства × 2 объёма. Избирательное повторение неудачных серий не выполнялось.',
        'Флаги одинаковы: -O3 -mavx2 -ffp-contract=off, без fast-math/FMA и LTO. Исходные функции сохраняют автовекторизацию компилятора. Целые C-функции находятся в раздельных единицах, вызываются одинаковыми noinline-мостами. Базовый init_array вызывается у неизменённых PolyBench-единиц; самостоятельные функции/адаптер получают принадлежащую драйверу эквивалентную входную семью. Второй профиль — [I;0]+E.',
        'whole_function включает норму, нормализацию, guard, проекции, обновления и хвост. allocation_init_function_free также включает malloc/init/free всех трёх массивов. Это объём драйвера, а не исходный main с polybench_alloc_data и инструментированием. Упаковка и workspace отсутствуют. Перед каждым процессом проверяется тихое окно, affinity CPU2; тишина перед запуском не гарантирует отсутствие последующего шума.','',
        '| Источник | Тип / M×N / pad | Выбор | Статусы 24 серий | Диапазон медианных × (все каналы, отдельно по сериям) |','|---|---|---|---|---|']
    statuses=Counter()
    for r in records:
        if 'report' not in r:continue
        report=r['report'];statuses.update(m['comparison']['status'] for m in report['measurements'])
        for selection in report['selection']:
            c=selection['context'];rs=[m for m in report['measurements'] if all(m[k]==v for k,v in c.items())]
            speeds=[m['comparison']['speedup'] for m in rs]
            lines.append(f"| {r['id']} | {c['scalar_type']} / {c['m_capacity']}×{c['n_capacity']} / {c['padding']} | {selection['selected_variant']} | {selection['statuses']} | {min(speeds):.3f}–{max(speeds):.3f} |")
    lines+=['',f'Итоговые статусы отдельных серий: `{dict(statuses)}`. Диапазоны медиан выше — описательные, не единый доверительный интервал и не основание принятия. Неподтверждённый контекст экспортирует точный исходник в `selected.c`.',
        '', '## Отказы и ограничения','']
    for r in records:
        if not r['after_v2']['legal']:lines.append(f"- `{r['id']}`: `{r['after_v2'].get('reason_code')}` — {r['after_v2'].get('reason')}")
    lines+=['','Полный контракт и границы поддерживаемого класса: [GRAMSCHMIDT_SUPPORTED_CLASS.md](GRAMSCHMIDT_SUPPORTED_CLASS.md). Основные ограничения: прямые C99-циклы и три матрицы, общий явный stride для плоской формы или фиксированные 2D-строки; локальные границы разрешаются в m/n; без VLA, T**, локальных row-pointer, BLAS, C++-объектов, pivoting и дополнительных ветвей. Неизвестные эффекты/зависимости отклоняются; память должна быть корректно выделена вызывающим кодом. Новый маршрут остаётся CLI, в веб-кнопку Gram-Schmidt пока не добавлен.',
        '', '## Артефакты и воспроизведение','',
        'Набор и хеши: `eval/gramschmidt_coverage/manifest.json`, `rule-freeze.json`, `protocol.json`. Исходники и категории сохранены в корпусе. Проверка: `python -m eval.evaluate_gramschmidt_coverage --output /results` внутри benchmark-runner с read-only Backend/eval/examples и отдельным каталогом результатов. `--resume` принимает только checkpoints того же manifest; `--only` позволяет отдельно проверить источник, не меняя протокол.',
        'Все 12 JSON-результатов, summary, candidate.c, selected.c, контексты и diff находятся в `work/gramschmidt-semantic-20261002/`. Каждый принято допустимый источник экспортирует четыре измеренных контекста; проверочные конфигурации не выдаются за измеренные. Построить этот отчёт: `py -3 -m eval.summarize_gramschmidt_coverage`.']
    test=ROOT/'work/gramschmidt-semantic-tests-20261002.txt'
    if test.exists():lines+=['',f"Регрессионные тесты: `{test.read_text(encoding='utf-8-sig').strip().splitlines()[-1]}`."]
    strides=ROOT/'work/gramschmidt-strides-20261002.json'
    if strides.exists() and strides.stat().st_size:
        extra=json.loads(strides.read_text(encoding='utf-8-sig'))
        if len(extra['verification'])!=24 or not all(r['verified'] and r['cases']==1134 and r['fallback_cases']>0 and (r['fast_cases']==0 if r['mode']=='forced_fallback' else r['fast_cases']>0) for r in extra['verification']):raise ValueError('incomplete supplemental stride evidence')
        lines+=['','Дополнительная проверка runtime-шага после основной оценки: 2 плоских источника × 2 типа × GCC/Clang × 3 режима = **24 сборки**, **27216 численных исполнений** (1134 на сборку). Проверены отрицательные, нулевой, короткие, обычные шаги и граница 8192/8193; пересечения и смещения всех пар, m/n=0/1, ASan/UBSan и принудительный fallback. Правило, основной корпус и критерий выбора не менялись. Эти дополнительные исполнения не прибавляют исходных реализаций. Драйвер уточнён, чтобы различать одинаковый владеющий буфер и реальное пересечение активных диапазонов: сдвиг на один элемент при длине одного элемента может давать непересекающиеся диапазоны.']
    (ROOT/'docs/GRAMSCHMIDT_SEMANTIC_COVERAGE_2026-10-02.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    (OUT/'POLYBENCH_LICENSE.txt').write_bytes((ROOT/'examples/polybench/LICENSE.txt').read_bytes())
    (OUT/'TRILINOS_LICENSE.txt').write_bytes((DATA/'TRILINOS_LICENSE.txt').read_bytes())
    print(json.dumps({'before_legal':before,'after_legal':after,'correct_sources':correct,'sources_with_selected_context':gain,**counts,'series_statuses':dict(statuses)}))
if __name__=='__main__':main()
