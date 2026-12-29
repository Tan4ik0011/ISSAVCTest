import hashlib
import json
from pathlib import Path

import pytest

from Backend.candidate_patch import digest
from Backend.tsvc_context import ROOT
from eval.tsvc151 import source_patch_native as native
from eval.tsvc151 import source_patch_tools as tool

SOURCE = (ROOT / "eval/tsvc151/sources/s271.cpp").read_text(encoding="utf-8")


def test_source_reference_cannot_be_supplied_by_model():
    with pytest.raises(ValueError, match="original"):
        tool.validate_request(
            {
                "claim": "x",
                "region_id": "a" * 24,
                "replacement": "a[0]=1;",
                "original": "wrong",
            },
            40,
        )


def test_explicit_inputs_are_bits_and_remain_additional_cases():
    request = tool.validate_request(
        {
            "claim": "x",
            "region_id": "a" * 24,
            "replacement": "a[0]=1;",
            "inputs": [{"n": 40, "arrays": {"a": "80000000"}}],
        },
        40,
    )
    assert request["inputs"][0]["arrays"]["a"] == "80000000"
    cases = native.probe_cases({"minimum_n": 40}, request["inputs"])
    assert len(cases) > len(request["inputs"]) + 2
    assert cases[-1]["recipe"] == request["inputs"][0]
    assert any(c["input_id"] == "joint_inactive_zero" for c in cases)
    assert all(len(c["arguments"]) == 5 for c in cases)


def test_probe_frame_applies_overrides_before_reference_candidate_copies():
    cases = native.probe_cases({"minimum_n": 40}, [])
    wrapper = (
        "int main(int argc,char**argv){ "
        "State initial=input(n,offset,seed,profile,pattern),a=initial,b=initial; }"
    )
    result = native.inject_inputs(wrapper, cases)
    assert "std::memcpy" in result
    assert result.index("source_patch_inputs(initial") < result.index(
        "State a=initial,b=initial"
    )
    assert "0x80000000u" in result
    with pytest.raises(ValueError, match="wrapper"):
        native.inject_inputs("changed frame", cases)


@pytest.mark.parametrize(
    "entry",
    [
        {"n": 41},
        {"n": 0},
        {"n": 40, "arrays": {"f": "0"}},
        {"n": 40, "arrays": {"a": [0.0] * 40}},
        {"n": 40, "offset": 8},
    ],
)
def test_explicit_input_scope_is_checked(entry):
    with pytest.raises(ValueError):
        tool.validate_request(
            {
                "claim": "x",
                "region_id": "a" * 24,
                "replacement": "a[0]=1;",
                "inputs": [entry],
            },
            40,
        )


def test_region_splice_preserves_observation_and_source_reference():
    raw = SOURCE.encode()
    start = raw.index(b"for (int i", raw.index(b"// ISAC_TSVC_KERNEL_BEGIN"))
    end = raw.index(b"\ntsvc_observed_scalar")
    region = {"start": start, "end": end, "region_id": "a" * 24}
    request = {
        "region_id": "a" * 24,
        "replacement": "for(int i=0;i<n;i++)a[i]=b[i];",
        "headers": ["immintrin.h"],
    }
    candidate = native.materialize(SOURCE, {"regions": [region]}, request)
    assert candidate.startswith("#include <immintrin.h>\n")
    assert candidate.endswith(SOURCE[end:])
    assert "tsvc_observed_scalar = 0.;" in candidate
    assert "real_t f(real_t a, real_t b)" in candidate


def test_candidate_sanitizer_failure_cannot_be_no_counterexample():
    rows = [
        {
            "valid": False,
            "error": "AddressSanitizer: heap-buffer-overflow",
            "stage": "execute",
        }
    ]
    assert native.classify(rows) == "memory_error"
    assert (
        native.classify(
            [
                {"valid": True, "cases": [{"valid": True}]},
                {"valid": True, "cases": [{"valid": True}]},
            ]
        )
        == "no_counterexample"
    )
    assert native.classify([{"valid": True}]) != "no_counterexample"


def test_source_sanitizer_failure_is_separate_from_candidate_error():
    assert (
        native.classify(
            [
                {"error": "AddressSanitizer", "runtime_error_origin": "reference"},
            ]
        )
        == "reference_input_error"
    )


def test_unchanged_function_tokens_cannot_satisfy_early_experiment(tmp_path, monkeypatch):
    monkeypatch.setattr(native, "validate_candidate", lambda *_: [])
    monkeypatch.setattr(native, "function_digest", lambda _code: "same-tokens")
    monkeypatch.setattr(
        native,
        "_engine",
        lambda: pytest.fail("Identical function reached native execution"),
    )
    result = native.run_probe(
        SOURCE,
        SOURCE + "\n// reformat only\n",
        {"minimum_n": 40},
        {"inputs": [], "claim": "same loop with another comment"},
        tmp_path,
    )
    assert result["status"] == "non_distinguishing_hypothesis"
    assert result["executed"] is False
    assert result["proof"] is False


