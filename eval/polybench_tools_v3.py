"""Source-bound compiler facts and explicit generator tool, without model judgement."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from Backend.atomic_json import write_json
from eval import polybench_matrix_candidates as generator
from eval import polybench_matrix_trial as native
from eval import polybench_qwen_campaign as policy
from eval.tsvc151.source_patch_tools import identity


def proposals(source):
    try:
        candidate, stages = generator.propose(source)
    except generator.UnsupportedError as exc:
        return {"proposals": [], "unsupported_reason": str(exc)}
    start, end = policy.boundaries(candidate)
    replacement = candidate[start:end]
    item = {
        "source_id": identity({"source": source}),
        "replacement": replacement,
        "family": "ordered_init_reduction_distribution",
        "stages": stages,
        "status": "unverified; requires full native check",
    }
    return {"proposals": [{**item, "proposal_id": identity(item)}]}


def parse_action(text, *, hypothesis_done, available):
    import json

    action = json.loads(text, object_pairs_hook=policy._object)
    if not isinstance(action, dict):
        raise ValueError("One action object required")
    kind = action.get("action")
    schema = {
        "hypothesis": {"action", "hypothesis"},
        "list_transformations": {"action"},
        "check_generated": {"action", "proposal_id"},
        "generate": {"action", "replacement", "reason"},
        "finish": {"action", "reason"},
    }
    if kind not in schema or set(action) != schema[kind]:
        raise ValueError("Unknown action or unexpected fields")
    if not hypothesis_done and kind != "hypothesis":
        raise ValueError("First state the specific hypothesis and compiler blocker")
    if kind == "hypothesis" and (
        hypothesis_done
        or not isinstance(action["hypothesis"], str)
        or not 1 <= len(action["hypothesis"]) <= 1600
    ):
        raise ValueError("State one initial hypothesis in 1..1600 characters")
    if kind == "check_generated" and action["proposal_id"] not in available:
        raise ValueError("Request list_transformations first; use its exact proposal_id")
    if kind == "finish" and (
        not isinstance(action["reason"], str) or not 1 <= len(action["reason"]) <= 1600
    ):
        raise ValueError("Brief finish reason required")
    return action


def diagnose(root, case, output):
    if case not in native.CASES or output.exists():
        raise ValueError("Pinned cohort and fresh diagnostics directory required")
    output.mkdir(parents=True)
    source_path = native.discover(root, case)
    source = source_path.read_text()
    start, end = policy.boundaries(source)
    kernel_start = list(re.finditer(r"\bvoid\s+kernel_\w+\s*\(", source[:start]))[
        -1
    ].start()
    line_lo = source[:kernel_start].count("\n") + 1
    line_hi = source[:end].count("\n") + 1
    src = output / "source.c"
    src.write_text(native.instrument(source))
    results = []
    for name, executable, flags in (
        ("GCC", "gcc", ["-fopt-info-vec-all"]),
        (
            "Clang",
            "clang++",
            [
                "-Rpass=loop-vectorize",
                "-Rpass-missed=loop-vectorize",
                "-Rpass-analysis=loop-vectorize",
            ],
        ),
    ):
        args = [
            executable,
            *native.FLAGS,
            "-DMEDIUM_DATASET",
            "-I",
            str(root / "utilities"),
            "-I",
            str(source_path.parent),
            *flags,
            "-S",
            str(src),
            "-o",
            str(output / (name + ".s")),
        ]
        try:
            result = native.process(args, output / (name + "-compile.json"))
            messages = []
            for line in result.stderr.splitlines():
                location = re.search(re.escape(str(src)) + r":(\d+):", line)
                if location and line_lo <= int(location[1]) <= line_hi:
                    messages.append(line.replace(str(src), "source.c"))
            results.append({"compiler": name, "available": True, "remarks": messages[:30]})
        except (ValueError, RuntimeError, OSError) as exc:
            results.append({"compiler": name, "available": False, "error": str(exc)})
    region = source[start:end]
    observations = [
        {"line": source[:start].count("\n") + i + 1, "statement": line.strip()}
        for i, line in enumerate(region.splitlines())
        if "[" in line and re.search(r"(?:\+=|-=|\*=|(?<![<>=!])=(?!=))", line)
    ]
    result = {
        "source_id": identity({"source": source}),
        "source_sha256": native.sha(source_path),
        "compilers": results,
        "array_shapes": native.array_shapes(source),
        "access_observations": observations[:30],
        "dependence_status": "Not proven; source observations and compiler reports only",
    }
    write_json(output / "result.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--case", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    diagnose(args.root, args.case, args.output)
