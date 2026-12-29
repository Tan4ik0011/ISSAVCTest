"""Export full generated/selected C files and report exact evidence scopes."""
from collections import defaultdict
from dataclasses import asdict
import json
import math
from pathlib import Path
from Backend.checked_gramschmidt import ROOT,REFERENCE,REFERENCE_SHA,GSContext,sha
from Backend.gramschmidt_runner import select_contexts

def summarize():
    path=ROOT/'work/gramschmidt-original-20261002.json';report=json.loads(path.read_text(encoding='utf-8-sig'))
    protocol_path=ROOT/'eval/gramschmidt_protocol.json';protocol=json.loads(protocol_path.read_text())
    if report['source_sha256']!=REFERENCE_SHA or report['protocol_sha256']!=sha(protocol_path.read_bytes()): raise ValueError('source/protocol mismatch')
    if not report['success'] or not report['validation_passed'] or report['selection']!=select_contexts(report,protocol): raise ValueError('incomplete evidence or selection mismatch')
    output=ROOT/'work/gramschmidt-checked-20261002';output.mkdir(exist_ok=True)
    selected=[];groups=defaultdict(list)
    for selection in report['selection']:
        context=selection['context'];key=json.dumps(context,sort_keys=True);candidate=report['candidates'][key]
        if sha(candidate['code'].encode())!=candidate['candidate_sha256']:raise ValueError('candidate corruption')
        stem=f"gramschmidt.{context['scalar_type']}.M{context['m_capacity']}.N{context['n_capacity']}.P{context['padding']}"
        (output/(stem+'.candidate.c')).write_text(candidate['code'],encoding='utf-8')
        code=candidate['code'] if selection['selected_variant']=='columns_avx2' else REFERENCE.read_text()
        (output/(stem+'.selected.c')).write_text(code,encoding='utf-8')
        (output/(stem+'.diff')).write_text(report['diffs'][key],encoding='utf-8')
        (output/(stem+'.context.json')).write_text(json.dumps({**selection,'plan':candidate['plan'],
            'candidate_sha256':candidate['candidate_sha256'],'selected_sha256':sha(code.encode()),
            'compile_definitions':GSContext(**context).flags(),'dependencies':'pinned original PolyBench headers and utilities/polybench.c'},indent=2),encoding='utf-8')
        selected.append({**selection,'stem':stem,'selected_sha256':sha(code.encode())})
    (output/'LICENSE.txt').write_bytes((ROOT/'examples/polybench/LICENSE.txt').read_bytes())
    for measurement in report['measurements']:
        key=(measurement['scalar_type'],measurement['m_capacity'],measurement['n_capacity'],measurement['padding'],measurement['compiler'],measurement['profile'],measurement['scope'])
        groups[key].append(measurement)
    lines=['# Автоматическая замена полного оригинального Gram-Schmidt','',
        'Сквозной CLI-маршрут: исходный PolyBench/C 4.2.1 beta → AST C99 с исходными заголовками → закрытое правило → доверенный генератор полной функции → численные проверки → санитайзеры → независимые замеры → выбор исходника или замены.',
        'Это новый маршрут для исходного C-файла, а не ручной row-major/transposed адаптер. Исходник examples/polybench/linear-algebra/solvers/gramschmidt/gramschmidt.c не изменён. Новый маршрут пока не подключён к веб-кнопке.',
        '', '## Распознавание и зависимости','',
        'Первая версия правила принимает полную структуру токенов релиза, допускает комментарии и форматирование. Libclang разбирает настоящую единицу C99, проверяет функцию, типы/размеры двумерных параметров и шесть циклов. Изменённые вычисления, внешний код и макросы отвергаются. Заголовки и polybench.c проверяются по SHA-256. Никакая модель не пишет исполняемую замену.',
        'Генератор сохраняет внешний цикл k, построение R[k][k], Q[:,k] и все наблюдаемые A/R/Q. Меняется только обработка оставшихся столбцов j. Четыре double или восемь float столбцов идут в SIMD-полосах; каждая полоса накапливается по i в прежнем порядке. R[k][j] вычисляется и сохраняется до обновления соответствующего столбца A.',
        'Проверка диапазонов A/R/Q выполняется один раз при входе в полную функцию. Все пары должны быть непересекающимися; размеры и сложения адресов проверяются на переполнение. Проверяется соответствие runtime границ макросам. При пересечении или неподходящих границах исполняется точный исходный цикл. Невыровненные loadu/storeu используются всегда; оставшиеся столбцы обрабатываются скалярно.',
        'Поддерживаются float/double и фиксированные двухмерные строки исходного формата, параметры M,N≤8192, padding≤32, штатные параметрические границы. Другие варианты C99-прототипов, изменённые заголовки и произвольные эквивалентные функции пока не распознаются.',
        '', '## Проверки','',
        f"Сборок проверяющего драйвера: {len(report['verification'])}; выполнено {sum(r['cases'] for r in report['verification'])} случаев (4704 на сборку). GCC/Clang, double/float, padding 0/1/3, optimized, ASan/UBSan и принудительный fallback с санитайзерами.",
        'Проверяются m/n=0 и 1, границы SIMD-блоков, хвосты, смещения указателей, независимые массивы, все три пары точных пересечений и смещения пересечений на один элемент. Есть исходная инициализация, известное полное столбцовое ранговое семейство, зависимые столбцы и нулевые нормы.',
        'Сравнение всех A, R, Q использует прежние пользовательские допуски: double atol=1e-12/rtol=1e-10, float atol=1e-6/rtol=1e-5. NaN должен соответствовать NaN, Inf — тому же знаку Inf; неактивная память и padding сравниваются побитово. Специальная порча каждого из A/R/Q обнаружена для обоих компиляторов и типов.',
        'Невязка: ||B−QR||F/||B||F, ортогональность: ||QᵀQ−I||F, вычисленные в long double. Для B=[I;0]+E, m≥n, ||E||F≤0.01, κ₂≤1.01/0.99 проверяется инженерная граница 64·eps·max(m,n)·1.01/0.99 для обеих реализаций. Это не универсальная теорема о всех входах. Для исходной, широких, рангово-дефицитных матриц и алиасов идеальная ортогональность не требуется; требуется совпадение наблюдаемых результатов.',
        '', '## Производительность и выбор','',
        'До замеров заданы четыре конфигурации, два типа, два входных семейства и два измеряемых объёма работы. Оба компилятора имеют одинаковые -O3 -mavx2 -ffp-contract=off, без fast-math и LTO; автовекторизация исходника разрешена. Clang использует установленный clang++ с явным -x c -std=c99 для обеих исходных единиц.',
        'Три отдельных процесса на каждый compile context и компилятор, CPU affinity=[2], тихое окно перед запуском, 3 прогрева, 31 парный образец с чередованием порядка. Внутрипроцессные образцы не объединяются между процессами. Профиль 0 вызывает настоящую init_array оригинала; профиль 1 — контролируемый вход [I;0]+E (для широких матриц полного столбцового ранга нет).',
        'whole_function включает всю процедуру Gram-Schmidt, нормализацию, проверки диапазонов, SIMD и хвост. allocation_init_function_free дополнительно включает общий malloc/free всех трёх массивов и их инициализацию (для профиля 0 — настоящую init_array). Это полный путь измеряющего драйвера, а не время исходного main с инструментированием PolyBench и polybench_alloc_data. Все дополнительные затраты замены учтены; workspace/упаковки у неё нет. Исходные полные C-файлы компилируются раздельно, статическая kernel_gramschmidt вызывается через одинаковые noinline-мосты; исходные main не используются как измеряющий драйвер.',
        'Для принятия нужны все 24 результата контекста: оба компилятора × три процесса × два семейства × два объёма работы. Критерий сохранён: обе медианы ≥1 мкс, ≥9 нечётных парных образцов, robust CV≤0.10, нижняя граница 95% CI>1 и полный численный/санитарный допуск. Непройденный контекст оставляет оригинал.',
        '', '| Тип | M×N / padding | Решение | Статусы отдельных серий |','|---|---|---|---|']
    for item in selected:
        c=item['context'];lines.append(f"| {c['scalar_type']} | {c['m_capacity']}×{c['n_capacity']} / {c['padding']} | {item['selected_variant']} | {item['statuses']} |")
    lines += ['', 'Диапазоны ниже — медианные ускорения в трёх отдельных процессах; это не объединённый доверительный интервал. Профиль 0 — оригинальная init_array.',
        '', '| Тип | M×N / pad | Компилятор | Профиль | Полная функция, × | Выделение + init + функция + free, × |','|---|---|---|---:|---|---|']
    for dtype,m,n,pad,compiler,profile in sorted({k[:6] for k in groups}):
        values=[]
        for scope in ('whole_function','allocation_init_function_free'):
            rows=groups[(dtype,m,n,pad,compiler,profile,scope)];scores=[r['comparison']['speedup'] for r in rows]
            values.append(f'{min(scores):.3f}–{max(scores):.3f}')
        lines.append(f"| {dtype} | {m}×{n} / {pad} | {compiler} | {profile} | {values[0]} | {values[1]} |")
    lines += ['', '## Диагностика исходной задачи','',
        'Ниже одна серия GCC, исходная инициализация. Значения исходника и замены совпали; высокая ортогональная невязка не скрывается. В частности, при m<n столбцы Q не могут образовать ортонормированное семейство.',
        '', '| Тип | M×N | Относительная невязка B−QR | ||QᵀQ−I||F |','|---|---|---:|---:|']
    for r in report['measurements']:
        if r['compiler']=='GCC' and r['run_index']==0 and r['profile']==0 and r['scope']=='whole_function':
            q=r['quality']['candidate'];lines.append(f"| {r['scalar_type']} | {r['m_capacity']}×{r['n_capacity']} | {q['relative_residual']} | {q['orthogonality_frobenius']} |")
    tests=(ROOT/'work/gramschmidt-tests-20261002.txt').read_text(encoding='utf-8-sig').strip().splitlines()[-1]
    lines += ['', '## Регрессии и воспроизведение','',f'Новый детектор, генератор, выбор и существующие сценарии: {tests}.']
    regression_path=ROOT/'work/gramschmidt-e45-regression-20261002.json'
    if regression_path.exists() and regression_path.stat().st_size:
        regression=json.loads(regression_path.read_text(encoding='utf-8-sig'))
        if not regression['success'] or not regression['validation_passed']:raise ValueError('e45 regression')
        lines += [f"e45 заново прошёл прежний runner: вся функция и выделенное ядро, GCC/Clang, optimized и ASan/UBSan. Выбран {regression['selection']['selected_variant']}. Совпадение старого коэффициента ускорения не являлось проверкой."]
    lines += ['', 'Запуск в networkless benchmark-runner с read-only монтированиями Backend/eval/examples:',
        '```text','python -m eval.check_gramschmidt','```',
        'Вывод сохранить в work/gramschmidt-original-20261002.json на хосте. Экспорт/отчёт:',
        '```text','py -3 -m eval.summarize_gramschmidt','```',
        'Готовые полные *.candidate.c (численно проверенная гипотеза), *.selected.c (итог выбора), *.diff и *.context.json сохранены в work/gramschmidt-checked-20261002. Рядом лицензия оригинального PolyBench. При компиляции обязательны контекстные M/N/padding/тип и исходные заголовки; context.json содержит определения и пути.',
        'Это одна форма настоящей полной функции и несколько проверенных compile contexts. Результаты не заявляются для всех размеров, обусловленностей, других QR-алгоритмов или платформ.',
        '', f"SHA-256 отчёта: {sha(path.read_bytes())}; исходника LF: {report['source_sha256']}; протокола: {report['protocol_sha256']}.",
        'Источники сохранены локально с лицензией: PolyBench/C 4.2.1 beta в examples/polybench; побайтовый официальный снимок в eval/real_row_corpus/upstream/polybench.', '']
    (ROOT/'docs/gramschmidt_original_pipeline.md').write_text('\n'.join(lines),encoding='utf-8')
    (output/'README.md').write_text('Полные автоматически полученные C-файлы; подробнее ../../docs/gramschmidt_original_pipeline.md.\n\n.selected.c содержит решение для точного compile context, .candidate.c — проверенную SIMD-гипотезу. Не переносите замеры на другие размеры/входы. Компилируйте с определениями из .context.json и оригинальными заголовками PolyBench.\n',encoding='utf-8')
    summary={'selection':selected,'verification_cases':sum(r['cases'] for r in report['verification']),'measurement_count':len(report['measurements']),
        'report_sha256':sha(path.read_bytes()),'tests':tests}
    (ROOT/'work/gramschmidt-summary-20261002.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    return summary

if __name__=='__main__':print(json.dumps(summarize(),ensure_ascii=True,indent=2))
