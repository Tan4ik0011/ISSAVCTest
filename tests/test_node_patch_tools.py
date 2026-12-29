"""The host adapter seals metadata and keeps the frozen patch identity intact."""

from __future__ import annotations

import subprocess

import pytest

from Backend.atomic_json import write_json
from Backend.tsvc_context import ROOT
from eval.tsvc151 import node_patch_tools as tool
from eval.tsvc151 import source_patch_tools as source_tool
from eval.tsvc151.node_edits import build_catalog
from eval.tsvc151.node_patch_native import metadata_metrics
from eval.tsvc151.repair_patch_tools import RepairPatchTools

SOURCE = (ROOT / "eval/tsvc151/sources/s271.cpp").read_text(encoding="utf-8")


@pytest.fixture
def adapter(tmp_path, monkeypatch):
    monkeypatch.setattr(source_tool, "ROOT", tmp_path)
    monkeypatch.setattr(tool, "ROOT", tmp_path)
    probe = tool.NodePatchTools(tmp_path / "probe", SOURCE, "s271")
    current = {
        "patch_id": "a" * 64,
        "candidate_sha256": "b" * 64,
        "request": {
            "claim": "x",
            "region_id": "c" * 24,
            "headers": [],
            "inputs": [],
            "replacement": "j=0; j+=1;",
        },
    }
    monkeypatch.setattr(probe, "get_patch", lambda _identifier: current)
    return probe, current


def fake_metadata(probe, monkeypatch):
    calls = []

    def run(folder, request):
        calls.append(request)
        folder.mkdir(parents=True)
        result = {
            **build_catalog(
                request["current"],
                [
                    {
                        "kind": "statement",
                        "start_byte": 0,
                        "end_byte": 4,
                        "code": "j=0;",
                        "selection_basis": "clang_ast",
                        "cursor_kind": "BINARY_OPERATOR",
                    }
                ],
            ),
            **metadata_metrics(2),
            "binding": request["binding"],
            "request_sha256": tool.identity(request),
            "status": "nodes_described",
        }
        write_json(folder / "request.json", request)
        write_json(folder / "result.json", result)
        tool.seal(folder)
        return result

    monkeypatch.setattr(probe, "_node_run", run)
    return calls


def test_node_helpers_do_not_change_frozen_repair_binding(adapter):
    probe, current = adapter
    baseline = RepairPatchTools(probe.output, SOURCE, "s271")
    assert probe.binding == baseline.binding
    binding = tool.node_binding(SOURCE, "s271", current)
    assert set(binding["helpers"]) > set(probe.binding["helpers"])
    assert binding["current"]["patch_id"] == current["patch_id"]


def test_cached_metadata_charges_no_compiler_runtime_or_reparse(adapter, monkeypatch):
    probe, current = adapter
    calls = fake_metadata(probe, monkeypatch)
    first = probe.describe_nodes(current)
    cached = probe.describe_nodes(current)
    assert len(calls) == 1
    assert first["ast_parse_invocations"] == 2
    assert cached["ast_parse_invocations"] == 0
    assert cached["native_ast_parse_invocations"] == 2
    assert cached["cached_native_result"] is True
    assert not cached["compiler_work_performed"]
    assert cached["compiler_invocations"] == cached["runtime_invocations"] == 0


def test_metadata_receipt_rejects_tampering(adapter, monkeypatch):
    probe, current = adapter
    fake_metadata(probe, monkeypatch)
    result = probe.describe_nodes(current)
    (tool.Path(result["artifact_directory"]) / "result.json").write_text(
        "{}", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="changed"):
        probe.describe_nodes(current)


def test_incomplete_metadata_is_not_silently_dispatched_again(adapter):
    probe, current = adapter
    payload = {
        "action": "describe_nodes",
        "current": current,
        "binding": tool.node_binding(SOURCE, "s271", current),
    }
    (probe.output / "nodes" / tool.identity(payload)).mkdir(parents=True)
    with pytest.raises(ValueError, match="Incomplete"):
        probe.describe_nodes(current)


def test_changed_saved_current_is_rejected_before_dispatch(adapter):
    probe, current = adapter
    changed = {**current, "candidate_sha256": "0" * 64}
    with pytest.raises(ValueError, match="sealed saved patch"):
        probe.describe_nodes(changed)


def test_metadata_result_rejects_candidate_compilation(adapter, monkeypatch):
    probe, current = adapter
    fake_metadata(probe, monkeypatch)
    result = probe.describe_nodes(current)
    request = tool.read(tool.Path(result["artifact_directory"]) / "request.json")
    result["compiler_invocations"] = 1
    with pytest.raises(ValueError, match="compiler/runtime"):
        probe._check_result(result, request)


@pytest.mark.parametrize("field", ["binding", "request_sha256"])
def test_native_result_requires_exact_request_and_helper_identity(
    adapter, monkeypatch, field
):
    probe, current = adapter
    fake_metadata(probe, monkeypatch)
    result = probe.describe_nodes(current)
    request = tool.read(tool.Path(result["artifact_directory"]) / "request.json")
    result[field] = "changed"
    with pytest.raises(ValueError, match="binding differs"):
        probe._check_result(result, request)


def test_metadata_dispatch_uses_existing_isolation_and_timeout_cleanup(
    adapter, monkeypatch
):
    probe, current = adapter
    folder = probe.output / "nodes" / "dispatch"
    patch_folder = probe.output / "patches" / current["patch_id"]
    patch_folder.mkdir(parents=True)
    (patch_folder / "candidate.cpp").write_text("saved", encoding="utf-8")
    request = {
        "action": "describe_nodes",
        "current": current,
        "binding": tool.node_binding(SOURCE, "s271", current),
    }
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        if command[:3] == ["docker", "compose", "run"]:
            assert "benchmark-runner" in command
            assert "eval.tsvc151.node_patch_native" in command
            assert "LLM_ENABLED=0" in command
            assert "--no-deps" in command and "--pull" in command
            assert kwargs["check"] is True
            raise subprocess.TimeoutExpired(command, probe.timeout)
        return None

    monkeypatch.setattr(tool.subprocess, "run", run)
    with pytest.raises(subprocess.TimeoutExpired):
        probe._node_run(folder, request)
    assert calls[1][0][:3] == ["docker", "rm", "-f"]
    assert not (folder / "receipt.json").exists()
