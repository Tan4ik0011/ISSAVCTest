import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from Backend.candidate_patch import PatchRejected, digest
from eval.tsvc151 import flat_generator_analysis as tool
from eval.tsvc151.source_patch_tools import read

ORIGINAL = (
    Path(__file__).resolve().parents[1] / "eval/tsvc151/sources/s421.cpp"
).read_text(encoding="utf-8")
NORMALIZED = ORIGINAL.replace("xx = flat_2d_array;", "xx = flat_2d_array; // форма\n")


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "ROOT", tmp_path)
    monkeypatch.setattr(tool, "helper_hashes", lambda: {"collector": "fixed"})
    monkeypatch.setattr(tool, "implementation_hash", lambda: "fixed-verifier")
    folder = tmp_path / "analysis"
    invocations = []
    analyzed = []

    def analyze(original, normalized, *, provider):
        analyzed.append((original, normalized, provider))
        return {
            "source_sha256": digest(original),
            "normalized_sha256": digest(normalized),
            "reference": "original_only",
            "supported": True,
            "proposals": [],
            "verification_required": True,
            "proof": False,
        }

    def dispatch(args, **kwargs):
        invocations.append((args, kwargs))
        tool.native(folder)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(tool, "analyze", analyze)
    monkeypatch.setattr(tool.subprocess, "run", dispatch)
    return folder, invocations, analyzed


def test_isolated_ast_only_dispatch_and_exact_bound_cache(isolated):
    folder, invocations, analyzed = isolated
    result = tool.collect(folder, ORIGINAL, NORMALIZED, timeout=17)
    assert result["supported"] and result["status"] == "analyzed"
    assert result["proof"] is False
    assert result["binding"]["helpers"] == {"collector": "fixed"}
    assert analyzed == [(ORIGINAL, NORMALIZED, tool.generator.propose)]
    assert len(invocations) == 1
    args, kwargs = invocations[0]
    assert kwargs["timeout"] == 17
    assert kwargs["check"] is True
    assert args[args.index("--entrypoint") + 1] == "python"
    assert "LLM_ENABLED=0" in args and "PYTHONPATH=/app" in args
    assert "eval.tsvc151.flat_generator_analysis" in args
    assert all(f"/app/{name}:ro" in " ".join(args) for name in ("Backend", "eval", "work"))
    assert sum(arg.endswith(":rw") for arg in args) == 1
    assert (folder / "source.cpp").read_bytes() == ORIGINAL.encode()
    assert (folder / "normalized.cpp").read_bytes() == NORMALIZED.encode()
    assert tool.collect(folder, ORIGINAL, NORMALIZED, timeout=1) == result
    assert len(invocations) == 1


@pytest.mark.parametrize("name", (*tool.SEALED_FILES, "receipt.json"))
def test_rejects_changed_inputs_and_cached_receipt(isolated, name):
    folder, invocations, _ = isolated
    tool.collect(folder, ORIGINAL, NORMALIZED)
    path = folder / name
    path.write_bytes(path.read_bytes() + b" ")
    if name == "receipt.json":
        # Whitespace in a receipt is irrelevant; changing a recorded digest is not.
        from Backend.atomic_json import write_json

        receipt = read(path)
        receipt["source.cpp"] = "0" * 64
        write_json(path, receipt)
    with pytest.raises(ValueError):
        tool.collect(folder, ORIGINAL, NORMALIZED)
    assert len(invocations) == 1


def test_rejects_changed_helper_or_requested_candidate(isolated, monkeypatch):
    folder, invocations, _ = isolated
    tool.collect(folder, ORIGINAL, NORMALIZED)
    with pytest.raises(ValueError, match="binding"):
        tool.collect(folder, ORIGINAL, NORMALIZED + "\n")
    monkeypatch.setattr(tool, "helper_hashes", lambda: {"collector": "changed"})
    with pytest.raises(ValueError, match="binding"):
        tool.collect(folder, ORIGINAL, NORMALIZED)
    assert len(invocations) == 1


