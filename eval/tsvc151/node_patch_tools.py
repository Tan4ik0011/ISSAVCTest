"""Sealed isolated node metadata alongside unchanged repair hypothesis tools."""

from __future__ import annotations

import subprocess
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT
from eval.tsvc151.node_edits import build_catalog, catalog_binding
from eval.tsvc151.repair_patch_tools import RepairPatchTools
from eval.tsvc151.repair_patch_tools import helper_hashes as repair_hashes
from eval.tsvc151.source_patch_tools import (
    digest,
    file_sha,
    identity,
    read,
    seal,
    verify_seal,
)


def helper_hashes():
    return {
        **repair_hashes(),
        **{
            name: file_sha(Path(__file__).with_name(name))
            for name in ("node_edits.py", "node_patch_tools.py", "node_patch_native.py")
        },
    }


def node_binding(source, case_id, current):
    """Keep node metadata separate from frozen repair patch identity."""
    return {
        "source_sha256": digest(source),
        "case_id": case_id,
        "current": catalog_binding(current),
        "helpers": helper_hashes(),
        "implementation": implementation_hash(),
    }


class NodePatchTools(RepairPatchTools):
    """Add metadata commands without changing inherited patch bytes or bindings."""

    def _verified_current(self, current):
        binding = catalog_binding(current)
        saved = self.get_patch(binding["patch_id"])
        if (
            saved["candidate_sha256"] != binding["candidate_sha256"]
            or saved["request"] != current["request"]
        ):
            raise ValueError("Current node proposal differs from the sealed saved patch")
        return saved

    def _node_run(self, folder, request):
        folder.mkdir(parents=True)
        (folder / "source.cpp").write_bytes(self.source.encode())
        current_folder = self.output / "patches" / request["current"]["patch_id"]
        (folder / "candidate.cpp").write_bytes(
            (current_folder / "candidate.cpp").read_bytes()
        )
        write_json(folder / "request.json", request)
        write_json(folder / "reserved.json", request["binding"])
        relative = folder.relative_to(ROOT.resolve()).as_posix()
        container = "isac-node-patch-" + identity(str(folder))[:20]
        command = [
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
            command += ["-v", f"{ROOT.as_posix()}/{name}:/app/{name}:ro"]
        command += [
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
            "eval.tsvc151.node_patch_native",
            "--output",
            "/app/" + relative,
        ]
        try:
            with (folder / "runner.log").open("w", encoding="utf-8") as stream:
                subprocess.run(
                    command,
                    cwd=ROOT,
                    stdout=stream,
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
        self._check_result(result, request)
        seal(folder)
        return result

    @staticmethod
    def _check_result(result, request):
        if result.get("binding") != request["binding"] or result.get(
            "request_sha256"
        ) != identity(request):
            raise ValueError("Node metadata result source/current/helper binding differs")
        if (
            result.get("compiler_invocations") != 0
            or result.get("runtime_invocations") != 0
            or result.get("compilation_attempted") is not False
        ):
            raise ValueError(
                "Node metadata unexpectedly reports compiler/runtime execution"
            )

    def _node_cached(self, request):
        folder = self.output / "nodes" / identity(request)
        cached = folder.exists()
        if cached:
            if not (folder / "receipt.json").is_file():
                raise ValueError("Incomplete node metadata dispatch; audit before retry")
            verify_seal(folder)
            if read(folder / "request.json") != request:
                raise ValueError("Saved node metadata request differs")
            result = read(folder / "result.json")
            self._check_result(result, request)
        else:
            result = self._node_run(folder, request)
        return {
            **result,
            "artifact_directory": str(folder),
            "cached_native_result": cached,
            "ast_work_performed": not cached,
            "compiler_work_performed": False,
            "native_ast_parse_invocations": result["ast_parse_invocations"],
            "ast_parse_invocations": 0 if cached else result["ast_parse_invocations"],
        }

    def describe_nodes(self, current):
        current = self._verified_current(current)
        payload = {
            "action": "describe_nodes",
            "current": current,
            "binding": node_binding(self.source, self.case["id"], current),
        }
        result = self._node_cached(payload)
        # Host validation checks exact bytes/bindings, never C++ syntax.
        canonical = build_catalog(current, result["targets"])
        if any(result.get(key) != canonical[key] for key in canonical):
            raise ValueError("Native node catalog differs from current saved bytes")
        return result

    def validate_nodes(self, current, catalog, action):
        current = self._verified_current(current)
        canonical = build_catalog(current, catalog["targets"])
        if any(catalog.get(key) != canonical[key] for key in canonical):
            raise ValueError("Node catalog current binding differs")
        payload = {
            "action": "validate_nodes",
            "current": current,
            "catalog": canonical,
            "edit_action": action,
            "binding": node_binding(self.source, self.case["id"], current),
        }
        return self._node_cached(payload)
