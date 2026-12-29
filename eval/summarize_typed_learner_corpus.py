"""Publish coverage/evidence counts without treating runs as new sources."""
from collections import Counter
import hashlib,json,re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];DATA=ROOT/'eval/learner_numeric_corpus';OUT=ROOT/'work/learner-corpus-20261002'
def load(path):return json.loads(path.read_text())
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
FAMILIES={}
for label,numbers in [
 ('регрессия',[1,2,3,21]),('интерполяция',[5,6,7,25]),('дифференцирование',[18,19]),
 ('линейные системы',[8,9,10,11,35,36,37,38]),('ОДУ',[4,22,23,24,28,29,39]),
 ('поиск корней',[12,13,14,15,20,26,27,30,32,43,44,45,46,47,49]),
 ('квадратура',[16,17,31,33]),('Gram–Schmidt/QR',[34,41,50]),('степенной метод',[40]),
 ('полиномиальная рекуррентность',[42,48])]:
    for number in numbers:FAMILIES[f'learner_{number:02d}']=label
def main():
    external=load(OUT/'summary.json');records=external['records'];manifest=load(DATA/'manifest.json')
    if len(records)!=50 or set(FAMILIES)!={r['id'] for r in records}:raise ValueError('complete fixed corpus required')
    for rec in records:
        path=DATA/rec['path'];suffix='.c' if rec['language']=='C' else '.cpp'
        if sha(path)!=rec['sha256'] or sha(OUT/(rec['id']+'.selected'+suffix))!=rec['sha256']:raise ValueError('original was changed')
    proof=load(ROOT/'work/typed-projection-final-20261002.json');controls=load(ROOT/'eval/typed_projection_coverage/manifest.json')
    measured=load(ROOT/'work/typed-measurements-20261002/typed-measurement-summary.json');reports=measured['reports'];series=[x for r in reports for x in r['measurements']]
    revalidation=load(ROOT/'work/typed-hardening-revalidation-20261002.json');diagnostic=load(OUT/'structural-diagnostics.json');probes=load(ROOT/'work/learner-observable-probes-20261002.json')
    build_rows=[b for r in records for b in r['original_builds']]
    loop_kinds=('FOR_STMT','WHILE_STMT','DO_STMT','CXX_FOR_RANGE_STMT')
    loops=sum(sum(r['native_inventory']['counts'].get(k,0) for k in loop_kinds) for r in records)
    functions=[f for r in diagnostic['records'] for f in r.get('functions',[])]
    reasons=Counter(d['code'] for f in functions for d in f['rule_diagnostics'])
    configurations={(r['id'],x['compiler'],x['scalar_type'],x['m_capacity'],x['n_capacity'],x['padding'],x['profile'],x['scope']) for r in reports for x in r['measurements']}
    processes={(r['id'],x['compiler'],x['scalar_type'],x['m_capacity'],x['n_capacity'],x['padding'],x['run_index']) for r in reports for x in r['measurements']}
    result={'external_sources':50,'repository_gist_groups':len({r['repo'] for r in records}),'languages':dict(Counter(r['language'] for r in records)),
        'native_loop_sources':sum(r['found_native_loops'] for r in records),'native_loops':loops,
        'supported_external_sources_before':0,'supported_external_sources_after':sum(r['legal_any_route'] for r in records),
        'external_original_build_configurations':len(build_rows),'external_original_compiled':sum(b['compiled'] for b in build_rows),
        'external_original_clean_runs':sum(b.get('clean_run',False) for b in build_rows),'external_replacement_numeric_cases':0,'external_timing_configurations':0,
        'own_controls':len(controls['records']),'own_after_rule_freeze_controls':sum(r['held_out'] for r in controls['records']),
        'own_proof_builds':len(proof['verification']),'own_numeric_cases':proof['numeric_cases'],
        'empty_range_counts':{k:sum(r[k] for r in proof['verification']) for k in ('empty_columns','zero_dot','both_empty')},
        'own_timing_configurations':len(configurations),'own_timing_processes':len(processes),'own_timing_series':len(series),
        'own_series_statuses':dict(Counter(r['comparison']['status'] for r in series)),'own_accepted_contexts':sum(s['selected_variant']=='typed_columns' for r in reports for s in r['selection']),
        'source_edits':0,'post_assessment_rule_narrowing':True,'current_revalidation_numeric_runs':0,
        'revalidated_proof_candidate_contexts':len(revalidation['proof_candidates']),'revalidated_timing_candidate_contexts':len(revalidation['timing_candidates']),
        'revalidated_external_source_findings':len(revalidation['external_sources']),
        'diagnostic_loop_functions':len(functions),'diagnostic_reason_occurrences':dict(reasons),
        'supplemental_observable_probe_builds':len(probes['checks'])+len(probes['supplemental_domain_probe']['checks'])}
    (OUT/'coverage-summary.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    lines=['# Типизированный IR и 50 неизменённых интернет-исходников — 02.10.2026','',
      'Реализован отдельный AST-маршрут `projection_region.typed.v2`: dot → масштабирование → отдельная запись коэффициента → зависимое обновление. На шести собственных контрольных функциях кандидаты автоматически построены и корректны; среди 50 внешних исходников безопасной замены нет. Исходники сохранены побайтно, без исправлений и адаптации алгоритмов.','',
      '## Покрытие и единицы подсчёта','',
      '| Набор | Исходные файлы | Допустимо до → после | Корректные кандидатные замены | Принято по ускорению |',
      '|---|---:|---:|---:|---:|',
      '| Внешний учебный/любительский C/C++ | 50 | 0 → 0 | 0; кандидаты не разрешены | 0 |',
      '| Собственные положительные контроли | 6 | 0 → 6 | 6 | 0 из 24 контекстов |','',
      '«До» для новых контролей — hardened region.v1, не совпадение с релизным хешем. Четыре контроля использованы при разработке; два написаны после фиксации правила, но тем же автором. Они не выдаются за независимо найденные внешние реализации. Число исходных реализаций не увеличивается от двух точностей, переименований, численных исполнений или повторных компиляций.','',
      f'Внешний набор: **50 файлов, 6 групп репозитория/gist, 14 C и 36 C++**, {loops} AST-циклов. Это не 50 независимых авторов или алгоритмов. Выбор широких численных циклов согласован с пользователем; положительная доля для этого набора заранее не гарантировалась.','',
      '## Новый IR и проверка всей функции','',
      'Значение коэффициента отделено от его записи. IR хранит последовательность типизированных выражений, группировку, преобразования и промежуточные присваивания. Обновление может использовать значение более высокой точности, чем записанный коэффициент; скаляры, наблюдаемые после области, сохраняют последнее исходное значение. Dot внутри каждой полосы суммируется в исходном порядке строк.','',
      f'**{len(proof["verification"])} проверочных сборок, {proof["numeric_cases"]:,} численных исполнений**: 6 функций × 2 типа × 3 padding × GCC/Clang × optimized/ASan+UBSan/forced fallback. Сравниваются все четыре владеющих буфера, включая выходы окружения и общий вектор. Проверены хвосты, смещения, все пары пересечений и принудительный исходный путь.','',
      f'Отдельные счётчики: пустые столбцы — {result["empty_range_counts"]["empty_columns"]:,}; нулевой dot — {result["empty_range_counts"]["zero_dot"]:,}; их сочетание — {result["empty_range_counts"]["both_empty"]:,}. Эти группы пересекаются и не суммируются как новые реализации. Проверены ненулевые seed, NaN/Inf-масштабы, отрицательный ноль и промежуточное float-округление. Обязательного нулевого коэффициента при m=0 не предполагается; пустые столбцы дополнительно проверены побитово.','',
      'Допуски: double `atol=1e-12, rtol=1e-10`; float `atol=1e-6, rtol=1e-5`. Новая проверка — проекция/обновление и всё её окружение, а не полный QR. Прежняя проверка A/R/Q полной MGS остаётся отдельным историческим этапом.','',
      '| Контроль | Найдено → допустимо → корректно заменено → ускорение | Категория |',
      '|---|---|---|']
    for rec in controls['records']:
        lines.append(f'| {rec["id"]} | да → да → да → не подтверждено | '+('после фиксации; тот же автор' if rec['held_out'] else 'использован при разработке')+' |')
    lines += ['', '## Полное время и сохранение исходника','',
      f'**{len(configurations)} конфигурации измерений**, {len(processes)} отдельных процессов, {len(series)} парных серии по 31 паре. Геометрии: 256×192, padding 3; 1024×512, padding 1. Оба типа и компилятора, три запуска, два профиля, два scope: полная функция с guard/подготовкой/окружением и allocation+initialization+function+free. Дополнительно 96 контролей порчи четырёх выходных буферов.','',
      f'Статусы отдельных серий: {dict(Counter(r["comparison"]["status"] for r in series))}. Все 576 окон нагрузки допустимы. Однако каждый из 24 контекстов содержит нестабильные серии; **0/24** проходят полный критерий. Исходник выбран во всех контекстах; неудачные и шумные серии не удалялись. Это не доказывает отсутствие ускорения на других размерах/окружениях.','',
      'Критерий сохранён: confirmed_gain для обоих компиляторов, всех трёх процессов, двух профилей и двух областей измерения; medians≥1µs, robust CV≤0.10, нижняя граница CI>1 и полный набор корректности/санитайзеров. Точки с отдельным выигрышем не объявляются подтверждённой областью применения.','',
      '## 50 внешних исходников: исходная программа и отказ преобразования','',
      f'Все 50 обычных translation units разобраны native AST. **200 исходных сборок**, все успешны; **198 запусков** завершились без ошибки, 2 ASan/UBSan-запуска одного файла выявили heap-buffer-overflow. Это не 198 численных проверок замены и не доказательство математической корректности исходных алгоритмов.','',
      'Для каждого файла выполнены GCC/Clang optimized и ASan+UBSan. Поданы upstream sample inputs или отдельные входы по исходным запросам, подключены исходные зависимости. Исходные main, функции и алгоритмы не исправлены. Отдельная доверенная обвязка перенаправляет stdin, настраивает расположение файлов и сохраняет stdout/stderr/созданные output.txt. Сборочные скрипты из репозиториев не запускались.','',
      'Первый отказ typed.v2/region.v1: 36 C++-файлов — preprocessor, 12 C-файлов — region_count (нет подходящего расписания циклов), 2 C-файла — signature. Полная MGS дополнительно даёт not_found на 14 C-файлах; leading-vectors/fixed-element отказывают по препроцессору на всех 50. Native-циклы не засчитаны как найденное поддерживаемое ядро. После первого прохода добавлена отдельная диагностика функций через native AST, без одобрения нового контекста и без построения планов: 83 функции с циклами, ни одна не совпала с принимаемым классом. Число диагностик по правилам/точностям не является числом исходников.','',
      f'Диагностики второго прохода: {dict(reasons)}. `signature` включает int main/возвращаемое значение и неподходящий набор параметров; `type/layout` — контейнеры, ссылки и T**; `loop_structure` — отсутствие нужного расписания явных for-циклов. Эти отказы не утверждают невозможность любой SIMD-векторизации.','',
      'В таблице «циклы» означает AST-инвентаризацию исходника, а не доказанное ядро. «—» означает, что кандидат не был разрешён и проверка/замер замены не выполнялись. Для каждого файла выбран побайтно исходный вариант.','',
      '| Источник, закреплённая версия | Язык / семейство | Циклы AST | Ядро найдено | Допустимо | Корректная замена | Ускорение | Отказ нового IR | Исходные запуски |',
      '|---|---|---:|---|---|---|---|---|---|']
    for rec in records:
        count=sum(rec['native_inventory']['counts'].get(k,0) for k in loop_kinds);clean=sum(b.get('clean_run',False) for b in rec['original_builds']);name=Path(rec['upstream_path']).name
        reason=rec['discovery']['typed_v2']['contexts'][0]['reason_code']
        lines.append(f'| [{rec["id"]}: {name}]({rec["url"]}) | {rec["language"]} / {FAMILIES[rec["id"]]} | {count} | нет | нет | — | — | {reason} | {clean}/4 |')
    lines += ['', '## Структурные ограничения, а не подгонка под мелкие ошибки','',
      '1. **Жизненный цикл состояния.** В собственном контрольном фрагменте старый region.v1 принимал static-аккумулятор за локальный. Второй исходный коэффициент был 3, SIMD-кандидат получил 2. Текущее правило отклоняет persistent storage с `storage_duration`; это самостоятельный контрпример, не один из внешних 50. Общий AST-модуль также защищён от static-нормы MGS.','',
      '2. **Индекс и неизменяемое значение.** После оценки выявлен второй собственный контрпример: `dot=seed+(DATA_TYPE)j` принимался новым правилом, а быстрый путь обращался к отсутствующему j. Исходник компилировался на GCC/Clang, кандидат — нет. Теперь использование индукции как FP-значения отклоняется с `induction_value`; индексы памяти сохраняются. Для поддержки таких значений потребуется поэлементное построение значений полос, а не broadcast.','',
      '3. **Состояние между итерациями и снимки данных.** Внешние Jacobi и Gauss–Seidel похожи по арифметике, но один пишет x_new из старого x, другой немедленно обновляет x. На одинаковом входе первая итерация выводит [2.25,2.333333] и [2.25,1.583333]. Нужны явные версии памяти/зависимости; перенос текущего расписания на оба алгоритма без этого изменит поведение. Horner, ОДУ и итерационные корни также содержат переносимое между итерациями состояние.','',
      '4. **Границы функций и формы памяти.** В learner_50 dot/update вынесены в вызовы, данные представлены double** с отдельными столбцами; внутри helper dot есть ручная развёртка по 5. В learner_34 — std::array и возвращающие функции, в learner_41 — vector<vector<double>>. Требуются модели эффектов вызовов, непрямых видов памяти, их aliasing и порядка группирования. Предполагать непрерывное плоское размещение таких объектов нельзя.','',
      '5. **Несколько вычислений и окружающий I/O.** Регрессия содержит несколько связанных редукций, исключение Гаусса — деление на опорный элемент и row update без dot, квадратура — взвешенную редукцию. Численные блоки часто находятся в int main рядом с вводом/выводом. Ограниченная void-функция с одним ядром не покрывает этот класс; отдельное описание нескольких операций и анализ границ блока нужны до допуска.','',
      '6. **Наблюдаемый контракт и исходные дефекты.** learner_34 принимает B по значению: печатает рассчитанные векторы, но оставляет B вызывающего кода нулевым. Четыре отдельных неизменённых вызова подтвердили это; встроенные assert исходника работают с прежним нулевым B и не служат оракулом замены. stdout также является наблюдаемым результатом. learner_02 имеет выход за границу при печати коэффициентов на upstream input; исходник не исправлен и не может служить корректным численным эталоном на этом входе.','',
      'learner_44 и learner_41 выводят NaN на зафиксированных входах при успешном завершении. Это наблюдение базовой программы, а не ошибка кандидата. learner_31 выводит Inf из-за выбранного входа 0..1 для 1/x; отдельно добавленный вход 1..2 дал 0.693149 на обоих компиляторах/режимах. Этот дополнительный harness-вход учитывается отдельно, первоначальный вход/результат сохранён. Мелкие ошибки чужих исходников не исправлялись и не превращались в новые правила распознавания.','',
      'Практический следующий шаг по внешнему покрытию — один новый ограниченный класс: чистая редукция в возвращающей функции плюс проверяемое описание эффектов вызова. Затем отдельно память контейнеров/указателей и блок внутри int main. Этот вывод — интерпретация корпуса, а не уже реализованная поддержка.','',
      '## Изменения после оценки и воспроизводимость','',
      'До оценки зафиксированы 50 source/input SHA и commit/version URL; frozen rule включает 102 файла. Оценка не изменяла правила под внешние исходники. Native-диагностический драйвер добавлен после первого прохода; его результат не разрешает замены. Его первые технические попытки были прерваны из-за медленных повторных Path.resolve на Windows bind mount; итоговый проход завершился на всех 50 без ошибок. Права KILL добавлены только управляющему контейнеру для прекращения ограниченных дочерних процессов по тайм-ауту.','',
      'После итоговой численной/временной оценки правило **ужесточено** отказом induction_value. Исходный rule-freeze.json и результаты не переписаны; текущий rule-freeze-v2.json и архив pre-induction содержат old/new SHA и причину. Проверена идентичность планов и байтов всех 36 проверочных кандидатных контекстов и 36 сборочных контекстов таймера; повторное распознавание всех 50 дало те же отказы. Это повторная детерминированная проверка, **0 новых численных исполнений и 0 новых временных серий**. Приведённые исполнения относятся к первоначально испытанным байтам, которые текущий генератор выдаёт без изменений.','',
      'Более раннее изменение storage_duration также сделано после прежних GS/region оценок и явно отмечено в их отчётах. Архив pre-storage позволяет повторить старые результаты. Хеш известного релиза не является предикатом распознавания вычислений.','',
      'Артефакты:','',
      '- `eval/learner_numeric_corpus/{manifest.json,snapshots.json,rule-freeze.json,rule-freeze-v2.json,upstream/,inputs/}` — 50 закреплённых источников/входов и зависимости.',
      '- `work/learner-corpus-20261002/` — все 50 JSON, stdout/stderr/output-файлы, побайтные selected originals, native/structural inventory и summary.',
      '- `eval/typed_projection_coverage/` — собственные исходники, фиксированный набор и отдельный measurement protocol/freeze.',
      '- `work/typed-projection-final-20261002.json` — 216 полных проверок/планы; `work/typed-measurements-20261002/` — сырые серии, кандидаты и выбранные оригиналы.',
      '- `work/{storage-lifetime-counterexample,induction-invariance-counterexample,learner-observable-probes,typed-hardening-revalidation}-20261002.json` — отдельные контрпримеры и аудит.',
      '- `eval/frozen_rules/{pre-storage-20261002,pre-induction-20261002}/` — исторические модули и записи изменений.','',
      'Воспроизведение внутри networkless benchmark-runner с read-only Backend/eval/examples и отдельным /results; процессы компиляции/исполнения uid/gid 10002, лимиты времени/памяти, no-new-privileges. При необходимости тайм-аута родительскому контейнеру нужен CAP_KILL; исполняемый исходник полномочий не получает.','',
      '- Текущие полные численные проверки: `python -m eval.check_current_typed_projection`.',
      '- Текущий аудит байтов/отказов: `python -m eval.revalidate_typed_hardening`, исходный work mount на `/evidence:ro`.',
      '- Исторический внешний проход: `python -m eval.evaluate_learner_corpus --output /results`; сначала overlay archived pre-induction typed module для initial freeze.',
      '- Исторические замеры: `python -m eval.measure_typed_projection --proof /evidence/typed-projection-final-20261002.json`; тот же overlay.',
      '- Отчёт: `py -3 -m eval.summarize_typed_learner_corpus`.','',
      'Итоговые Linux-регрессии: **198 passed**. Отдельная попытка в Windows дала 48 passed/1 parse_failed для PolyBench из-за отсутствующего системного C-контекста; соответствующий тест и все остальные прошли в Linux. Это ограничение host toolchain, не изменение допусков.','',
      'Подробные границы принимаемого класса и оценка переиспользования для применения Хаусхолдера: [TYPED_PROJECTION_SUPPORTED_CLASS.md](TYPED_PROJECTION_SUPPORTED_CLASS.md). Полная реализация Хаусхолдера сюда не добавлялась.']
    (ROOT/'docs/TYPED_IR_LEARNER_CORPUS_2026-10-02.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(result))
if __name__=='__main__':main()
