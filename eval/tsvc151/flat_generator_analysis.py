"""Run the unchanged AST/policy bridge in the isolated runner's compiler SDK.

This tool parses source only. It does not compile or execute C++ and does not
establish numerical equivalence. The original remains the pinned reference.
"""

from __future__ import annotations

import argparse
import math
import subprocess
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.candidate_patch import PatchRejected, digest
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT, source_case, split_context
from eval.tsvc151 import matrix33_repair_campaign as base
from eval.tsvc151 import matrix_schedule_search_v3 as generator
from eval.tsvc151.normalization_bridge import analyze
from eval.tsvc151.source_patch_tools import file_sha, identity, read

VERSION = "flat-generator-isolated-ast-v1"
SEALED_FILES = (
    "source.cpp",
    "normalized.cpp",
    "request.json",
    "reserved.json",
    "result.json",
)


def helper_hashes():
    return {
        **base.hashes(),
        **generator.helper_hashes(),
        **{
            name: file_sha(Path(__file__).with_name(name))
            for name in ("flat_generator_analysis.py", "normalization_bridge.py")
        },
        **{
            name: file_sha(ROOT / name)
            for name in ("Backend/candidate_patch.py", "Backend/tsvc_context.py")
        },
    }


def _binding(original, normalized):
    case = source_case(original)
    if case is None:
        raise ValueError("Original must be an unchanged pinned TSVC source")
    if (
        not isinstance(normalized, str)
        or not normalized
        or len(normalized.encode()) > 100_000
    ):
        raise ValueError("Require a bounded nonempty normalized candidate")
    if (
        split_context(normalized) is None
        or split_context(normalized)[0] != split_context(original)[0]
    ):
        raise ValueError("Normalized candidate changed the immutable TSVC environment")
    return {
        "version": VERSION,
        "action": "pure_ast_analysis",
        "case": case["id"],
        "source_sha256": digest(original),
        "normalized_sha256": digest(normalized),
        "implementation": implementation_hash(),
        "helpers": helper_hashes(),
    }


def _verify_inputs(folder, binding):
    if (
        read(folder / "reserved.json") != binding
        or read(folder / "request.json") != binding
    ):
        raise ValueError("AST dispatch binding differs")
    if file_sha(folder / "source.cpp") != binding["source_sha256"]:
        raise ValueError("Pinned source bytes changed")
    if file_sha(folder / "normalized.cpp") != binding["normalized_sha256"]:
        raise ValueError("Normalized candidate bytes changed")


def _result(folder, binding):
    _verify_inputs(folder, binding)
    if not (folder / "receipt.json").is_file():
        raise ValueError("Incomplete AST dispatch; never automatically retry")
    receipt = read(folder / "receipt.json")
    if set(receipt) != set(SEALED_FILES):
        raise ValueError("Incomplete AST result receipt")
    if any(file_sha(folder / name) != receipt[name] for name in SEALED_FILES):
        raise ValueError("AST input or result receipt changed")
    result = read(folder / "result.json")
    if (
        result.get("binding") != binding
        or result.get("source_sha256") != binding["source_sha256"]
        or result.get("normalized_sha256") != binding["normalized_sha256"]
        or result.get("reference") != "original_only"
    ):
        raise ValueError("AST result belongs to another reference/candidate")
    return result


def native(folder):
    """Entrypoint inside benchmark-runner; no native C++ execution occurs."""
    folder = Path(folder).resolve()
    folder.relative_to(ROOT.resolve())
    original = (folder / "source.cpp").read_bytes().decode("utf-8")
    normalized = (folder / "normalized.cpp").read_bytes().decode("utf-8")
    binding = _binding(original, normalized)
    _verify_inputs(folder, binding)
    if (folder / "receipt.json").exists() or (folder / "result.json").exists():
        raise ValueError("AST result already exists; never redispatch")
    try:
        result = analyze(original, normalized, provider=generator.propose)
        result = {**result, "status": "analyzed", "binding": binding}
    except (PatchRejected, ValueError, KeyError, StopIteration) as exc:
        result = {
            "source_sha256": binding["source_sha256"],
            "normalized_sha256": binding["normalized_sha256"],
            "case": binding["case"],
            "reference": "original_only",
            "supported": False,
            "proposals": [],
            "unsupported_reason": str(exc),
            "status": "bridge_policy_rejected"
            if isinstance(exc, PatchRejected)
            else "bridge_request_rejected",
            "error_type": type(exc).__name__,
            "verification_required": True,
            "proof": False,
            "binding": binding,
        }
    write_json(folder / "result.json", result)
    write_json(
        folder / "receipt.json", {name: file_sha(folder / name) for name in SEALED_FILES}
    )
    return _result(folder, binding)


def collect(folder, original, normalized, *, timeout=180):
    """Collect/cache source-bound AST results; ambiguous dispatches are not retried."""
    folder = Path(folder).resolve()
    folder.relative_to(ROOT.resolve())
    if folder == ROOT.resolve():
        raise ValueError("AST output must be a fresh workspace subdirectory")
    if (
        type(timeout) not in {int, float}
        or not math.isfinite(timeout)
        or not 0 < timeout <= 180
    ):
        raise ValueError("AST dispatch timeout must be finite and within (0,180]")
    binding = _binding(original, normalized)
    if folder.exists():
        return _result(folder, binding)
    folder.mkdir(parents=True)
    (folder / "source.cpp").write_bytes(original.encode())
    (folder / "normalized.cpp").write_bytes(normalized.encode())
    write_json(folder / "request.json", binding)
    write_json(folder / "reserved.json", binding)
    relative = folder.relative_to(ROOT.resolve()).as_posix()
    container = "isac-flat-ast-" + identity(str(folder))[:20]
    args = [
        "docker",
        "compose",
        "run",
        "--rm",
        "--no-deps",
        "--pull",
        "never",
        "-T",
        "--name",
        container,
    ]
    for directory in ("Backend", "eval", "work"):
        args += ["-v", f"{ROOT.as_posix()}/{directory}:/app/{directory}:ro"]
    args += [
        "-v",
        f"{folder.as_posix()}:/app/{relative}:rw",
        "-e",
        "PYTHONPATH=/app",
        "-e",
        "LLM_ENABLED=0",
        "--entrypoint",
        "python",
        "benchmark-runner",
        "-B",
        "-m",
        "eval.tsvc151.flat_generator_analysis",
        "--output",
        f"/app/{relative}",
    ]
    try:
        with (folder / "runner.log").open("w", encoding="utf-8") as log:
            subprocess.run(
                args,
                cwd=ROOT,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                check=True,
            )
    except subprocess.TimeoutExpired:
        subprocess.run(
            ["docker", "rm", "-f", container], capture_output=True, timeout=15, check=False
        )
        raise
    return _result(folder, binding)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    native(parser.parse_args().output)
