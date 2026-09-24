"""Build a reproducible vectorization-obstacle profile for PolyBench/C.

The report deliberately separates static facts from compiler evidence:

* obstacle labels are multi-label (a loop may have several constraints);
* ``primary_status`` is exclusive and therefore sums to the loop total;
* ``already_vectorized`` requires a GCC or Clang vectorizer remark;
* ``static_simd_ready`` only means that this analyzer found no listed barrier.

Run from the repository root (the Docker CLI image supplies libclang and both
compilers):

    python eval/polybench_vectorization_profile.py \
      --root examples/polybench --output work/polybench-vector-profile.json
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from Backend.analyzer import setup_clang
from Backend.ast.data_flow import DataFlowAnalyzer
from Backend.ast.extractor import LoopIRExtractor
from Backend.ast.ir import (
    AccessPatternKind,
    AccessType,
    LoopInfo,
    MemoryRegionKind,
)
from Backend.compiler_report import CompilerReportEngine


OBSTACLE_ORDER = (
    "recurrence",
    "complex_indexing",
    "branching",
    "stride",
    "aliasing",
    "reduction",
)


def _loop_span(loop: LoopInfo) -> tuple[int, int]:
    return loop.line, loop.line + loop.source_text.count("\n")


def _writes(access_type: AccessType) -> bool:
    return access_type in {AccessType.WRITE, AccessType.READ_WRITE}


def _subtree_accesses(loop: LoopInfo) -> list[Any]:
    accesses = list(loop.memory_accesses)
    for nested in loop.nested:
        accesses.extend(_subtree_accesses(nested))
    return accesses


def _has_possible_pointer_alias(function: Any, loop: LoopInfo) -> bool:
    """True when two accessed pointer parameters may overlap and one is written."""
    by_region: dict[str, list[Any]] = defaultdict(list)
    for access in _subtree_accesses(loop):
        name = access.memory_region or access.variable.split(".", 1)[0]
        by_region[name].append(access)

    signature = getattr(function, "signature", None)
    pointer_like_params = {
        name for _dtype, name in getattr(signature, "pointers", [])
    }
    # C function parameters declared as T a[N][M] decay to pointers, but
    # libclang exposes their spelling as an array type in this corpus.
    for bucket in ("floats", "ints", "others"):
        pointer_like_params.update(
            name for dtype, name in getattr(signature, bucket, []) if "[" in dtype
        )

    names = sorted(by_region)
    for index, left_name in enumerate(names):
        left = function.memory_regions.get(left_name)
        left_is_pointer = (
            bool(left and left.kind == MemoryRegionKind.POINTER_PARAM)
            or left_name in pointer_like_params
        )
        if not left_is_pointer:
            continue
        for right_name in names[index + 1 :]:
            right = function.memory_regions.get(right_name)
            right_is_pointer = (
                bool(right and right.kind == MemoryRegionKind.POINTER_PARAM)
                or right_name in pointer_like_params
            )
            if not right_is_pointer:
                continue
            if left and right and left.is_restrict and right.is_restrict:
                continue
            accesses = by_region[left_name] + by_region[right_name]
            if any(_writes(access.access_type) for access in accesses):
                return True
    return False


def classify_static(function: Any, loop: LoopInfo, dfg: Any) -> set[str]:
    """Return conservative, multi-label static categories for one loop."""
    labels: set[str] = set()
    true_loop_carried = any(
        dep.is_loop_carried
        and "possible_pointer_param_alias" not in dep.reason
        and dep.reason != "possible_alias"
        and getattr(dep.kind, "name", "") not in {"REDUCTION", "POINTER_SWAP"}
        for dep in dfg.dependences_for_loop(loop.id)
    )
    if true_loop_carried or dfg.scalar_recurrences.get(loop.id):
        labels.add("recurrence")
    if dfg.scalar_reductions.get(loop.id) or loop.reduction_vars:
        labels.add("reduction")
    if loop.has_branching or loop.has_conditional_operator:
        labels.add("branching")
    if _has_possible_pointer_alias(function, loop):
        labels.add("aliasing")

    # Access-pattern attributes are normalized against the loop that directly
    # owns them.  Reusing a child's stride for its parent would over-report
    # strided outer loops, so geometry labels intentionally use direct accesses.
    accesses = loop.memory_accesses
    complex_kinds = {
        AccessPatternKind.GATHER,
        AccessPatternKind.SCATTER,
        AccessPatternKind.RANDOM,
    }
    if any(
        access.has_indirect_index
        or access.has_non_affine_index
        or access.pattern in complex_kinds
        for access in accesses
    ):
        labels.add("complex_indexing")

    stride_kinds = {
        AccessPatternKind.CONSTANT_STRIDE,
        AccessPatternKind.VARIABLE_STRIDE,
    }
    if (
        loop.step != 1
        or bool(loop.stride_accesses)
        or any(
            access.pattern in stride_kinds
            and (access.stride is None or abs(access.stride) != 1)
            for access in accesses
        )
    ):
        labels.add("stride")
    return labels


def primary_status(labels: set[str], vectorized_by: Iterable[str]) -> str:
    """Return one status; values across all loops form an exact partition."""
    if tuple(vectorized_by):
        return "already_vectorized"
    for category in OBSTACLE_ORDER:
        if category in labels:
            return category
    return "static_simd_ready"


def _compiler_commands(source: Path, root: Path) -> list[tuple[str, list[str]]]:
    common = ["-O3", "-march=native", "-I", str(root / "utilities"), "-c", str(source)]
    commands: list[tuple[str, list[str]]] = []
    if shutil.which("gcc"):
        commands.append((
            "GCC",
            ["gcc", "-std=c99", "-fopt-info-vec-all", *common, "-o", "/tmp/polybench-gcc.o"],
        ))
    clang = shutil.which("clang") or shutil.which("clang++")
    if clang:
        commands.append((
            "Clang",
            [
                clang, "-x", "c", "-std=c99",
                "-Rpass=loop-vectorize", "-Rpass-missed=loop-vectorize",
                "-Rpass-analysis=loop-vectorize", *common,
                "-o", "/tmp/polybench-clang.o",
            ],
        ))
    return commands


def _compiler_evidence(source: Path, root: Path) -> tuple[dict[int, set[str]], list[dict[str, Any]]]:
    """Compile a complete benchmark and map vectorized remarks to source lines."""
    parser = CompilerReportEngine()
    vectorized: dict[int, set[str]] = defaultdict(set)
    runs: list[dict[str, Any]] = []
    for compiler, command in _compiler_commands(source, root):
        try:
            completed = subprocess.run(command, capture_output=True, text=True, timeout=60)
            combined = completed.stderr + "\n" + completed.stdout
            remarks = parser._parse_remarks(combined, compiler)  # stable parser used by production
            for remark in remarks:
                if remark.kind == "vectorized":
                    vectorized[remark.line].add(compiler)
            runs.append({
                "compiler": compiler,
                "compile_ok": completed.returncode == 0,
                "vectorized_remarks": sum(r.kind == "vectorized" for r in remarks),
                "not_vectorized_remarks": sum(r.kind == "not_vectorized" for r in remarks),
                "error": "" if completed.returncode == 0 else combined[-500:],
            })
        except (OSError, subprocess.TimeoutExpired) as exc:
            runs.append({
                "compiler": compiler,
                "compile_ok": False,
                "vectorized_remarks": 0,
                "not_vectorized_remarks": 0,
                "error": str(exc),
            })
    return vectorized, runs


def build_profile(root: Path) -> dict[str, Any]:
    paths = [
        line.removeprefix("./").strip()
        for line in (root / "utilities" / "benchmark_list").read_text().splitlines()
        if line.strip()
    ]
    setup_clang()
    rows: list[dict[str, Any]] = []
    compiler_runs: list[dict[str, Any]] = []

    for relative in paths:
        source = root / relative
        loop_ir = LoopIRExtractor(source).extract()
        if loop_ir is None:
            continue
        line_evidence, file_runs = _compiler_evidence(source, root)
        compiler_runs.append({"file": relative, "runs": file_runs})

        for name, function in loop_ir.functions.items():
            if not name.startswith("kernel_"):
                continue
            dfg = DataFlowAnalyzer(function).analyze()
            loops = list(function.loop_map.values())
            # Remarks normally point to the loop header.  If a compiler points
            # inside the body, assign it only to the narrowest containing loop.
            by_loop: dict[str, set[str]] = defaultdict(set)
            for line, compilers in line_evidence.items():
                exact = [loop for loop in loops if loop.line == line]
                candidates = exact or [
                    loop for loop in loops
                    if _loop_span(loop)[0] <= line <= _loop_span(loop)[1]
                ]
                if candidates:
                    chosen = min(candidates, key=lambda item: _loop_span(item)[1] - item.line)
                    by_loop[chosen.id].update(compilers)

            for loop in loops:
                labels = classify_static(function, loop, dfg)
                vectorized_by = sorted(by_loop.get(loop.id, set()))
                rows.append({
                    "file": relative,
                    "function": name,
                    "loop_id": loop.id,
                    "line": loop.line,
                    "static_labels": sorted(labels),
                    "vectorized_by": vectorized_by,
                    "primary_status": primary_status(labels, vectorized_by),
                })

    multi = Counter(label for row in rows for label in row["static_labels"])
    primary = Counter(row["primary_status"] for row in rows)
    vectorized = Counter(
        compiler for row in rows for compiler in row["vectorized_by"]
    )
    examples: dict[str, list[str]] = {}
    for category in (*OBSTACLE_ORDER, "already_vectorized", "static_simd_ready"):
        matching = [
            row for row in rows
            if category in row["static_labels"] or row["primary_status"] == category
        ][:8]
        examples[category] = [
            f'{row["file"]}:{row["line"]} ({row["function"]})'
            for row in matching
        ]

    compile_failures = [
        {"file": item["file"], "compiler": run["compiler"], "error": run["error"]}
        for item in compiler_runs for run in item["runs"] if not run["compile_ok"]
    ]
    return {
        "schema_version": 1,
        "definition": {
            "scope": "all loops, including nested loops, in official PolyBench kernel_* functions",
            "multi_label": "static categories overlap",
            "primary_status": "exclusive partition; already_vectorized has priority",
            "already_vectorized": "at least one GCC/Clang vectorizer success remark",
            "static_simd_ready": "no listed static obstacle; not a proof of vectorization",
        },
        "summary": {
            "official_benchmarks": len(paths),
            "computational_loops": len(rows),
            "multi_label_counts": {
                category: multi.get(category, 0) for category in OBSTACLE_ORDER
            },
            "primary_status_counts": {
                category: primary.get(category, 0)
                for category in (
                    "already_vectorized", *OBSTACLE_ORDER, "static_simd_ready"
                )
            },
            "vectorized_by_compiler": dict(sorted(vectorized.items())),
            "vectorized_by_both": sum(
                set(row["vectorized_by"]) == {"GCC", "Clang"} for row in rows
            ),
            "compile_failures": len(compile_failures),
        },
        "examples": examples,
        "compiler_failures": compile_failures,
        "loops": rows,
    }


def _markdown(profile: dict[str, Any]) -> str:
    summary = profile["summary"]
    total = summary["computational_loops"]
    lines = [
        "# PolyBench: профиль препятствий векторизации",
        "",
        f"Область: {summary['official_benchmarks']} официальных программ, "
        f"{total} циклов в `kernel_*` (включая вложенные).",
        "",
        "## Пересекающиеся статические признаки",
        "",
        "| Признак | Циклов | Доля |",
        "|---|---:|---:|",
    ]
    for category in OBSTACLE_ORDER:
        count = summary["multi_label_counts"].get(category, 0)
        lines.append(f"| `{category}` | {count} | {count / total:.1%} |")
    lines.extend([
        "",
        "Один цикл может находиться в нескольких строках таблицы.",
        "",
        "## Взаимоисключающий основной статус",
        "",
        "| Статус | Циклов | Доля |",
        "|---|---:|---:|",
    ])
    for category, count in sorted(summary["primary_status_counts"].items()):
        lines.append(f"| `{category}` | {count} | {count / total:.1%} |")
    lines.extend([
        "",
        "## Подтверждение компиляторами",
        "",
        f"- GCC отметил как векторизованные: {summary['vectorized_by_compiler'].get('GCC', 0)} циклов.",
        f"- Clang отметил как векторизованные: {summary['vectorized_by_compiler'].get('Clang', 0)} циклов.",
        f"- Оба компилятора: {summary['vectorized_by_both']} циклов.",
        f"- Неуспешных компиляций: {summary['compile_failures']}.",
        "",
        "`already_vectorized` — это наличие положительного compiler remark, а не измеренное ускорение. "
        "`static_simd_ready` — отсутствие известных барьеров, но не доказательство корректности или выигрыша.",
    ])
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("examples/polybench"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--markdown", type=Path)
    args = parser.parse_args()
    profile = build_profile(args.root.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(profile, indent=2), encoding="utf-8")
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(_markdown(profile), encoding="utf-8")
    print(json.dumps(profile["summary"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
