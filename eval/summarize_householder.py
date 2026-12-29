"""Readable whole-procedure evidence from the saved raw paired measurements."""
import argparse
import hashlib
import json
from pathlib import Path
from Backend.householder_eval import build_householder_source
from Backend.leading_vectors_conditions import comparison


def summarize(report):
    if report.get('success') is not True or report.get('validation_passed') is not True:
        raise ValueError('verified procedure report required')
    lines=['# Полная процедура Хаусхолдера: Хессенберг и накопление Q','',
        'Время включает построение отражений, левое обновление, правое обновление A, накопление Q и подготовку МВВ.',
        'Восстановление входной матрицы находится вне таймера. Размеры: 32, 64, 128, 192; lda=n/n+1; смещение 0/1 double.',
        '','## Численная проверка','',
        'По 160 матриц на вариант и сборку: размеры 2..192, оба шага и смещения, обычные, треугольные, масштабированные 1e±100 и почти вырожденные входы.',
        'Предел каждого нормированного инварианта — 1e-10. Различия H/Q с исходником диагностические: отражения чувствительны к округлению на почти вырожденных входах.',
        '', '| Компилятор/сборка | Вариант | Невязка ||AQ−QH||/||A|| | ||QᵀQ−I||/n | Структура | До обнуления / ||A|| |','|---|---|---:|---:|---:|---:|']
    proofs=report['verification']
    if {p['compiler'] for p in proofs}!={'GCC','Clang'}: raise ValueError('both compilers required')
    for p in proofs:
        for mode in ('optimized','asan_ubsan'):
            check=p[mode]
            if check.get('verified') is not True or check.get('cases_per_variant')!=160: raise ValueError('incomplete proof')
            for variant,m in check['variants'].items():
                lines.append(f"| {p['compiler']}/{mode} | {variant} | {m['residual']:.3g} | {m['orthogonality']:.3g} | {m['hessenberg']:.3g} | {m['before_cleanup']:.3g} |")
    lines+=['','## Полное время','','Отношения пересчитаны по сырым парным образцам. Speedup > 1 означает выигрыш варианта в знаменателе. Шумные и невыгодные конфигурации сохранены.',
        '', '| Компилятор | n/lda/offset | исходник/N1 | исходник/N4 | исходник/МВВ | N1/МВВ: speedup, статус | N4/МВВ: speedup, статус |','|---|---|---:|---:|---:|---|---|']
    for m in report['measurements']:
        samples=m['samples_us']
        get=lambda left,right: comparison(samples[left],samples[right])
        natural=[get('original',v) for v in ('N1','N4','MVV')]
        mvv=[get(v,'MVV') for v in ('N1','N4')]
        fmt=lambda value: f"{value['speedup']:.3f}" if value.get('speedup') is not None else 'не измеримо'
        lines.append(f"| {m['compiler']} | {m['n']}/{m['lda']}/{m['offset']} | "+' | '.join(fmt(p) for p in natural)+' | '+' | '.join(fmt(p)+', '+p['status'] for p in mvv)+' |')
    lines+=['','Полная процедура проверена для double/AVX2. Float проверен отдельно для ядра; накопление ошибок полной float-процедуры здесь не оценено.']
    return '\n'.join(lines)+'\n'


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('report',type=Path)
    parser.add_argument('--output',required=True,type=Path,help='Output stem for .cpp and .md')
    args=parser.parse_args()
    report=json.loads(args.report.read_text(encoding='utf-8-sig'))
    source=build_householder_source(report['samples']).encode()
    if hashlib.sha256(source).hexdigest()!=report['source_sha256']: raise ValueError('generated source changed')
    args.output.with_suffix('.cpp').write_bytes(source)
    args.output.with_suffix('.md').write_text(summarize(report),encoding='utf-8')


if __name__=='__main__': main()
