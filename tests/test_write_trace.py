import json
import re

import pytest

from eval.tsvc151 import write_trace_native as native
from eval.tsvc151 import write_trace_tools as tools


def test_scalar_write_preserves_single_statement_control_flow_and_index_once():
    source = "float f(int n,float*a){for(int i=0;i<n;++i)if(i)a[i+1]=0;return 0;}"
    code, sites = native.instrument_source(source, "SOURCE")
    executable = re.sub(r'"(?:\\.|[^"\\])*"', '""', code)
    assert executable.count("i+1") == 1
    assert "if(i){" in code
    assert len(sites) == 1 and sites[0]["statement"] == "a[i+1]=0;"
    assert "&a[" not in code


@pytest.mark.parametrize("index", ["i++", "i=0", "a[i]", "next()"])
def test_side_effecting_or_memory_index_is_rejected(index):
    source = f"float f(int n,float*a){{for(int i=0;i<n;++i)a[{index}]=0;return 0;}}"
    with pytest.raises(ValueError, match="index"):
        native.instrument_source(source, "SOURCE")


def test_native_event_parser_keeps_indices_as_strings_and_value_parser_separate():
    event = {
        "kind": "write_index",
        "side": "CANDIDATE",
        "line": 2,
        "statement": "store",
        "base": "a",
        "index_expression": "j",
        "element_offset": "-1",
        "lanes": "8",
        "index_values": {"i": "0", "j": "-1"},
    }
    assert native.parse_events(native.MARKER + json.dumps(event)) == [event]
    with pytest.raises(ValueError):
        native.parse_events(native.MARKER + json.dumps(event | {"element_offset": -1}))


def test_failure_signature_requires_action_width_allocation_and_offset():
    raw = (
        "ERROR: AddressSanitizer: heap-buffer-overflow on address 0x123\n"
        "WRITE of size 32 at 0x123 thread T0\n"
        "0x123 is located 4 bytes to the left of 160-byte region [0x127,0x200)\n"
    )
    signature = native.sanitizer_signature(raw)
    assert signature == {
        "sanitizer": "AddressSanitizer",
        "kind": "heap-buffer-overflow",
        "action": "WRITE",
        "access_bytes": "32",
        "allocation_bytes": "160",
        "offset_bytes": "4",
        "offset_direction": "left",
    }
    assert (
        native.sanitizer_signature(raw.replace("160-byte region", "unknown region")) is None
    )
    assert native.sanitizer_signature(raw.replace("WRITE", "READ")) != signature


@pytest.mark.parametrize("value", ["i++", "i=1", "side_effect()"])
def test_rhs_side_effects_rejected_before_moving_index_evaluation(value):
    source = (
        "float f(int n,float*a){float side_effect();"
        f"for(int i=0;i<n;++i)a[i]={value};return 0;}}"
    )
    with pytest.raises(ValueError, match="side-effect-free stored value"):
        native.instrument_source(source, "SOURCE")


def _reports():
    signature = {
        "sanitizer": "AddressSanitizer",
        "kind": "heap-buffer-overflow",
        "action": "WRITE",
        "access_bytes": "32",
        "allocation_bytes": "160",
        "offset_bytes": "4",
        "offset_direction": "left",
    }
    result = []
    for compiler in ("GCC", "Clang"):
        for pair, side in (
            ("baseline", None),
            ("source_fidelity", "SOURCE"),
            ("candidate_fidelity", "CANDIDATE"),
        ):
            event = {
                "kind": "write_index",
                "side": side,
                "line": 4,
                "statement": "a[j]=value;",
                "base": "a",
                "index_expression": "j",
                "element_offset": "0" if side == "SOURCE" else "-1",
                "index_values": {"i": "0", "j": "0" if side == "SOURCE" else "-1"},
                "lanes": "1" if side == "SOURCE" else "8",
            }
            result.append(
                {
                    "compiler": compiler,
                    "pair": pair,
                    "compiled": True,
                    "valid": pair == "source_fidelity",
                    "stage": "sanitizer",
                    "sanitizer_signature": None
                    if pair == "source_fidelity"
                    else dict(signature),
                    "replay": {"version": "input_snapshot_v1"},
                    "trace_sites": [event | {"start_offset": 10, "end_offset": 20}]
                    if side
                    else [],
                    "events": [event] if side else [],
                    "compiler_invocations": 3,
                    "runtime_invocations": 1,
                }
            )
    return result


