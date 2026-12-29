"""Create an auditable report without pooling samples from separate processes."""
from collections import Counter,defaultdict
import hashlib
import json
import math
from pathlib import Path
from statistics import median,pstdev
from eval.run_row_study import read_json

ROOT=Path(__file__).resolve().parents[1]
FILES={name:ROOT/'work'/file for name,file in {
    'repeat':'row-study-repeat-20261002.json','train':'row-study-train-20261002.json',
    'holdout':'row-study-holdout-20261002.json','mapping':'real-adapter-verification-20261002.json',
    'pilot':'row-retrieval-strict-20261002.json','exploratory_pilot':'row-retrieval-live-20261002.json'}.items()}

def summarize():
    reports={k:read_json(p) for k,p in FILES.items()}
    if not all(r['success'] for r in reports.values()): raise ValueError('incomplete report')
    protocols={reports[k]['protocol_sha256'] for k in ('repeat','train','holdout','pilot')}
    if len(protocols)!=1: raise ValueError('protocol mismatch')
    if reports['holdout']['training_sha256']!=hashlib.sha256(FILES['train'].read_bytes()).hexdigest(): raise ValueError('unfrozen training')
    if reports['pilot']['labels_sha256']!=(ROOT/'eval/real_row_corpus/labels.sha256').read_text().strip(): raise ValueError('changed annotation')
    timing={};between=defaultdict(list);direct=Counter()
    for r in reports['repeat']['runs']:
        ratios=[m['comparisons']['N4']['speedup'] for m in r['measurements']]
        timing.setdefault(r['compiler'],[]).append(math.exp(sum(map(math.log,ratios))/len(ratios)))
        for m in r['measurements']:
            key=(r['compiler'],m['rows'],m['n'],m['lda'],m['start'])
            between[key].append(median(m['samples_us']['N4']))
            direct[m['N1_vs_N4']['status']]+=1
    between_cv={str(k):pstdev(v)/median(v) for k,v in between.items()}
    stable_points={}
    for precision in ('double','float'):
        points=defaultdict(list)
        for r in reports['train']['runs']:
            if r['scalar_type']!=precision: continue
            for m in r['measurements']:
                key=tuple(m[k] for k in ('rows','n','lda','start','matrix_offset','vector_offset','profile'))
                points[key].append(m)
        stable_points[precision]={v:sum(len(ms)==6 and all(m['comparisons'][v]['status']=='confirmed_gain' for m in ms) for ms in points.values()) for v in ('N1','N4')}
    summary={'artifact_sha256':{k:hashlib.sha256(p.read_bytes()).hexdigest() for k,p in FILES.items()},
        'repeat_selections':dict(Counter(s['selected_variant'] for s in reports['repeat']['selections'])),
        'repeat_N4_geometric_mean_by_run':timing,'between_run_N4_median_cv':between_cv,
        'direct_N1_vs_N4':dict(direct),'stable_training_points':stable_points,'frozen_rules':reports['train']['frozen_rules'],
        'pilot':reports['pilot']['summaries'],
        'measurement_counts':{k:sum(len(r['measurements']) for r in reports[k]['runs']) for k in ('repeat','train','holdout')},
        'load_gates_passed':{k:all(r['load_control']['valid'] for r in reports[k]['runs']) for k in ('repeat','train','holdout')}}
    lines=['# Реальный корпус, воспроизводимость SIMD и пилот Qwen','',
        'Все результаты относятся к этой машине (Ryzen 7 7700, Docker/WSL, AVX2), подготовленным буферам и указанным исходникам. Производственный критерий кнопки не изменён.',
        '', '## Корпус','',
        '19 оригинальных фрагментов в 14 файлах: 11 подходят по вычислениям, 8 не относятся к целевому dot/update. Ни один оригинал текущий AST не преобразует напрямую. Четыре ручные адаптации распознаются; их покрытие учитывается отдельно.',
        'В проекте уже был PolyBench/C 4.2.1 beta в examples/polybench. Все 10 выбранных файлов, включая README и лицензию, сверены с официальным архивом: содержимое совпадает после CRLF→LF. Сохранены исходные и нормализованные хеши. Новая копия нужна для происхождения и неизменяемого корпуса, а не для замены существующего набора.',
        'LAPACK 3.12.1 и Eigen 3.4.0 сохранены с лицензиями, версиями и SHA-256. Разметка относится к общему вектору, dot и зависимому обновлению матрицы; «не подходит» не исключает другие виды SIMD.',
        'Для Eigen проверена настоящая applyHouseholderOnTheRight из заголовка релиза: 66 случаев на каждый compiler/build. Все четыре адаптации прошли по 132 проверки независимой dense-формулы на GCC/Clang, optimized и ASan/UBSan. Эти проверки не доказывают замену полного LAPACK/QR; преобразование раскладки, workspace, остальные фазы и вывод R адаптером не представлены.',
        '', '## Повторные запуски','',
        'Пять новых процессов на каждый компилятор, один и тот же LF-исходник e45, одинаковые бинарники внутри кампании. CPU affinity=[2], 31 парный образец, 3 прогрева, 8 отдельных вызовов на канал/образец, чередование порядка. Восстановление входа вне таймера; полная функция e45 и подготовка МВВ внутри таймера. Автовекторизация исходника разрешена.',
        f"Выбор: {summary['repeat_selections']}. Проверка тихого окна прошла во всех запусках. Геометрий с замерами: {summary['measurement_counts']['repeat']} (9 × 2 компилятора × 5 процессов).",
        '', '| Компилятор | Геометрическое среднее ускорения N4, отдельные процессы |','|---|---|']
    for compiler,values in timing.items(): lines.append(f"| {compiler} | {', '.join(f'{v:.3f}' for v in values)} |")
    lines += ['', f"CV медиан N4 между пятью процессами по отдельной геометрии: {min(between_cv.values()):.3%}–{max(between_cv.values()):.3%}. Это описательная оценка; 5 процессов не используются для нового узкого 95% CI, внутрипроцессные образцы не объединены.",
        f"Прямое сравнение N1/N4: {dict(direct)}. confirmed_gain здесь означает, что N4 быстрее N1; confirmed_slowdown — наоборот. Поэтому выбор N4 для всей матрицы не означает преимущество на каждой точке над N1.",
        'Предыдущие CLI/API/UI запуски не были точными повторами: отличались текстовые хеши/форматирование и протокол фиксации результатов; affinity охватывала все CPU. Новая серия показывает воспроизводимость в контролируемом протоколе. Она не отделяет причинный эффект привязки CPU от прогрева, планировщика и состояния хоста: утверждать, что старый разброс объяснён только шумом, нельзя.',
        '', '## Область применения','',
        'До измерений заданы прямоугольные кандидаты правил, обучающая матрица и новые размеры/профили. Для double/float: 96 обучающих геометрий на компилятор/процесс, 3 процесса на каждый из двух компиляторов. На новых входах — 24 новые геометрии/профиля и 3 внешних контроля, также 3 × GCC/Clang.',
        f"Всего обучающих замеров: {summary['measurement_counts']['train']}; отложенных: {summary['measurement_counts']['holdout']}. Проверка численного результата, границ и неизменности вектора выполнялась также непосредственно на каждом измеряемом входе. Основные AVX2-кандидаты прошли полную optimized/ASan/UBSan проверку генератора (31943 double или 127055 float случаев на вариант/компилятор/режим).",
        'Критерий тот же: ≥9 нечётных парных образцов, обе медианы ≥1 мкс, robust CV≤0.10, нижняя граница CI>1, каждый компилятор и каждый процесс. Короткие и шумные точки сохранены в JSON.',
        f"Устойчивые отдельные обучающие точки (из 96, обе компиляции и все 3 процесса): {stable_points}. Это наблюдения на конкретных геометриях и одном профиле, а не правило для диапазона или гарантированное ускорение на новых данных.",
        f"Зафиксированные правила: {summary['frozen_rules']}. Ни одна заданная прямоугольная область не прошла все проверки. Правило на новых входах — original. После просмотра отложенных результатов границы и критерии не подстраивались; положительная область на новых входах не подтверждена.",
        'Отсутствие принятого правила не доказывает невозможность устойчивого выигрыша вообще. Оно означает, что выбранные области и протокол не дали необходимого подтверждения. Устойчивая серия e45 имеет иной окружающий код и не переносится автоматически на изолированное ядро.',
        '', '## AST и AST + Qwen','',
        'Запущена настроенная локальная Qwen2.5-Coder-7B-Instruct Q4_K_M из docker-compose. По одному вызову на файл; temperature=0, seed=42, max_tokens=1024. Модель видит исходник с номерами строк и описание задачи; золотые метки и связи адаптеров ей не передаются. Все запросы, сырые ответы, usage, задержки и результаты AST сохранены.',
        'Совпадение: максимальное взаимно однозначное соответствие с IoU≥0.5; до 4 диапазонов по ≤200 строк. Ложные предложения и слишком узкая/широкая локализация учитываются; дубликаты не получают дополнительного зачёта.',
        'Первый исследовательский прогон сохранён отдельно: json_object позволял ответы {} (10 нарушений схемы на оригиналах). Кроме того, v1 разметки пропустила SLARF-left и левые вызовы двух процедур. Исправление v2 выполнено после первого прогона и до второго; это ограничивает независимость разметки. Первичный подсчёт FP не используется как окончательная оценка. Метки v1 и ответы сохранены для аудита. Во втором прогоне серверу задана точная JSON-схема; семантические критерии не менялись.',
        '', '| Набор | Золотых фрагментов | TP | FP | FN | Некорректный формат | AST: файлов поддержано | Новых допусков AST | Время Qwen / AST, с |','|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for kind,s in summary['pilot'].items():
        lines.append(f"| {kind} | {s['gold_fragments']} | {s['tp']} | {s['fp']} | {s['fn']} | {s['invalid_responses']} | {s['ast_supported_files']} | {s['extra_ast_accepted_fragments']} | {s['model_seconds']:.3f} / {s['ast_seconds']:.3f} |")
    lines += ['', 'Qwen дополнительно локализовала две математически подходящие левые ветви DLARF/SLARF, но это не автоматически преобразуемые фрагменты. Ложные предложения на оригиналах — BiCG (матрица не обновляется) и Durbin (рекуррентное вычисление). На адаптациях слишком узко выделен PolyBench-проекционный фрагмент. AST отдельно уже разрешает четыре адаптации; AST+ИИ не добавил ни одного разрешённого преобразования.',
        'AST здесь — существующий узкий детектор допустимого преобразования, а не универсальный классификатор семантики BLAS/Fortran/шаблонов. Поэтому показатели математического поиска и количество допусков к генерации кода приведены отдельно. Время AST — проверка полного файла; время модели — запрос с локализацией. Это разные операции, сравнение не является тестом скорости равнозначных распознавателей.',
        'Модельный код не исполняется: только точные срезы исходного текста поступают неизменённому AST. Малый корпус и один прогон не обосновывают включение такого поиска в кнопку.',
        '', '## Воспроизведение','',
        'Скрипты запуска C++ предназначены только для networkless benchmark-runner с read-only монтированием Backend/eval/examples. Дочерние процессы используют BenchmarkEngine, uid/gid 10002, ограничения памяти/CPU и существующую контейнерную изоляцию.',
        'Команды внутри этого контейнера (вывод перенаправлять в отдельные JSON на хосте):',
        '```text', 'python -m eval.run_row_study --mode repeat', 'python -m eval.run_row_study --mode train',
        'python -m eval.run_row_study --mode holdout --training /app/training.json',
        'python -m eval.verify_real_adapters', '```',
        'training.json — read-only монтирование уже сохранённого обучающего отчёта. Вывод holdout связан с SHA-256 этого отчёта. Воспроизводимый повтор пилота на хосте после запуска модели:',
        '```text', 'py -3 -m eval.pilot_row_retrieval --strict-schema', 'py -3 -m eval.summarize_row_study', '```',
        'Контекст модели: cached GGUF snapshot 13fb94bfda8c8cf22497dc57b78f391a9acb426a; два shard-файла, alias qwen2.5-coder-7b. Digest образа сервера сохранён в work/row-retrieval-model-image-20261002.txt. inference началась только после всех замеров производительности.',
        '', 'Источники: [LAPACK 3.12.1](https://github.com/Reference-LAPACK/lapack/tree/v3.12.1), [Eigen 3.4.0](https://gitlab.com/libeigen/eigen/-/tree/3.4.0), [PolyBench авторов](https://sourceforge.net/projects/polybench/files/).',
        '', 'Хеши всех результатов:', '```json',json.dumps(summary['artifact_sha256'],indent=2),'```','']
    output=ROOT/'docs/real_row_corpus_reproducibility.md';output.write_text('\n'.join(lines),encoding='utf-8')
    (ROOT/'work/row-study-summary-20261002.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    return summary

if __name__=='__main__': print(json.dumps(summarize(),ensure_ascii=True,indent=2))
