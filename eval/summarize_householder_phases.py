"""Render measured whole-call decisions, invariant maxima and descriptive phase costs."""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
from statistics import median
from Backend.householder_phases import VARIANTS,PHASES,GEOMETRIES,select_procedure_candidate


def summarize(report):
    if report.get('success') is not True or report.get('validation_passed') is not True:
        raise ValueError('successful verification required')
    source=report['experiment_source']
    if hashlib.sha256(source.encode()).hexdigest()!=report['source_sha256']:
        raise ValueError('source identity differs')
    recomputed=select_procedure_candidate(report['measurements'],VARIANTS)
    if report['selection']['selected_variant']!=recomputed['selected_variant'] or any(
        report['selection']['candidates'][v]['eligible']!=recomputed['candidates'][v]['eligible']
        or report['selection']['candidates'][v]['reasons']!=recomputed['candidates'][v]['reasons']
        or not math.isclose(report['selection']['candidates'][v]['geometric_mean_speedup'],recomputed['candidates'][v]['geometric_mean_speedup'],rel_tol=1e-12)
        for v in VARIANTS[1:]):
        raise ValueError('selection differs from measured evidence')
    if len(report['phase_profiles'])!=len(GEOMETRIES)*2*len(VARIANTS):
        raise ValueError('incomplete phase profiles')
    lines=[f"# Полная процедура Хаусхолдера: {report['scalar_type']}",
           '',f"SHA-256: `{report['source_sha256']}`.",
           f"Процессор: {report['environment']['cpu_model']}; affinity={report['environment']['affinity']}; quota={report['environment']['cpu_quota']}.",
           '', 'Полное время включает все фазы, подготовку МВВ и время жизни workspace. Профили фаз получены отдельной инструментированной сборкой и не используются для выбора.',
           '',f"**Выбран: {report['selection']['selected_variant']}**. Требуется подтверждённый выигрыш во всех 32 конфигурациях обоих компиляторов; сравнение с исходником, CI low>1, robust CV≤10%, медианы≥1 мкс.",
           '', '| Вариант | Средний геометрический speedup | Конфигурации с подтверждённым выигрышем | Остальные статусы |',
           '|---|---:|---:|---|']
    for variant in VARIANTS[1:]:
        statuses=Counter(m['comparisons']['original/'+variant]['status'] for m in report['measurements'])
        gains=statuses.pop('confirmed_gain',0)
        score=report['selection']['candidates'][variant]['geometric_mean_speedup']
        lines.append(f"| {variant} | {score:.3f}× | {gains}/32 | {dict(statuses)} |")
    lines += ['', '## Численные проверки', '',
              '192 случая на вариант/компилятор/сборку: n=2,3,7,16,32,64,128,192; lda=n/n+1; смещение 0/1; плотные, треугольные, большие/малые масштабы, почти вырожденные и нулевые матрицы.',
              'Optimized и ASan/UBSan прошли на GCC и Clang. Только левый SIMD при исходном правом обновлении побитово совпал с исходной процедурой во всех случаях. Защитные области проверены.',
              '', '| Максимум по всем вариантам и сборкам | Значение |', '|---|---:|']
    checks=[v for check in report['verification'] for mode in ('optimized','asan_ubsan') for v in check[mode]['variants'].values()]
    for metric in ('residual','orthogonality','hessenberg','before_cleanup','scaled_residual','scaled_orthogonality'):
        lines.append(f"| {metric} | {max(c[metric] for c in checks):.6g} |")
    lines += ['', 'Политика полной процедуры отделена от atol/rtol ядра. При epsilon=spacing(1):',
              '', f"- quality_cap={report['procedure_policy']['quality_cap']}; инженерный коэффициент=30;",
              '- residual и hessenberg ≤ min(quality_cap, 30·n·epsilon);',
              '- orthogonality и before_cleanup ≤ min(quality_cap, 30·epsilon);',
              '- нормы Frobenius рассчитаны в long double; разницы H/Q с исходником — диагностика.',
              '', '[Higham, Testing Linear Algebra Software](https://nhigham.com/wp-content/uploads/2023/10/high97t.pdf) обосновывает проверку факторизаций через невязку и ортогональность с учётом размерности и машинной точности. Константа 30 здесь — инженерная политика тестирования, а не доказанная универсальная граница Хаусхолдера.',
              '', '## Профили фаз: n=192, lda=192, offset=0', '',
              'Медианы в мкс. Часы/барьеры увеличивают инструментированное время; сумма фаз не равна полному времени. Освобождение workspace не приписано отдельной фазе. Нельзя складывать эти медианы для решения об ускорении.',
              '', '| Компилятор | Вариант | init | reflector | left | right | Q | cleanup | Доля left в сумме профиля |',
              '|---|---|---:|---:|---:|---:|---:|---:|---:|']
    for profile in report['phase_profiles']:
        if (profile['n'],profile['lda'],profile['offset'])!=(192,192,0): continue
        times=profile['medians_us']
        lines.append('| '+profile['compiler']+' | '+profile['variant']+' | '+' | '.join(f'{times[p]:.3f}' for p in PHASES)+f" | {100*profile['fractions_of_profiled_sum']['left']:.1f}% |")
    lines += ['', '## Полное время: n=192, lda=192, offset=0', '', '| Компилятор | Вариант | Медиана, мкс |', '|---|---|---:|']
    for measurement in report['measurements']:
        if (measurement['n'],measurement['lda'],measurement['offset'])!=(192,192,0): continue
        for variant in VARIANTS:
            lines.append(f"| {measurement['compiler']} | {variant} | {median(measurement['samples_us'][variant]):.3f} |")
    lines += ['', 'Это собственная неблочная процедура Hessenberg с явной Q. Отчёт не подтверждает распознавание произвольной полной функции Хаусхолдера, пользу иных размеров или других архитектур.', '']
    return '\n'.join(lines)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('report',type=Path);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();report=json.loads(args.report.read_text(encoding='utf-8-sig'))
    rendered=summarize(report)
    args.output.with_suffix('.md').write_text(rendered,encoding='utf-8')
    args.output.with_suffix('.cpp').write_bytes(report['experiment_source'].encode())


if __name__=='__main__': main()
