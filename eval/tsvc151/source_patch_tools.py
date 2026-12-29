"""Source-bound TSVC experiments and exact promotion through the isolated runner."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.candidate_patch import HEADERS, digest
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT, source_case
from eval.tsvc151 import experiment_agent as old

ARRAYS = ("a", "b", "c", "d", "e", "x")


def identity(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def file_sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def helper_hashes():
    return {
        name: file_sha(Path(__file__).with_name(name))
        for name in ("source_patch_tools.py", "source_patch_native.py")
    }


def validate_request(request, minimum_n):
    if not isinstance(request, dict) or not {
        "claim",
        "region_id",
        "replacement",
    } <= request.keys() <= {"claim", "region_id", "replacement", "headers", "inputs"}:
        raise ValueError(
            "Expected claim,region_id,replacement, optional headers/inputs; "
            "original is never supplied by the model"
        )
    if (
        not isinstance(request["claim"], str)
        or not 1 <= len(request["claim"].strip()) <= 1600
    ):
        raise ValueError("State a concrete claim in 1..1600 characters")
    if not isinstance(request["region_id"], str) or not re.fullmatch(
        r"[0-9a-f]{24}", request["region_id"]
    ):
        raise ValueError("Use a supplied source region_id")
    replacement = request["replacement"]
    if not isinstance(replacement, str) or not 1 <= len(replacement.strip()) <= 16000:
        raise ValueError("Replacement must contain 1..16000 characters")
    if any(v in replacement for v in ("#", "%:", "\\")):
        raise ValueError(
            "No directives or escapes in replacement; specify approved headers separately"
        )
    headers = request.get("headers", [])
    if not isinstance(headers, list) or any(
        not isinstance(h, str) or h not in HEADERS for h in headers
    ):
        raise ValueError("Unsupported candidate headers")
    inputs = request.get("inputs", [])
    if not isinstance(inputs, list) or len(inputs) > 4:
        raise ValueError("At most four explicit input states")
    normalized = []
    cells = 0
    for entry in inputs:
        if not isinstance(entry, dict) or not {"n"} <= entry.keys() <= {
            "n",
            "offset",
            "seed",
            "profile",
            "index_pattern",
            "arrays",
        }:
            raise ValueError(
                "Explicit inputs require n and optional "
                "offset,seed,profile,index_pattern,arrays"
            )
        n = entry["n"]
        if type(n) is not int or n % 40 or not minimum_n <= n <= 32000:
            raise ValueError("Explicit n must satisfy the pinned TSVC size contract")
        state = {
            "n": n,
            "offset": entry.get("offset", 0),
            "seed": entry.get("seed", 17),
            "profile": entry.get("profile", 0),
            "index_pattern": entry.get("index_pattern", 0),
            "arrays": {},
        }
        for name, lower, upper in (
            ("offset", 0, 7),
            ("seed", 0, 2**32 - 1),
            ("profile", 0, 49),
            ("index_pattern", 0, 4),
        ):
            if type(state[name]) is not int or not lower <= state[name] <= upper:
                raise ValueError("Invalid explicit input " + name)
        arrays = entry.get("arrays", {})
        if not isinstance(arrays, dict) or set(arrays) - set(ARRAYS):
            raise ValueError("Only actual TSVC 1D buffers a,b,c,d,e,x can be overridden")
        for name, value in arrays.items():
            values = [value] if isinstance(value, str) else value
            if (
                not isinstance(values, list)
                or len(values) not in (1, n)
                or (len(values) == 1 and not isinstance(value, str))
            ):
                raise ValueError(
                    "Array override must be one hex fill or exactly n hex values"
                )
            if any(
                not isinstance(v, str) or not re.fullmatch(r"(?:0[xX])?[0-9a-fA-F]{1,8}", v)
                for v in values
            ):
                raise ValueError("Float32 input values are hexadecimal bit representations")
            bits = [v.lower().removeprefix("0x").zfill(8) for v in values]
            state["arrays"][name] = bits[0] if isinstance(value, str) else bits
            cells += len(bits)
        normalized.append(state)
    if cells > 200000:
        raise ValueError("Explicit input representation too large")
    return {**request, "headers": list(dict.fromkeys(headers)), "inputs": normalized}


def seal(folder):
    files = {
        p.name: file_sha(p)
        for p in folder.iterdir()
        if p.is_file() and p.name not in {"receipt.json", "runner.log"}
    }
    write_json(folder / "receipt.json", files)


def verify_seal(folder):
    receipt = read(folder / "receipt.json")
    for name, expected in receipt.items():
        if (
            Path(name).name != name
            or not (folder / name).is_file()
            or file_sha(folder / name) != expected
        ):
            raise ValueError("Source-patch evidence missing or changed: " + name)


class SourcePatchTools:
    def __init__(self, output, source, case_id, timeout=180):
        self.output = Path(output).resolve()
        self.output.relative_to(ROOT.resolve())
        self.source = source
        self.case = source_case(source)
        if not self.case or self.case["id"] != case_id:
            raise ValueError("Use the unchanged pinned source for this case")
        if timeout < 1:
            raise ValueError("No native experiment time remains")
        self.timeout = min(float(timeout), 240)
        self.binding = {
            "source_sha256": digest(source),
            "case_id": case_id,
            "helpers": helper_hashes(),
            "implementation": implementation_hash(),
        }

    def _run(self, folder, request):
        folder.mkdir(parents=True)
        (folder / "source.cpp").write_bytes(self.source.encode())
        write_json(folder / "request.json", request)
        write_json(folder / "reserved.json", self.binding)
        relative = folder.relative_to(ROOT.resolve()).as_posix()
        container = "isac-source-patch-" + identity(str(folder))[:20]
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
            "eval.tsvc151.source_patch_native",
            "--output",
            "/app/" + relative,
        ]
        try:
            with (folder / "runner.log").open("w", encoding="utf-8") as stream:
                subprocess.run(
                    args,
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
        if (
            result.get("request_sha256") != identity(request)
            or result.get("binding") != self.binding
        ):
            raise ValueError("Native source-patch result binding differs")
        seal(folder)
        return result

    def _cached(self, folder, request):
        if not folder.exists():
            return self._run(folder, request)
        if not (folder / "receipt.json").is_file():
            raise ValueError(
                "Incomplete source-patch dispatch; inspect evidence before retry"
            )
        verify_seal(folder)
        result = read(folder / "result.json")
        if (
            read(folder / "request.json") != request
            or result.get("binding") != self.binding
        ):
            raise ValueError("Existing source-patch evidence binding changed")
        return result

    def describe(self):
        request = {"action": "describe", "binding": self.binding}
        return self._cached(self.output / "description", request)

    def hypothesis(self, request):
        request = validate_request(request, self.case["minimum_n"])
        description = self.describe()
        if not any(r["region_id"] == request["region_id"] for r in description["regions"]):
            raise ValueError("Unknown source-bound region_id")
        payload = {"action": "hypothesis", "binding": self.binding, "patch": request}
        patch_id = identity(payload)
        result = self._cached(self.output / "patches" / patch_id, payload)
        return {
            **result,
            "patch_id": patch_id,
            "artifact_directory": str(self.output / "patches" / patch_id),
        }

    def _patch(self, patch_id):
        if not isinstance(patch_id, str) or not re.fullmatch(r"[0-9a-f]{64}", patch_id):
            raise ValueError("Use an existing patch_id")
        folder = self.output / "patches" / patch_id
        verify_seal(folder)
        request, result = read(folder / "request.json"), read(folder / "result.json")
        if (
            identity(request) != patch_id
            or request.get("binding") != self.binding
            or result.get("binding") != self.binding
        ):
            raise ValueError("Patch identity or implementation changed")
        if file_sha(folder / "candidate.cpp") != result.get("candidate_sha256") or file_sha(
            folder / "source.cpp"
        ) != digest(self.source):
            raise ValueError("Patch source or candidate bytes changed")
        return folder, result

    def promote(self, patch_id, output, protocol, timeout=1200):
        folder, result = self._patch(patch_id)
        if (
            result.get("status") != "no_counterexample"
            or result.get("executed") is not True
        ):
            raise ValueError("Only executed no_counterexample patches can be promoted")
        if protocol.get("implementation") != implementation_hash():
            raise ValueError("Verifier implementation differs from protocol")
        output = Path(output).resolve()
        output.relative_to(ROOT.resolve())
        if output.exists():
            raise ValueError(
                "Promotion output already exists; never silently repeat dispatch"
            )
        output.mkdir(parents=True)
        for name in ("source.cpp", "candidate.cpp"):
            (output / name).write_bytes((folder / name).read_bytes())
        write_json(
            output / "manifest.json",
            {
                "source_sha256": digest(self.source),
                "candidate_sha256": result["candidate_sha256"],
                "implementation_sha256": protocol["implementation"],
                "mode": "strict",
                "origin": "source_bound_patch",
                "patch_id": patch_id,
                "hypothesis_receipt_sha256": file_sha(folder / "receipt.json"),
            },
        )
        native = old.native(output, timeout=timeout)
        if (
            native.get("binding", {}).get("candidate_sha256") != result["candidate_sha256"]
            or file_sha(output / "candidate.cpp") != result["candidate_sha256"]
        ):
            raise ValueError("Full candidate differs from the executed patch")
        return {**native, "patch_id": patch_id, "exact_probe_candidate_reused": True}