def test_actual_sanitizer_stage_can_match_raw_and_instrumented_failure():
    result = native.summarize(_reports(), {"n": 40})
    assert result["status"] == "traced"
    assert result["compiler_invocations"] == 18
    assert result["runtime_invocations"] == 6
    assert result["feedback"]["candidate"]["first_write"]["element_offset"] == "-1"
    assert result["feedback"]["source"]["first_write"]["index_values"]["j"] == "0"
    assert all(
        row["candidate_mode"] == "matching_asan_failure"
        for row in result["fidelity"].values()
    )


@pytest.mark.parametrize(
    "field",
    [
        "kind",
        "action",
        "access_bytes",
        "allocation_bytes",
        "offset_bytes",
        "offset_direction",
    ],
)
def test_any_asan_geometry_difference_suppresses_feedback(field):
    rows = _reports()
    rows[-1]["sanitizer_signature"][field] = "different"
    result = native.summarize(rows, {"n": 40})
    assert result["status"] == "fidelity_failed" and result["feedback"] is None


@pytest.mark.parametrize(
    "mutation", ["missing_event", "wrong_site", "missing_replay", "parse_error"]
)
def test_missing_or_unbound_observations_suppress_feedback(mutation):
    rows = _reports()
    if mutation == "missing_event":
        rows[-1]["events"] = []
    elif mutation == "wrong_site":
        rows[-1]["events"][0]["line"] = 99
    elif mutation == "missing_replay":
        rows[0]["replay"] = None
    else:
        rows[-1]["trace_parse_error"] = "malformed event"
    result = native.summarize(rows, {"n": 40})
    assert result["status"] == "trace_failed" and result["feedback"] is None


def test_isolated_adapter_caches_sealed_results_and_detects_content_tampering(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(tools, "ROOT", tmp_path)
    monkeypatch.setattr(tools, "source_case", lambda _: {"id": "s124", "minimum_n": 40})
    commands = []

    def dispatch(command, **_kwargs):
        commands.append(command)
        folder = next((tmp_path / "trace").iterdir())
        request = tools.read(folder / "request.json")
        tools.write_json(
            folder / "result.json",
            {
                "status": "traced",
                "binding": request["binding"],
                "request_sha256": tools.identity(request),
                "compiler_invocations": 18,
            },
        )

    monkeypatch.setattr(tools.subprocess, "run", dispatch)
    adapter = tools.WriteTraceTools(tmp_path / "trace", "SOURCE", "CANDIDATE", "s124")
    first = adapter.trace({"n": 40})
    assert first["compiler_work_performed"] and not first["cached_native_result"]
    assert "eval.tsvc151.write_trace_native" in commands[0]
    assert "LLM_ENABLED=0" in commands[0]
    assert sum(arg.endswith(":ro") for arg in commands[0]) == 3
    cached = adapter.trace({"n": 40})
    assert cached["cached_native_result"] and not cached["compiler_work_performed"]
    assert len(commands) == 1
    folder = next((tmp_path / "trace").iterdir())
    (folder / "candidate.cpp").write_text("tampered")
    with pytest.raises(ValueError, match="missing or changed"):
        adapter.trace({"n": 40})


def test_native_candidate_policy_precedes_instrumentation(tmp_path, monkeypatch):
    def reject(*_):
        raise ValueError("policy rejected")

    monkeypatch.setattr(native, "validate_candidate", reject)
    monkeypatch.setattr(native, "_engine", lambda: pytest.fail("engine before policy"))
    with pytest.raises(ValueError, match="policy rejected"):
        native.run_trace("source", "candidate", {}, {}, tmp_path)
