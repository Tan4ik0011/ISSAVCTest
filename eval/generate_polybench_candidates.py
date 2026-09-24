"""Generate and optionally compile compiler-assisted PolyBench SIMD probes."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from Backend.analyzer import setup_clang
from Backend.ast.data_flow import DataFlowAnalyzer
from Backend.ast.extractor import LoopIRExtractor
from Backend.polybench_candidate_generator import (
    CandidateGenerationError,
    lower_ordered_region_source,
)


def _sha(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _compile(path: Path, original: Path, root: Path) -> list[dict[str, Any]]:
    common = [
        "-x", "c", "-std=c99", "-O3", "-march=native", "-fopenmp-simd",
        "-I", str(root / "utilities"), "-I", str(original.parent),
        "-c", str(path),
    ]
    commands: list[tuple[str, list[str]]] = []
    if shutil.which("gcc"):
        commands.append(("GCC", ["gcc", *common, "-o", "/tmp/issavct-candidate-gcc.o"]))
    clang = shutil.which("clang") or shutil.which("clang++")
    if clang:
        commands.append(("Clang", [clang, *common, "-o", "/tmp/issavct-candidate-clang.o"]))
    results: list[dict[str, Any]] = []
    for compiler, command in commands:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=60)
        results.append({
            "compiler": compiler,
            "compile_ok": completed.returncode == 0,
            "diagnostic": (completed.stderr + completed.stdout)[-1000:],
        })
    return results


def generate(
    *, root: Path, manifest_path: Path, output_dir: Path, compile_candidates: bool,
    backend: str = "avx2",
) -> dict[str, Any]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    setup_clang()
    output_dir.mkdir(parents=True, exist_ok=True)
    extracted: dict[str, Any] = {}
    rows: list[dict[str, Any]] = []

    for case in manifest["cases"]:
        if case["memory_vector_plan"] is None:
            continue
        if not (case["plan_readiness"] or {}).get("lowering_ready"):
            rows.append({"id": case["id"], "generated": False, "reason": "plan_not_ready"})
            continue
        relative = case["source"]["file"]
        original = root / relative
        loop_ir = extracted.get(relative)
        if loop_ir is None:
            loop_ir = LoopIRExtractor(original).extract()
            extracted[relative] = loop_ir
        function = loop_ir.functions[case["source"]["function"]]
        dfg = DataFlowAnalyzer(function).analyze()
        region = case.get("transformation_region")
        targets = (
            tuple(region["target_loop_ids"])
            if region is not None
            else (case["source"]["loop_id"],)
        )
        try:
            candidate = lower_ordered_region_source(
                loop_ir.source_text,
                function,
                dfg,
                targets,
                alias_guard=bool(case["memory_vector_plan"]["alias_guard"]),
                backend=backend,
            )
        except CandidateGenerationError as exc:
            rows.append({"id": case["id"], "generated": False, "reason": str(exc)})
            continue
        output = output_dir / f"{case['id']}.c"
        output.write_text(candidate.source, encoding="utf-8")
        compile_results = (
            _compile(output, original, root) if compile_candidates else []
        )
        rows.append({
            "id": case["id"],
            "generated": True,
            "file": output.name,
            "sha256": _sha(candidate.source),
            "transformed_loop_ids": list(candidate.transformed_loop_ids),
            "ordered": candidate.ordered,
            "alias_guarded": candidate.alias_guarded,
            "scalarized_reductions": list(candidate.scalarized_reductions),
            "lowering_backend": candidate.lowering_backend,
            "compilers": compile_results,
        })

    summary = {
        "schema_version": 1,
        "lowering_backend": backend,
        "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        "generated": sum(item.get("generated", False) for item in rows),
        "skipped_not_ready": sum(
            item.get("reason") == "plan_not_ready" for item in rows
        ),
        "failed_generation": sum(
            not item.get("generated", False)
            and item.get("reason") != "plan_not_ready"
            for item in rows
        ),
        "compiled_by_both": sum(
            bool(item.get("compilers"))
            and all(result["compile_ok"] for result in item["compilers"])
            for item in rows
        ),
        "cases": rows,
    }
    (output_dir / "summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("examples/polybench"))
    parser.add_argument("--manifest", type=Path, default=Path("eval/polybench/manifest.json"))
    parser.add_argument("--output-dir", type=Path, default=Path("work/polybench-candidates"))
    parser.add_argument("--compile", action="store_true")
    parser.add_argument("--backend", choices=("avx2", "omp_simd"), default="avx2")
    args = parser.parse_args()
    result = generate(
        root=args.root.resolve(), manifest_path=args.manifest.resolve(),
        output_dir=args.output_dir.resolve(), compile_candidates=args.compile,
        backend=args.backend,
    )
    print(json.dumps({
        key: result[key]
        for key in (
            "generated", "skipped_not_ready", "failed_generation",
            "compiled_by_both",
        )
    }, indent=2))
    return 0 if result["failed_generation"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
