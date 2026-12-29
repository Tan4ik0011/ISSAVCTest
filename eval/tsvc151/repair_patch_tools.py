"""New repair protocol adapter; frozen source-frame tools are not modified."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.tsvc_context import ROOT
from eval.tsvc151.source_patch_tools import (
    SourcePatchTools,
    file_sha,
    identity,
    read,
    seal,
    validate_request,
)


def helper_hashes():
    return {
        name: file_sha(Path(__file__).with_name(name))
        for name in (
            "repair_patch_tools.py",
            "repair_patch_native.py",
            "source_patch_tools.py",
            "source_patch_native.py",
        )
    }


class RepairPatchTools(SourcePatchTools):
    def __init__(self, output, source, case_id, timeout=180):
        super().__init__(output, source, case_id, timeout)
        self.binding["helpers"] = helper_hashes()

    def _run(self, folder, request):
        folder.mkdir(parents=True)
        (folder / "source.cpp").write_bytes(self.source.encode())
        write_json(folder / "request.json", request)
        write_json(folder / "reserved.json", self.binding)
        relative = folder.relative_to(ROOT.resolve()).as_posix()
        container = "isac-repair-patch-" + identity(str(folder))[:20]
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
        for name in ("Backend", "eval", "work"):
            args += ["-v", f"{ROOT.as_posix()}/{name}:/app/{name}:ro"]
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
            "eval.tsvc151.repair_patch_native",
            "--output",
            "/app/" + relative,
        ]
        try:
            with (folder / "runner.log").open("w", encoding="utf-8") as log:
                subprocess.run(
                    args,
                    cwd=ROOT,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=self.timeout,
                    check=True,
                )
        except subprocess.TimeoutExpired:
            subprocess.run(
                ["docker", "rm", "-f", container],
                capture_output=True,
                timeout=15,
                check=False,
            )
            raise
        result = read(folder / "result.json")
        if result.get("binding") != self.binding or result.get(
            "request_sha256"
        ) != identity(request):
            raise ValueError("Repair result binding differs")
        seal(folder)
        return result

    def hypothesis(self, request):
        normalized = validate_request(request, self.case["minimum_n"])
        payload = {"action": "hypothesis", "binding": self.binding, "patch": normalized}
        existed = (self.output / "patches" / identity(payload)).exists()
        result = super().hypothesis(request)
        return {
            **result,
            "compiler_work_performed": not existed,
            "cached_native_result": existed,
        }

    def get_patch(self, patch_id):
        if not isinstance(patch_id, str) or not re.fullmatch(r"[0-9a-f]{64}", patch_id):
            raise ValueError("Use a saved patch identifier")
        if not (self.output / "patches" / patch_id / "receipt.json").is_file():
            raise ValueError("Unknown or incomplete patch_id; do not retry dispatch")
        folder, result = self._patch(patch_id)
        return {
            "patch_id": patch_id,
            "request": read(folder / "request.json")["patch"],
            "candidate_sha256": result["candidate_sha256"],
        }

    def get_result(self, patch_id):
        _, result = self._patch(patch_id)
        return result

    def assess_input(self, patch_id, recipe):
        folder, _ = self._patch(patch_id)
        if not (folder / "input-cases.json").is_file():
            return {"passed_both": False, "status": "not_executed"}
        cases = read(folder / "input-cases.json")
        target = next((c for c in cases if c["recipe"] == recipe), None)
        if target is None:
            return {"passed_both": False, "status": "not_in_suite"}
        outcomes = []
        for name in ("GCC", "Clang"):
            path = folder / f"native-report-{name}.json"
            report = read(path) if path.is_file() else {}
            events = [
                e
                for e in report.get("process_events", [])
                if e["kind"] == "runtime" and e["arguments"] == target["arguments"]
            ]
            event = next(iter(events), {})
            outcomes.append(
                {
                    "compiler": name,
                    "ran": bool(events),
                    "passed": event.get("numerical_passed") is True,
                    "returncode": event.get("returncode"),
                }
            )
        passed = all(o["ran"] and o["passed"] for o in outcomes)
        return {
            "passed_both": passed,
            "status": "passed" if passed else "failed_or_not_executed",
            "input_recipe": recipe,
            "outcomes": outcomes,
        }