@pytest.mark.parametrize("runtime_failure", [False, True])
def test_quick_probe_has_sanitizer_runtime_budget_and_bounded_feedback(
    tmp_path, monkeypatch, runtime_failure
):
    monkeypatch.setattr(native, "validate_candidate", lambda *_: [])
    identities = iter(("source-tokens", "candidate-tokens"))
    monkeypatch.setattr(native, "function_digest", lambda _code: next(identities))
    monkeypatch.setattr(native, "_compiler", lambda name: (name, "test-version"))
    monkeypatch.setattr(
        native,
        "prepared_wrapper",
        lambda *_args, **_kw: (
            "int main(int argc,char**argv){"
            "State initial=input(n,offset,seed,profile,pattern),a=initial,b=initial;}",
            [{"code": "source"}, {"code": "candidate"}],
        ),
    )

    class Engine:
        def _compile_and_run(self, _wrapper, config, _compiler, **kwargs):
            assert "ASan" in config.name
            assert "-fno-sanitize-recover=all" in config.flags
            assert kwargs["measure_performance"] is False
            assert kwargs["run_arguments"]
            assert all(kwargs["run_arguments"])
            if runtime_failure:
                raise native.BenchmarkStageError(
                    "sanitizer", "AddressSanitizer: candidate::s271 heap-buffer-overflow"
                )
            return {
                "valid": True,
                "cases": [
                    {"case_id": name, "valid": True} for name in kwargs["run_case_ids"]
                ],
            }

    monkeypatch.setattr(native, "_engine", Engine)
    result = native.run_probe(
        SOURCE, SOURCE, {"minimum_n": 40}, {"inputs": [], "claim": "x"}, tmp_path
    )
    assert result["status"] == ("memory_error" if runtime_failure else "no_counterexample")
    assert result["executed"] is True
    assert "cases" not in result["reports"][0]
    assert (tmp_path / "native-report-GCC.json").exists()


def test_cached_receipt_detects_modified_candidate(tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "ROOT", tmp_path)
    probe = tool.SourcePatchTools(tmp_path / "probe", SOURCE, "s271")
    folder = probe.output / "patches" / ("a" * 64)
    folder.mkdir(parents=True)
    (folder / "candidate.cpp").write_text("exact", encoding="utf-8")
    tool.seal(folder)
    (folder / "candidate.cpp").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="changed"):
        tool.verify_seal(folder)


def test_promotion_reuses_exact_candidate_without_generation_parser(tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "ROOT", tmp_path)
    probe = tool.SourcePatchTools(tmp_path / "probe", SOURCE, "s271")
    patch = {
        "candidate_sha256": digest(SOURCE),
        "status": "no_counterexample",
        "executed": True,
        "source_sha256": digest(SOURCE),
    }
    folder = tmp_path / "cached"
    folder.mkdir()
    (folder / "source.cpp").write_bytes(SOURCE.encode())
    (folder / "candidate.cpp").write_bytes(SOURCE.encode())
    tool.seal(folder)
    monkeypatch.setattr(probe, "_patch", lambda _id: (folder, patch))
    monkeypatch.setattr(tool, "implementation_hash", lambda: "impl")

    def run(output, timeout):
        assert timeout == 30
        assert not (output / "generation.json").exists()
        assert (output / "candidate.cpp").read_bytes() == (
            folder / "candidate.cpp"
        ).read_bytes()
        return {"binding": {"candidate_sha256": digest(SOURCE)}, "accepted": False}

    monkeypatch.setattr(tool.old, "native", run)
    target = tmp_path / "full"
    probe.promote("a" * 64, target, {"implementation": "impl"}, timeout=30)
    manifest = json.loads((target / "manifest.json").read_text())
    assert manifest["origin"] == "source_bound_patch"
    assert (
        manifest["candidate_sha256"]
        == hashlib.sha256((folder / "candidate.cpp").read_bytes()).hexdigest()
    )


def test_promotion_rejects_known_counterexample(tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "ROOT", tmp_path)
    probe = tool.SourcePatchTools(tmp_path / "probe", SOURCE, "s271")
    monkeypatch.setattr(
        probe,
        "_patch",
        lambda _id: (Path("unused"), {"status": "counterexample", "executed": True}),
    )
    with pytest.raises(ValueError, match="no_counterexample"):
        probe.promote("a" * 64, tmp_path / "full", {"implementation": "x"})
