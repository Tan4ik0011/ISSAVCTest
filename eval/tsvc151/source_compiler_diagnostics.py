"""Source-bound target-only compiler facts collected in the isolated runner."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest, function_contract
from Backend.generated_runner import FLAGS, compiler_evidence
from Backend.tsvc_context import ROOT, source_case
from eval.tsvc151.source_patch_tools import file_sha, identity, read


def target_facts(source, evidence):
    _, function, _ = function_contract(source)
    lo, hi = function.extent.start.line, function.extent.end.line
    reports = []
    for report in evidence.get("reports", []):
        reports.append(
            {
                **report,
                "remarks": [
                    r for r in report.get("remarks", []) if lo <= r.get("line", -1) <= hi
                ],
            }
        )
    return {
        "source_sha256": digest(source),
        "target_function": function.spelling,
        "scope": "Compiler observations for target only, not dependency proofs",
        "line_start": lo,
        "line_end": hi,
        "flags": list(FLAGS),
        "compiler_reports": reports,
        "target_assembly": {k: v for k, v in evidence.items() if k != "reports"},
        "independence": "unknown unless independently established by source analysis",
    }


def native(source_path, folder):
    from eval.tsvc151.baseline import _engine

    source = source_path.read_text(encoding="utf-8")
    if source_case(source) is None:
        raise ValueError("Require pinned TSVC source")
    result = target_facts(source, compiler_evidence(_engine(), source))
    write_json(folder / "result.json", result)
    write_json(folder / "receipt.json", {"result_sha256": file_sha(folder / "result.json")})
    return result


def collect(folder, source, case):
    folder = Path(folder).resolve()
    folder.relative_to(ROOT.resolve())
    known = source_case(source)
    if known is None or known["id"] != case:
        raise ValueError("Require exact pinned source/case")
    binding = {
        "source_sha256": digest(source),
        "case": case,
        "collector_sha256": file_sha(Path(__file__)),
        "flags": list(FLAGS),
    }
    if folder.exists():
        if read(folder / "reserved.json") != binding:
            raise ValueError("Compiler dispatch binding changed")
        if not (folder / "receipt.json").is_file():
            raise ValueError("Incomplete compiler dispatch; never automatically retry")
        if read(folder / "receipt.json")["result_sha256"] != file_sha(
            folder / "result.json"
        ):
            raise ValueError("Compiler result changed")
        return read(folder / "result.json")
    folder.mkdir(parents=True)
    (folder / "source.cpp").write_bytes(source.encode())
    write_json(folder / "reserved.json", binding)
    relative = folder.relative_to(ROOT.resolve()).as_posix()
    name = "isac-matrix-compiler-" + identity(str(folder))[:16]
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
        name,
    ]
    for directory in ("Backend", "eval"):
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
        "eval.tsvc151.source_compiler_diagnostics",
        "--source",
        f"/app/{relative}/source.cpp",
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
                timeout=240,
                check=True,
            )
    except subprocess.TimeoutExpired:
        subprocess.run(
            ["docker", "rm", "-f", name], capture_output=True, timeout=15, check=False
        )
        raise
    result = read(folder / "result.json")
    if result.get("source_sha256") != binding["source_sha256"]:
        raise ValueError("Compiler result belongs to another source")
    if read(folder / "receipt.json")["result_sha256"] != file_sha(folder / "result.json"):
        raise ValueError("Compiler result receipt changed")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    native(args.source, args.output)