def test_policy_rejection_is_explicit_and_does_not_relax_validation(isolated, monkeypatch):
    folder, invocations, _ = isolated

    def rejected(*_args, **_kwargs):
        raise PatchRejected("Unknown intrinsic call remains rejected")

    monkeypatch.setattr(tool, "analyze", rejected)
    result = tool.collect(folder, ORIGINAL, NORMALIZED)
    assert result["status"] == "bridge_policy_rejected"
    assert result["supported"] is False and result["proposals"] == []
    assert "Unknown intrinsic" in result["unsupported_reason"]
    assert result["verification_required"] and not result["proof"]
    assert tool.collect(folder, ORIGINAL, NORMALIZED) == result
    assert len(invocations) == 1


def test_unknown_dispatch_failure_is_reserved_and_never_retried(isolated, monkeypatch):
    folder, _, _ = isolated
    calls = []

    def failed(args, **_kwargs):
        calls.append(args)
        assert (folder / "reserved.json").is_file()
        assert (folder / "request.json").is_file()
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(tool.subprocess, "run", failed)
    with pytest.raises(subprocess.CalledProcessError):
        tool.collect(folder, ORIGINAL, NORMALIZED)
    with pytest.raises(ValueError, match="Incomplete"):
        tool.collect(folder, ORIGINAL, NORMALIZED)
    assert len(calls) == 1


def test_timeout_cleans_fixed_container_but_never_automatically_redispatches(
    isolated, monkeypatch
):
    folder, _, _ = isolated
    calls = []

    def expired(args, **kwargs):
        calls.append((args, kwargs))
        if args[:3] == ["docker", "rm", "-f"]:
            return SimpleNamespace(returncode=0)
        raise subprocess.TimeoutExpired(args, kwargs["timeout"])

    monkeypatch.setattr(tool.subprocess, "run", expired)
    with pytest.raises(subprocess.TimeoutExpired):
        tool.collect(folder, ORIGINAL, NORMALIZED, timeout=0.5)
    assert len(calls) == 2
    container = calls[0][0][calls[0][0].index("--name") + 1]
    assert calls[1][0] == ["docker", "rm", "-f", container]
    with pytest.raises(ValueError, match="Incomplete"):
        tool.collect(folder, ORIGINAL, NORMALIZED)
    assert len(calls) == 2


def test_unexpected_ast_error_is_not_disguised_as_normal_unsupported(isolated, monkeypatch):
    folder, invocations, _ = isolated

    def broken(*_args, **_kwargs):
        raise RuntimeError("Unexpected analysis infrastructure error")

    monkeypatch.setattr(tool, "analyze", broken)
    with pytest.raises(RuntimeError):
        tool.collect(folder, ORIGINAL, NORMALIZED)
    with pytest.raises(ValueError, match="Incomplete"):
        tool.collect(folder, ORIGINAL, NORMALIZED)
    assert len(invocations) == 1


def test_workspace_pinned_source_and_context_checks_precede_dispatch(isolated):
    folder, invocations, _ = isolated
    with pytest.raises(ValueError):
        tool.collect(folder.parent.parent / "outside", ORIGINAL, NORMALIZED)
    with pytest.raises(ValueError):
        tool.collect(folder, NORMALIZED, NORMALIZED)
    with pytest.raises(ValueError):
        tool.collect(folder, ORIGINAL, "float changed(int n) {return 0;}")
    assert invocations == []


@pytest.mark.parametrize("timeout", [0, -1, 181, True, float("nan"), float("inf")])
def test_invalid_timeout_cannot_dispatch(isolated, timeout):
    folder, invocations, _ = isolated
    with pytest.raises(ValueError, match="timeout"):
        tool.collect(folder, ORIGINAL, NORMALIZED, timeout=timeout)
    assert invocations == []
