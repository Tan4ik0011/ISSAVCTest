"""Dispatch six frozen s1115 comparisons to the existing isolated runner."""

import argparse
import hashlib
import subprocess
import time
from pathlib import Path

from Backend.atomic_json import write_json
from eval.triz_s1115_ablation import prepare

ROOT = Path(__file__).resolve().parents[1]
STANDARD = "standard"
NO_VECTOR = "no-vectorization"
# Measure the primary plain tile first and alternate mode order across schedules.
ORDER = (
    (2, STANDARD),
    (2, NO_VECTOR),
    (1, NO_VECTOR),
    (1, STANDARD),
    (0, STANDARD),
    (0, NO_VECTOR),
)
WALL_SECONDS = 1800
CLEANUP_SECONDS = 15


def _command(output: Path, candidate: int, mode: str, container: str) -> list[str]:
    relative = output.relative_to(ROOT).as_posix()
    mounts = [
        part
        for name in ("Backend", "eval", "work")
        for part in ("-v", f"{(ROOT / name).as_posix()}:/app/{name}:ro")
    ]
    return [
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
        *mounts,
        "-v",
        f"{output.as_posix()}:/app/{relative}:rw",
        "-e",
        "PYTHONPATH=/app",
        "-e",
        "LLM_ENABLED=0",
        "--entrypoint",
        "python",
        "benchmark-runner",
        "-B",
        "-m",
        "eval.triz_s1115_ablation",
        "run",
        "--output",
        f"/app/{relative}",
        "--candidate",
        str(candidate),
        "--mode",
        mode,
    ]


def _dispatch(command, log, timeout, container, deadline):
    try:
        with log.open("xb") as stream:
            completed = subprocess.run(
                command, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout
            )
        return {"status": "exited", "exit_code": completed.returncode}
    except subprocess.TimeoutExpired:
        try:
            cleanup = subprocess.run(
                ["docker", "rm", "-f", container],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=max(0.01, deadline - time.monotonic()),
            )
            return {
                "status": "timeout",
                "cleanup_exit_code": cleanup.returncode,
                "cleanup_stderr": cleanup.stderr,
            }
        except (OSError, subprocess.TimeoutExpired) as error:
            return {"status": "timeout", "cleanup_error": str(error)}
    except OSError as error:
        return {"status": "launch_error", "error": str(error)}


def run(output: Path) -> int:
    output = output.resolve()
    output.relative_to(ROOT / "work")
    prepare(output)
    journal = output / "dispatch.json"
    state = {
        "order": ORDER,
        "wall_seconds": WALL_SECONDS,
        "model_calls": 0,
        "status": "running",
        "comparisons": [],
    }
    write_json(journal, state)
    deadline = time.monotonic() + WALL_SECONDS

    for candidate, mode in ORDER:
        remaining = deadline - time.monotonic() - CLEANUP_SECONDS
        if remaining <= 0:
            state["status"] = "deadline_before_dispatch"
            break
        log = output / f"candidate-{candidate}-{mode}.log"
        key = f"{output.relative_to(ROOT).as_posix()}:{candidate}:{mode}"
        container = "isac-triz-" + hashlib.sha256(key.encode()).hexdigest()[:20]
        command = _command(output, candidate, mode, container)
        row = {
            "candidate": candidate,
            "mode": mode,
            "container": container,
            "status": "reserved",
            "log": log.name,
            "command": command,
        }
        state["comparisons"].append(row)
        write_json(journal, state)
        print(f"candidate-{candidate} {mode} starting", flush=True)
        started = time.monotonic()
        row.update(_dispatch(command, log, remaining, container, deadline))
        summary = output / f"candidate-{candidate}" / mode / "summary.json"
        if summary.is_file():
            row["summary"] = summary.relative_to(output).as_posix()
        if row["status"] == "exited":
            row["status"] = (
                "recorded" if row["exit_code"] == 0 and summary.is_file() else "incomplete"
            )
        row["seconds"] = round(time.monotonic() - started, 3)
        write_json(journal, state)
        print(
            f"candidate-{candidate} {mode} {row['status']} ({row['seconds']} s)", flush=True
        )
        if row["status"] != "recorded":
            state["status"] = row["status"]
            break
    else:
        state["status"] = "finished"
    write_json(journal, state)
    return 0 if state["status"] == "finished" else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    return run(parser.parse_args().output)


if __name__ == "__main__":
    raise SystemExit(main())
