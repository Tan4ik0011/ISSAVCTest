from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

from .analyzer import AnalyzerEngine, CppParseError
from .benchmarker import BenchmarkEngine
from .knowledge_base.loader import load_knowledge_base
from .knowledge_base.validator import (
    find_custom_rules_dirs,
    load_custom_rules,
    validate_rule_file,
)
from .compile_commands import (
    find_includes,
    find_source_files,
    load_compile_commands,
)
from .models import (
    AlignmentProperty,
    AnalysisResult,
    JsonRepository,
    NullRepository,
    SQLiteRepository,
)
from .transformer.engine import ASTTransformerEngine


# Расширения файлов C/C++
_CXX_EXTENSIONS = {".cpp", ".cc", ".cxx", ".c++", ".C"}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="HPC Kernel Analyzer CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    analyze = subparsers.add_parser("analyze", help="analyze one C++ source file")
    analyze.add_argument("source", type=Path)
    analyze.add_argument("--output-dir", type=Path)
    analyze.add_argument("--no-annotations", action="store_true")
    analyze.add_argument("--alignment-report", "-a", action="store_true",
                         help="print human-readable alignment report for all loops")
    analyze.add_argument("--fact-report", "-f", action="store_true",
                         help="dump all extracted facts per loop")
    analyze.add_argument("--rule-report", "-r", action="store_true",
                         help="show which rules fired and which did not")
    analyze.add_argument("--verification-report", "-v", action="store_true",
                         help="print rewrite verification summary (AST/DFG diff)")
    analyze.add_argument("--pr-format", action="store_true",
                         help="output as Markdown code review comment")
    analyze.add_argument("--compile-commands", type=Path,
                         help="path to compile_commands.json (provides include paths)")
    analyze.add_argument("--ci-db", type=Path,
                         help="SQLite database path for CI baseline tracking")
    analyze.add_argument("--ci-baseline", action="store_true",
                         help="save this analysis as a CI baseline")
    analyze.add_argument("--rule-dir", type=Path,
                         help="directory with custom YAML rule files")

    scan = subparsers.add_parser("scan", help="scan directory for C++ files and analyze")
    scan.add_argument("directory", type=Path, help="root directory to scan")
    scan.add_argument("--output-dir", type=Path, help="save per-file JSON reports")
    scan.add_argument("--no-annotations", action="store_true")
    scan.add_argument("--pr-format", action="store_true",
                      help="output as Markdown code review comment")
    scan.add_argument("--ext", nargs="*", default=[".cpp", ".cc", ".cxx"],
                      help="file extensions to scan (default: .cpp .cc .cxx)")
    scan.add_argument("--diff", action="store_true",
                      help="only analyze files changed since the last git commit")
    scan.add_argument("--compile-commands", type=Path,
                      help="path to compile_commands.json (provides include paths)")
    scan.add_argument("--ci-db", type=Path,
                      help="SQLite database path for CI baseline tracking")

    ci = subparsers.add_parser(
        "ci", help="CI pipeline: analyze changed files with baseline comparison"
    )
    ci.add_argument("--db", type=Path, default=Path(".hpc-analyzer.db"),
                    help="SQLite database path (default: .hpc-analyzer.db)")
    ci.add_argument("--compile-commands", type=Path,
                    help="path to compile_commands.json")
    ci.add_argument("--ext", nargs="*", default=[".cpp", ".cc", ".cxx"],
                    help="file extensions (default: .cpp .cc .cxx)")
    ci.add_argument("--git-ref", type=str, default="HEAD",
                    help="git reference to diff against (default: HEAD)")
    ci.add_argument("--pr-format", action="store_true",
                    help="output as Markdown code review comment")

    llm_report = subparsers.add_parser(
        "llm-report", help="report loop-level LLM quality metrics from SQLite"
    )
    llm_report.add_argument(
        "--db", type=Path, default=Path(".hpc-analyzer.db"),
        help="existing SQLite analysis database",
    )
    llm_report.add_argument(
        "--analysis-id", help="limit the report to one analysis session",
    )
    llm_report.add_argument(
        "--format", choices=("text", "json"), default="text",
    )

    llm_eval = subparsers.add_parser(
        "llm-eval", help="run the reproducible loop-level LLM eval corpus"
    )
    llm_eval.add_argument(
        "--db", type=Path, default=Path(".hpc-analyzer.db"),
        help="SQLite analysis database used for eval history",
    )
    llm_eval.add_argument(
        "--corpus", type=Path,
        help="eval corpus directory (default: eval/llm)",
    )
    llm_eval.add_argument(
        "--provider", choices=("mock", "deterministic", "live"), default="mock",
        help="mock: synthetic CI; deterministic: trusted plans + real runner; live: LLM + real runner",
    )
    llm_eval.add_argument(
        "--case", action="append", dest="case_ids",
        help="run only this manifest case id; repeat for multiple cases",
    )
    llm_eval.add_argument(
        "--runs", type=int, choices=(1, 3), default=1,
        metavar="N",
        help="independent eval passes; use 3 for stable 2-of-3 aggregation",
    )

    rule_cmd = subparsers.add_parser(
        "rule", help="управление пользовательскими правилами (DSL)"
    )
    rule_sub = rule_cmd.add_subparsers(dest="rule_command", required=True)

    rule_validate = rule_sub.add_parser("validate", help="проверить YAML-файл правил")
    rule_validate.add_argument("file", type=Path, help="путь к .yaml файлу")
    rule_validate.add_argument("--verbose", "-v", action="store_true",
                                help="показать подробную информацию о правилах")

    rule_list = rule_sub.add_parser("list", help="список пользовательских правил")
    rule_list.add_argument("--dirs", action="store_true",
                           help="показать директории с правилами")
    rule_list.add_argument("--verbose", "-v", action="store_true",
                           help="показать полную информацию")

    transform = subparsers.add_parser(
        "transform", help="применить AST-трансформации к C++ файлу (на копии)"
    )
    transform.add_argument("source", type=Path, help="исходный .cpp файл")
    transform.add_argument("--output", "-o", type=Path,
                           help="сохранить результат (по умолчанию только вывод в stdout)")
    transform.add_argument("--interchange", action="store_true",
                           help="Loop interchange для 2D perfect nest")
    transform.add_argument("--strip-mine", action="store_true",
                           help="Strip-mining (разбивка на блоки)")
    transform.add_argument("--peel", action="store_true",
                           help="Peeling (отщипнуть первые итерации)")
    transform.add_argument("--tile", action="store_true",
                           help="Tiling 2D (разбивка на тайлы)")
    transform.add_argument("--hoist", action="store_true",
                           help="Hoisting инвариантных вычислений")
    transform.add_argument("--strip-mine-factor", type=int, default=64,
                           help="размер блока для strip-mining (default: 64)")
    transform.add_argument("--peel-count", type=int, default=4,
                           help="сколько итераций отщипнуть (default: 4)")
    transform.add_argument("--tile-size", type=int, default=32,
                           help="размер тайла (default: 32)")
    transform.add_argument("--all", "-a", action="store_true",
                           help="применить все применимые трансформации")
    transform.add_argument("--fusion", action="store_true",
                           help="Loop fusion (слияние соседних циклов)")
    transform.add_argument("--fission", action="store_true",
                           help="Loop fission (разделение тела цикла)")
    transform.add_argument("--vl-strip", action="store_true",
                           help="VL strip-mining (автоопределение размера блока по типу)")
    transform.add_argument("--simd-bits", type=int, default=256,
                           help="SIMD-ширина для VL strip-mining (128/256/512, default: 256)")
    transform.add_argument("--arch", type=str, default=None,
                           help="целевая архитектура (sse/avx2/avx512/neon) — переопределяет --simd-bits")
    transform.add_argument("--verify", action="store_true",
                           help="выполнить статическую верификацию AST/DFG")
    transform.add_argument("--runtime-verify", action="store_true",
                           help="выполнить runtime-верификацию (компиляция + запуск + сравнение)")
    transform.add_argument("--diff-only", action="store_true",
                           help="показать только diff, без сохранения")

    benchmark = subparsers.add_parser(
        "benchmark", help="benchmark two trusted local C++ source files"
    )
    benchmark.add_argument("original", type=Path)
    benchmark.add_argument("candidate", type=Path)
    benchmark.add_argument(
        "--unsafe-local",
        action="store_true",
        help="acknowledge that local native code execution is not sandboxed",
    )
    return parser


def _setup_stdio() -> None:
    """Перенастроить stdout/stderr на UTF-8, чтобы Unicode-вывод
    (русские кавычки, тире, →) не ломался на Windows cp1251."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            try:
                stream.reconfigure(encoding='utf-8', errors='replace')
            except Exception:
                pass


_RULE_HEADER = "═" * 62
_SECTION = "─" * 62


def _print_alignment_report(props: list[AlignmentProperty]) -> None:
    """Печатает 5 свойств выравнивания в читаемой таблице."""

    # Группируем по loop_id, внутри по property
    by_loop: dict[str, dict[str, list[AlignmentProperty]]] = {}
    for p in props:
        by_loop.setdefault(p.loop_id, {}).setdefault(p.property, []).append(p)

    for lid in sorted(by_loop.keys()):
        entries = by_loop[lid]
        print(f"\n{_RULE_HEADER}")
        print(f"  Цикл: {lid}")
        print(_RULE_HEADER)

        # 1) Выравнивание первого элемента
        feo = entries.get("first_element_offset", [])
        if feo:
            parts = []
            for e in feo:
                val = e.value if e.value is not None else "—"
                parts.append(f"{e.variable}={val} Б")
            print(f"  Выравнивание первого элемента:  {', '.join(parts)}")
        else:
            print(f"  Выравнивание первого элемента:  — (не определено)")

        # 2) Шаг между блоками (tile_size)
        ts = entries.get("tile_size", [])
        if ts:
            print(f"  Шаг между блоками (tile_size):  {ts[0].value}")
        else:
            print(f"  Шаг между блоками (tile_size):  — (не tiled)")

        # 3) Шаг внутри блока (inner_step)
        inner = entries.get("inner_step", [])
        if inner:
            print(f"  Шаг внутри блока (inner_step):  {inner[0].value}")
        else:
            print(f"  Шаг внутри блока (inner_step):  — (не tiled или step=1)")

        # 4) Ведущая размерность
        ld = entries.get("leading_dim", [])
        if ld:
            parts = [f"{e.variable}={e.value}" for e in ld]
            print(f"  Ведущая размерность матрицы:    {', '.join(parts)}")
        else:
            print(f"  Ведущая размерность матрицы:    — (не определена)")

        # 5) Смещение первого блока
        fbo = entries.get("first_block_offset", [])
        if fbo:
            print(f"  Смещение первого блока:         {fbo[0].value} Б")
        else:
            print(f"  Смещение первого блока:         — (не определено)")

        print(_RULE_HEADER)

    print()


def _scan_directory(
    root: Path,
    extensions: list[str],
) -> list[Path]:
    """Рекурсивно найти все C++ файлы в директории (исключая скрытые папки)."""
    files: list[Path] = []
    skip_dirs = {".git", ".svn", "__pycache__", "node_modules", "build", ".tox"}
    for path in root.rglob("*"):
        # Skip files inside hidden or non-essential directories
        parts = path.relative_to(root).parts
        if any(part.startswith(".") for part in parts):
            continue
        if any(part in skip_dirs for part in parts):
            continue
        if path.is_file() and path.suffix in extensions:
            files.append(path)
    return sorted(files)


def _format_pr_comment(
    results: list[tuple[Path, AnalysisResult | str]],
) -> str:
    """Форматировать результаты анализа как Markdown для PR-комментария."""
    lines: list[str] = [
        "## 📐 HPC Kernel Analyzer — Code Review",
        "",
        "| Файл | Циклов | Замечания | Прагмы | Метрики |",
        "|------|--------|-----------|--------|---------|",
    ]
    total_loops = 0
    total_issues = 0
    total_pragmas = 0
    for file_path, result_or_err in results:
        if isinstance(result_or_err, str):
            lines.append(f"| `{file_path.name}` | — | ❌ {result_or_err} | — | — |")
            continue
        res = result_or_err
        n_loops = len(res.metrics)
        n_issues = len(res.issues)
        n_pragmas = sum(1 for i in res.issues if i.auto_safe)
        total_loops += n_loops
        total_issues += n_issues
        total_pragmas += n_pragmas
        lines.append(f"| `{file_path.name}` | {n_loops} | {n_issues} | {n_pragmas} | {_bandwidth_summary(res.metrics)} |")

    lines.extend([
        "",
        f"**Итого:** {len(results)} файлов, {total_loops} циклов, "
        f"{total_issues} замечаний, {total_pragmas} AUTO-прагм.",
        "",
    ])

    # Детальные замечания
    for file_path, result_or_err in results:
        if isinstance(result_or_err, str):
            continue
        res = result_or_err
        if not res.issues:
            continue
        lines.append(f"### `{file_path.name}`")
        lines.append("")
        for issue in res.issues:
            severity_icon = {"HIGH": "🔴", "MEDIUM": "🟡", "LOW": "🟢", "INFO": "ℹ️"}
            icon = severity_icon.get(issue.severity, "▪️")
            safe = "`AUTO`" if issue.auto_safe else "`REVIEW`"
            lines.append(
                f"- {icon} **Строка {issue.line}:** {issue.title}  "
                f"{safe}  "
                f"[{issue.category_id}]"
            )
            if issue.recommendation:
                lines.append(f"  - *{issue.recommendation}*")
        lines.append("")

    return "\n".join(lines)


def _bandwidth_summary(metrics: list) -> str:
    """Извлечь bandwidth из метрик, если есть."""
    for m in metrics:
        if "bandwidth" in m.name.lower() or "bandwidth" in m.description.lower():
            return m.value
    return "—"


def main(argv: list[str] | None = None) -> int:
    _setup_stdio()
    arguments = _build_parser().parse_args(argv)

    if arguments.command == "analyze":
        repository = _pick_repository(arguments)

        # --compile-commands: extract include paths
        extra_args: list[str] = []
        if getattr(arguments, "compile_commands", None):
            cc_path = _resolve_cc(arguments.compile_commands)
            if cc_path:
                entries = load_compile_commands(cc_path)
                includes = find_includes(entries)
                for inc in includes:
                    extra_args.extend(["-I", inc])
                sys.stderr.write(
                    f"compile_commands: found {len(entries)} entries, "
                    f"{len(includes)} include dirs\n"
                )

        # --rule-dir: load custom rules
        rules_dir = None
        if getattr(arguments, "rule_dir", None):
            rd = arguments.rule_dir.resolve()
            if rd.is_dir():
                rules_dir = str(rd)
            else:
                print(
                    f"Предупреждение: --rule-dir {rd} не существует",
                    file=sys.stderr,
                )

        engine_args: dict[str, object] = {}
        if rules_dir:
            engine_args["rules_dir"] = rules_dir

        try:
            result = AnalyzerEngine(repository, **engine_args).analyze(  # type: ignore[arg-type]
                arguments.source,
                annotate=not arguments.no_annotations,
                collect_fact_report=arguments.fact_report,
                collect_rule_report=arguments.rule_report,
                extra_args=extra_args,
            )
        except CppParseError as exc:
            for diagnostic in exc.diagnostics:
                print(
                    f"{diagnostic.severity} {diagnostic.line}:{diagnostic.column} "
                    f"{diagnostic.message}",
                    file=sys.stderr,
                )
            return 2

        if arguments.pr_format:
            results: list[tuple[Path, AnalysisResult | str]] = [(arguments.source, result)]
            print(_format_pr_comment(results))
            return 0

        output = result.to_dict()
        print(json.dumps(output, ensure_ascii=False, indent=2))

        if arguments.alignment_report and result.alignment_properties:
            _print_alignment_report(result.alignment_properties)

        if arguments.fact_report and result.facts_per_loop:
            _print_fact_report(result.facts_per_loop)

        if arguments.rule_report and result.rules_per_loop:
            _print_rule_report(result.rules_per_loop)

        if arguments.verification_report and result.verification:
            _print_verification_report(result.verification)

        # --ci-db: save to SQLite and optionally compare against baseline
        if getattr(arguments, "ci_db", None):
            _handle_ci_save(result, arguments)

        return 0

    if arguments.command == "scan":
        root = arguments.directory.resolve()
        if not root.is_dir():
            print(f"Ошибка: {root} — не директория", file=sys.stderr)
            return 2

        # --diff: only analyze files changed by git
        if getattr(arguments, "diff", False):
            changed = _git_changed_files(root)
            if changed is None:
                print(
                    "Ошибка: --diff не может определить git diff "
                    "(не git-репозиторий?)",
                    file=sys.stderr,
                )
                return 2
            if not changed:
                print("Нет изменённых файлов (git diff).", file=sys.stderr)
                return 0
            files = _filter_by_ext(changed, arguments.ext)
            if not files:
                print(
                    "Нет C++ файлов среди изменённых.",
                    file=sys.stderr,
                )
                return 0
        else:
            files = _scan_directory(root, arguments.ext)

        if not files:
            print(f"Файлы C++ не найдены в {root}", file=sys.stderr)
            return 1

        # --compile-commands: extract includes
        extra_args_scan: list[str] = []
        if getattr(arguments, "compile_commands", None):
            cc_path = _resolve_cc(arguments.compile_commands)
            if cc_path:
                entries = load_compile_commands(cc_path)
                includes = find_includes(entries)
                extra_args_scan.extend(f"-I{inc}" for inc in includes)

        ci_db: SQLiteRepository | None = None
        if getattr(arguments, "ci_db", None):
            ci_db = SQLiteRepository(arguments.ci_db)

        scan_results: list[tuple[Path, AnalysisResult | str]] = []
        for file_path in files:
            try:
                res = AnalyzerEngine(NullRepository()).analyze(
                    file_path,
                    annotate=not arguments.no_annotations,
                    extra_args=extra_args_scan,
                )
                scan_results.append((file_path, res))
                if ci_db:
                    ci_db.save_session(
                        res,
                        source_file=str(file_path),
                        baseline=False,
                    )
                if arguments.output_dir:
                    out_path = arguments.output_dir / file_path.relative_to(root)
                    out_path = out_path.with_suffix(".json")
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    out_path.write_text(
                        json.dumps(res.to_dict(), ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
            except CppParseError as exc:
                msg = "; ".join(f"{d.line}: {d.message}" for d in exc.diagnostics[:3])
                scan_results.append((file_path, f"Ошибка парсинга: {msg}"))
            except Exception as exc:
                scan_results.append((file_path, str(exc)[:200]))

        if arguments.pr_format:
            print(_format_pr_comment(scan_results))
        else:
            print(json.dumps([
                {"file": str(p.relative_to(root) if p.is_relative_to(root) else p),
                 "status": "ok" if not isinstance(r, str) else "error",
                 "issues": len(r.issues) if not isinstance(r, str) else 0,
                 "error": r if isinstance(r, str) else None,
                 "metrics": [asdict(m) for m in r.metrics] if not isinstance(r, str) else [],
                }
                for p, r in scan_results
            ], ensure_ascii=False, indent=2))
        return 0

    if arguments.command == "rule":
        return _handle_rule(arguments)

    if arguments.command == "ci":
        return _handle_ci(arguments)

    if arguments.command == "llm-report":
        return _handle_llm_report(arguments)

    if arguments.command == "llm-eval":
        return _handle_llm_eval(arguments)

    if arguments.command == "transform":
        return _handle_transform(arguments)

    if not arguments.unsafe_local:
        print(
            "Refusing to run native code locally. Pass --unsafe-local only for trusted files.",
            file=sys.stderr,
        )
        return 2
    result = BenchmarkEngine().run(
        arguments.original.read_text(encoding="utf-8"),
        arguments.candidate.read_text(encoding="utf-8"),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("success") else 1


# ── Transform command (Item 2 — heavy AST transformer) ───────────────

def _handle_transform(arguments) -> int:
    """Handle the 'transform' CLI subcommand."""
    source = arguments.source.resolve()
    if not source.exists():
        print(f"Ошибка: файл не найден — {source}", file=sys.stderr)
        return 2

    # Собираем запрошенные трансформации
    tf = ASTTransformerEngine.TRANSFORM_INTERCHANGE
    ts = ASTTransformerEngine.TRANSFORM_STRIP_MINE
    tp = ASTTransformerEngine.TRANSFORM_PEEL
    tt = ASTTransformerEngine.TRANSFORM_TILE
    th = ASTTransformerEngine.TRANSFORM_HOIST
    tfu = ASTTransformerEngine.TRANSFORM_FUSION
    tfi = ASTTransformerEngine.TRANSFORM_FISSION
    tvl = ASTTransformerEngine.TRANSFORM_VL_STRIP

    if arguments.all:
        transformations = [tf, ts, tp, tt, th, tfu, tfi, tvl]
    else:
        transformations = []
        if arguments.interchange:
            transformations.append(tf)
        if arguments.strip_mine:
            transformations.append(ts)
        if arguments.peel:
            transformations.append(tp)
        if arguments.tile:
            transformations.append(tt)
        if arguments.hoist:
            transformations.append(th)
        if arguments.fusion:
            transformations.append(tfu)
        if arguments.fission:
            transformations.append(tfi)
        if arguments.vl_strip:
            transformations.append(tvl)

    if not transformations:
        print("Укажите хотя бы одну трансформацию (--all или --interchange/--strip-mine/...)"
              "", file=sys.stderr)
        return 2

    engine = ASTTransformerEngine()
    result = engine.transform_file(
        source,
        transformations,
        output_path=arguments.output if arguments.output and not arguments.diff_only else None,
        strip_mine_factor=arguments.strip_mine_factor,
        peel_count=arguments.peel_count,
        tile_size=arguments.tile_size,
        simd_bits=arguments.simd_bits,
        arch=arguments.arch,
        verify=arguments.verify,
        runtime_verify=arguments.runtime_verify,
    )

    if not result.success and not result.has_changes:
        print(f"Трансформация не выполнена: {result.error}", file=sys.stderr)
        return 1

    # Вывод
    if result.diff:
        print(result.diff)

    if result.diffs:
        print(f"\n{'═' * 62}")
        print(f"  Применено трансформаций: {len(result.diffs)}")
        for td in result.diffs:
            print(f"  • [{td.transformation}] {td.summary}  (строка {td.line})")
        print(f"{'═' * 62}")

    if result.warnings:
        print(f"\n  Предупреждения ({len(result.warnings)}):")
        for w in result.warnings:
            print(f"    ⚠ {w}")

    if arguments.verify and result.ast_equivalent is not None:
        print(f"\n{'─' * 62}")
        print(f"  Статическая верификация:")
        print(f"    AST эквивалентность:  {'✓ да' if result.ast_equivalent else '✗ нет'}")
        print(f"    DFG эквивалентность:  {'✓ да' if result.dfg_equivalent else '✗ нет'}")
        if result.similarity is not None:
            print(f"    Схожесть (similarity): {result.similarity:.2f}")
        print(f"{'─' * 62}")

    if arguments.runtime_verify and result.runtime_verification is not None:
        rv = result.runtime_verification
        print(f"\n{'─' * 62}")
        print(f"  Runtime верификация:")
        print(f"    Статус:  {'✓ пройдена' if rv.passed else '✗ НЕ ПРОЙДЕНА'}")
        print(f"    Проверка возможна: {'да' if rv.could_test else 'нет'}")
        if rv.could_test:
            print(f"    Компиляторов: {len(rv.sizes)}")
            for s in rv.sizes:
                status = "✓" if s.passed else "✗"
                print(f"      {status} [{s.config}] "
                      f"mismatches={s.mismatches}, max_diff={s.max_abs_diff:.2e}")
            print(f"    Итого: {rv.summary}")
        print(f"    {rv.explanation}")
        print(f"{'─' * 62}")

    if arguments.output:
        print(f"\n  Результат сохранён: {arguments.output.resolve()}")

    return 0


# ── Fact report (Item 8) ──────────────────────────────────────────────

def _print_fact_report(facts_per_loop: dict[str, list[dict[str, object]]]) -> None:
    """Print all extracted facts grouped by loop."""
    for lid in sorted(facts_per_loop.keys()):
        facts = facts_per_loop[lid]
        print(f"\n{_RULE_HEADER}")
        print(f"  Факты для цикла: {lid}" if lid != "__global__" else f"  Глобальные факты:")
        print(_RULE_HEADER)
        by_source: dict[str, list[dict]] = {}
        for f in facts:
            by_source.setdefault(f["source"], []).append(f)
        for src in sorted(by_source.keys()):
            print(f"\n  [{src}]")
            for f in sorted(by_source[src], key=lambda x: x["fact"]):
                attrs = f["attributes"]
                attr_str = ", ".join(f"{k}={v}" for k, v in attrs.items() if k != "loop_id")
                conf = f["confidence"]
                print(f"    • {f['fact']}" + (f"  ({attr_str})" if attr_str else "") + (f"  [{conf:.1f}]" if conf != 1.0 else ""))
    print()


# ── Rule report (Item 8) ──────────────────────────────────────────────

def _print_rule_report(rules_per_loop: dict[str, list[dict[str, object]]]) -> None:
    """Print which rules fired and which did not, grouped by loop."""
    for lid in sorted(rules_per_loop.keys()):
        rules = rules_per_loop[lid]
        print(f"\n{_RULE_HEADER}")
        print(f"  Правила для цикла: {lid}" if lid != "__global__" else f"  Глобальные правила:")
        print(_RULE_HEADER)
        fired = [r for r in rules if r["action"] != "did_not_fire"]
        not_fired = [r for r in rules if r["action"] == "did_not_fire"]
        if fired:
            print(f"\n  ✓ Сработали ({len(fired)}):")
            for r in sorted(fired, key=lambda x: x["rule_id"]):
                print(f"    {r['rule_id']:25s}  [{r['action']:15s}]  conf={r['confidence']:.3f}")
        if not_fired:
            print(f"\n  ✗ Не сработали ({len(not_fired)}):")
            for r in sorted(not_fired, key=lambda x: x["rule_id"]):
                print(f"    {r['rule_id']:25s}")
    print()


# ── Verification report (Item 7) ──────────────────────────────────────

def _print_verification_report(vr) -> None:
    """Print rewrite verification result."""
    print(f"\n{_RULE_HEADER}")
    print("  Верификация rewrite")
    print(_RULE_HEADER)
    print(f"  AST эквивалентность:    {'✓ да' if vr.ast_equivalent else '✗ нет'}")
    print(f"  DFG эквивалентность:    {'✓ да' if vr.dfg_equivalent else '✗ нет'}")
    print(f"  Схожесть (similarity):  {vr.similarity:.2f}")
    if vr.runtime_passed is not None:
        print(f"  Runtime проверка:       {'✓ пройдена' if vr.runtime_passed else '✗ не пройдена'}")
    print(f"  Итог:                   {vr.explanation}")
    if vr.diffs:
        print(f"\n  Различия ({len(vr.diffs)}):")
        for d in vr.diffs:
            severity = {"info": "ℹ", "warning": "⚠", "error": "✗"}.get(d.severity, "?")
            print(f"    {severity} [{d.path}] {d.property_name}: {d.explanation}")
            if d.original_value and d.optimized_value:
                print(f"       было:  {d.original_value[:80]}")
                print(f"       стало: {d.optimized_value[:80]}")
    print(_RULE_HEADER)
    print()


# ── CI command ───────────────────────────────────────────────────────────


def _handle_ci(arguments) -> int:
    """CI pipeline: diff changed files, analyze, compare vs baseline."""
    repo = SQLiteRepository(arguments.db)

    # 1. Find changed files via git diff
    changed = _git_changed_files(Path.cwd(), ref=arguments.git_ref)
    if changed is None:
        print("Ошибка: не удаётся определить git diff.", file=sys.stderr)
        return 2
    targets = _filter_by_ext(changed, arguments.ext)
    if not targets:
        print("Нет изменённых C++ файлов.", file=sys.stderr)
        return 0

    # 2. compile_commands.json (optional)
    extra: list[str] = []
    if arguments.compile_commands:
        cc_path = _resolve_cc(arguments.compile_commands)
        if cc_path:
            entries = load_compile_commands(cc_path)
            includes = find_includes(entries)
            extra.extend(f"-I{inc}" for inc in includes)

    # 3. Git metadata
    commit_sha = _git_cmd("rev-parse", "HEAD")
    branch = _git_cmd("rev-parse", "--abbrev-ref", "HEAD")

    # 4. Analyze each file and compare
    all_results: list[tuple[Path, AnalysisResult | str]] = []
    for fp in targets:
        print(f"  Анализ: {fp}", file=sys.stderr)
        try:
            result = AnalyzerEngine(NullRepository()).analyze(
                fp, extra_args=extra,
            )
            repo.save_session(
                result,
                source_file=str(fp),
                commit_sha=commit_sha or "",
                branch=branch or "",
                baseline=False,
            )
            # Compare to baseline
            comparison = repo.compare_to_baseline(result, str(fp))
            if comparison["has_baseline"]:
                reg = comparison["regression_count"]
                _print_ci_comparison(fp, comparison)
                all_results.append((fp, result))
            else:
                # First run → save as baseline
                repo.save_session(
                    result,
                    source_file=str(fp),
                    commit_sha=commit_sha or "",
                    branch=branch or "",
                    baseline=True,
                )
                all_results.append((fp, result))
        except CppParseError as exc:
            msg = "; ".join(f"{d.line}: {d.message}" for d in exc.diagnostics[:3])
            all_results.append((fp, f"Ошибка парсинга: {msg}"))
        except Exception as exc:
            all_results.append((fp, str(exc)[:200]))

    # 5. Summary
    n_errors = sum(1 for _, r in all_results if isinstance(r, str))
    n_ok = len(all_results) - n_errors
    print(f"\n{'═' * 62}", file=sys.stderr)
    print(f"  CI завершён: {n_ok} файлов OK, {n_errors} ошибок", file=sys.stderr)
    print(f"{'═' * 62}", file=sys.stderr)

    if arguments.pr_format:
        print(_format_pr_comment(all_results))
    else:
        print(json.dumps([
            {
                "file": str(p),
                "status": "ok" if not isinstance(r, str) else "error",
                "issues": len(r.issues) if not isinstance(r, str) else 0,
                "error": r if isinstance(r, str) else None,
            }
            for p, r in all_results
        ], ensure_ascii=False, indent=2))

    # Return non-zero if any regressions
    return 0 if all(not isinstance(r, str) for _, r in all_results) else 1


def _handle_llm_report(arguments) -> int:
    repository = SQLiteRepository(arguments.db)
    report = repository.get_llm_report(arguments.analysis_id)
    if arguments.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    _print_llm_report(report)
    return 0


def _handle_llm_eval(arguments) -> int:
    from .llm_eval import DEFAULT_CORPUS, run_llm_eval

    try:
        result = run_llm_eval(
            arguments.db,
            corpus_dir=arguments.corpus or DEFAULT_CORPUS,
            provider=arguments.provider,
            progress=True,
            case_ids=arguments.case_ids,
            repetitions=arguments.runs,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"LLM eval failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _print_llm_report(report: dict[str, object]) -> None:
    """Human-readable view of the same deterministic JSON report."""
    print("LLM quality report")
    print(f"  Total loops:                    {report['total_loops']}")
    print(f"  Processed loops:                {report.get('processed_loops', report['eligible_loops'])}")
    print(f"  Optimization-eligible loops:    {report['eligible_loops']}")
    print(f"  Target SIMD-eligible loops:      {int(report.get('target_eligible_loops', report['eligible_loops']))}")
    print(f"  Loops with sufficient evidence: {report['evidence_sufficient_loops']}")
    print(f"  LLM candidates:                 {report['llm_candidate_count']}")
    print(f"  Fully verified candidates:      {report['fully_verified_candidate_count']}")
    print(f"  Alias-guarded candidates:       {int(report.get('alias_guarded_candidate_count', 0))}")
    print(f"  Alias guards fully verified:    {int(report.get('alias_guard_verified_candidate_count', 0))}")
    print(f"  Masked-branch candidates:       {int(report.get('masked_branch_candidate_count', 0))}")
    print(f"  Masked branches verified:       {int(report.get('masked_branch_verified_candidate_count', 0))}")
    print(f"  Accelerated loops:              {report['accelerated_loop_count']}")
    print(f"  Coverage (accelerated/eligible): {float(report['coverage']):.3f}")
    print(f"  Target SIMD coverage:           {float(report.get('target_simd_coverage', report['coverage'])):.3f}")
    print(f"  End-to-end yield:               {float(report.get('end_to_end_yield', report['coverage'])):.3f}")
    safety_accuracy = report.get("safety_accuracy")
    print(
        "  Safety accuracy:               "
        + ("n/a" if safety_accuracy is None else f"{float(safety_accuracy):.3f}")
    )
    print(f"  Compile rate:                   {float(report['compile_rate']):.3f}")
    print(f"  Verified rate:                  {float(report['verified_rate']):.3f}")
    print(f"  SIMD candidate rate:            {float(report.get('simd_candidate_rate', report.get('candidate_creation_rate', 0.0))):.3f}")
    print(f"  Verified without gain:          {int(report.get('verified_no_gain_candidate_count', 0))}")
    print(f"  Compiler-specific gain:         {int(report.get('compiler_specific_gain_candidate_count', 0))}")
    print(f"  Median speedup:                 {report['median_speedup']}")
    print(f"  Geometric mean speedup:         {report['geometric_mean_speedup']}")
    print("  Refusal reasons:")
    reasons = report.get("no_result_reasons", {})
    if isinstance(reasons, dict) and reasons:
        for reason, count in sorted(reasons.items()):
            print(f"    {reason}: {count}")
    else:
        print("    none")
    print("  Speedup by compiler and level:")
    groups = report.get("speedup_by_compiler_and_level", [])
    if isinstance(groups, list) and groups:
        for group in groups:
            print(
                "    {compiler}, L{level}: n={count}, median={median_speedup}, "
                "geomean={geometric_mean_speedup}, median_cv={median_cv}, "
                "median_95%_ci=[{median_ci_low}, {median_ci_high}], "
                "min_samples={min_sample_count}".format(**group)
            )
    else:
        print("    none")


# ── Helpers (CI, diff, compile_commands) ────────────────────────────────


def _pick_repository(arguments) -> JsonRepository | NullRepository:
    """Pick the right repository based on CLI arguments."""
    if getattr(arguments, "output_dir", None):
        return JsonRepository(arguments.output_dir)
    return NullRepository()


def _resolve_cc(cc_arg: Path) -> Path | None:
    """Resolve compile_commands.json path (file or directory)."""
    p = cc_arg.resolve()
    if p.is_dir():
        p = p / "compile_commands.json"
    return p if p.exists() else None


def _git_changed_files(
    cwd: Path, ref: str = "HEAD",
) -> list[Path] | None:
    """Return list of files changed since *ref* using git diff.

    Returns None if git is not available or not a git repo.
    """
    try:
        result = subprocess.run(
            ["git", "diff", "--name-only", f"{ref}^..{ref}", "--diff-filter=ACMR"],
            capture_output=True, text=True, timeout=10, cwd=str(cwd),
        )
        if result.returncode != 0:
            # Try unstaged diff
            result = subprocess.run(
                ["git", "diff", "--name-only", "--diff-filter=ACMR"],
                capture_output=True, text=True, timeout=10, cwd=str(cwd),
            )
        if result.returncode != 0:
            return None
        files = [cwd / p for p in result.stdout.strip().splitlines() if p.strip()]
        return files
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None


def _git_cmd(*args: str) -> str | None:
    """Run a git command and return stdout, or None on failure."""
    try:
        result = subprocess.run(
            ["git", *args],
            capture_output=True, text=True, timeout=10,
        )
        return result.stdout.strip() if result.returncode == 0 else None
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None


def _filter_by_ext(files: list[Path], exts: list[str]) -> list[Path]:
    """Filter files by extension (supports .cpp .cc .cxx .c)."""
    ext_set = set(exts)
    return sorted(f for f in files if f.suffix in ext_set)


def _handle_ci_save(result: AnalysisResult, arguments) -> None:
    """Save result to SQLite CI database (for analyze subcommand)."""
    from .models import SQLiteRepository

    db = SQLiteRepository(arguments.ci_db)
    source_file = str(arguments.source)
    is_baseline = getattr(arguments, "ci_baseline", False)

    commit_sha = _git_cmd("rev-parse", "HEAD")
    branch = _git_cmd("rev-parse", "--abbrev-ref", "HEAD")

    db.save_session(
        result,
        source_file=source_file,
        baseline=is_baseline,
        commit_sha=commit_sha or "",
        branch=branch or "",
    )

    if is_baseline:
        print(
            f"CI baseline сохранён для {source_file}",
            file=sys.stderr,
        )
    else:
        comparison = db.compare_to_baseline(result, source_file)
        if comparison["has_baseline"]:
            _print_ci_comparison(Path(source_file), comparison)
        else:
            print(
                "Нет baseline для сравнения. Используйте --ci-baseline.",
                file=sys.stderr,
            )


# ── Rule command (DSL management) ───────────────────────────────────────


def _handle_rule(arguments) -> int:
    """Handle the 'rule' CLI subcommand."""
    if arguments.rule_command == "list":
        dirs = find_custom_rules_dirs()
        if arguments.dirs:
            if dirs:
                print(f"Директории с пользовательскими правилами ({len(dirs)}):")
                for d in dirs:
                    count = len(list(d.glob("*.yaml")) + list(d.glob("*.yml")))
                    print(f"  • {d.resolve()}  ({count} файлов)")
            else:
                print("Нет директорий с пользовательскими правилами.")
                print()
                print("Создайте директорию .hpc-analyzer/rules/ в корне проекта")
                print("или укажите HPC_RULES_DIR.")
            return 0

        rules = load_custom_rules()
        if not rules:
            print("Нет загруженных пользовательских правил.")
            return 0
        print(f"Пользовательские правила ({len(rules)}):")
        for r in rules:
            if arguments.verbose:
                print(f"\n  {r.id:20s}  [{r.category}]  prio={r.priority}")
                print(f"  {'':20s}  {r.name}")
                print(f"  {'':20s}  {r.description}")
                if r.conditions:
                    for c in r.conditions:
                        print(f"  {'':20s}  если {c.fact_type} {c.params}")
                if r.action_params:
                    print(f"  {'':20s}  → {r.action_type}: {r.action_params}")
            else:
                print(f"  • {r.id:20s}  {r.name}")
        return 0

    if arguments.rule_command == "validate":
        result = validate_rule_file(arguments.file)
        if result.errors:
            print(f"Ошибки в файле {arguments.file}:")
            for err in result.errors:
                print(f"  ✗ [{err.rule_id}] {err.field}: {err.message}")
        if result.warnings:
            print(f"Предупреждения:")
            for w in result.warnings:
                print(f"  ⚠ {w}")
        if result.valid:
            print(f"✅ Файл {arguments.file} корректен "
                  f"({len(result.rules)} правил).")
            if arguments.verbose:
                for r in result.rules:
                    print(f"  • {r.id:20s}  [{r.category}]  {r.name}")
        elif result.errors:
            print(f"❌ Файл {arguments.file} содержит "
                  f"{len(result.errors)} ошибок(и).")
        return 0 if result.valid else 1

    print(f"Неизвестная команда: {arguments.rule_command}", file=sys.stderr)
    return 2


def _print_ci_comparison(file_path: Path, comparison: dict[str, object]) -> None:
    """Print CI comparison summary."""
    fixed = comparison.get("fixed_issues", [])
    new_issues = comparison.get("new_issues", [])
    regression_count = comparison.get("regression_count", 0)

    if isinstance(fixed, list) and fixed:
        print(
            f"  ✓ Исправлено: {len(fixed)} замечаний",
            file=sys.stderr,
        )
    if isinstance(new_issues, list) and new_issues:
        print(
            f"  ✗ Новые замечания: {len(new_issues)} "
            f"(HIGH: {regression_count})",
            file=sys.stderr,
        )
        for ni in new_issues[:5]:
            cid = ni.get("category_id", "?")
            title = ni.get("title", "")
            line = ni.get("line", "?")
            print(f"    [{cid}] {title} (строка {line})", file=sys.stderr)
        if len(new_issues) > 5:
            print(
                f"    ... и ещё {len(new_issues) - 5}",
                file=sys.stderr,
            )
    if not fixed and not new_issues:
        print(
            f"  ✓ Без изменений относительно baseline",
            file=sys.stderr,
        )


if __name__ == "__main__":
    raise SystemExit(main())
