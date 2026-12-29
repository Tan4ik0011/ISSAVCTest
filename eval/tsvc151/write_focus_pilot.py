"""Measured first-write focus around the unchanged v2 node-edit controller.

This wrapper adds observations and selection boundaries, never replacement code.
The native catalog stays complete for its canonical isolated AST validation.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
from contextlib import contextmanager
from pathlib import Path

from Backend.tsvc_context import ROOT
from eval.tsvc151 import node_repair_pilot_v2 as feedback
from eval.tsvc151.source_patch_tools import verify_seal

pilot = feedback.pilot
PARENT = ROOT / "work/node-repair-s124-20261112/run-feedback-v2"
DIAGNOSTIC = ROOT / "work/write-focus-s124-20261113/diagnostic"
CAPS = {
    **feedback.CAPS,
    "calls": 29,
    "tokens": 249600,
    "compilation_requests": 26,
    "experiments": 12,
    "candidates": 2,
    "seconds": 7200,
}
ALLOWANCE = {**feedback.ALLOWANCE, "experiments": 3}
SYSTEM = (
    feedback.SYSTEM
    + """
Write-focus wrapper v1: write_trace contains measured first-write observations only
when its SOURCE and CANDIDATE hashes equal CURRENT. The full fixed SOURCE and CURRENT
remain visible. Only the supplied editable_targets may be changed; the response
schema and host enforce that same selection. For the observed candidate these are
the observed write and its subexpressions, plus assignments, declarations and
updates of the measured index variables. This is a mechanical focus boundary,
not a proposed transformation or mathematical correction. Derive any correction
yourself from SOURCE. After CURRENT changes, the old observations are historical;
they are not observations of the new bytes, and the full current catalog returns.
"""
)
_HASHES = feedback.hashes
_MESSAGES = feedback.messages
_RESPONSE_FORMAT = pilot.node_edits.response_format
_APPLY_EDIT = pilot.node_edits.apply_edit
_CONFIGURE = feedback.configure
_TRACE = None
_DIAGNOSTIC = None


def _candidate_write(trace):
    return trace["feedback"]["candidate"]["first_write"]


def _trace_current(current, catalog, trace):
    binding = trace.get("binding", {})
    return (
        binding.get("candidate_sha256") == current.get("candidate_sha256")
        and binding.get("source_sha256") == catalog.get("binding", {}).get("source_sha256")
        and bool(binding.get("source_sha256"))
    )


def trace_feedback(current, catalog, trace):
    """Never attribute measurements of earlier bytes to a changed candidate."""
    if not _trace_current(current, catalog, trace):
        return {
            "scope": "historical",
            "binding": copy.deepcopy(trace.get("binding", {})),
            "message": "Measured bytes differ from CURRENT; old observations omitted",
        }
    return {
        "scope": "current",
        "binding": copy.deepcopy(trace["binding"]),
        "observations": copy.deepcopy(trace["feedback"]),
        "limits": "Finite first-write observations; no equivalence or speed evidence",
    }


def focused_catalog(current, catalog, trace):
    """Select existing byte ranges; do not parse C++ or invent replacement text."""
    if not _trace_current(current, catalog, trace):
        return copy.deepcopy(catalog)
    write = _candidate_write(trace)
    statement = write["statement"].strip()
    variables = [
        name
        for name in write["index_values"]
        if re.search(rf"\b{re.escape(name)}\b", write["index_expression"])
    ]
    if not variables or any(re.fullmatch(r"[A-Za-z_]\w*", v) is None for v in variables):
        raise ValueError("Measured trace has no valid index variables")
    names = "(?:" + "|".join(re.escape(v) for v in variables) + ")"
    # Only standalone index declarations/updates qualify. A loop or a statement
    # merely reading the index cannot expand the editable boundary.
    assignment = re.compile(
        rf"^(?:(?:const\s+)?(?:unsigned\s+|signed\s+)?"
        rf"(?:int|long|short|size_t|ptrdiff_t|auto)\s+)?{names}\s*"
        rf"(?:=(?!=)|\+=|-=|\*=|/=|%=|\+\+|--|;)"
    )
    prefix_update = re.compile(rf"^(?:\+\+|--)\s*{names}\s*;")
    statements = [t for t in catalog["targets"] if t["kind"] == "statement"]
    writes = [t for t in statements if t["code"].strip() == statement]
    if len(writes) != 1:
        raise ValueError("Measured write statement is not unique in the current catalog")
    spans = writes + [
        t
        for t in statements
        if assignment.match(t["code"].strip()) or prefix_update.match(t["code"].strip())
    ]
    selected = [
        t
        for t in catalog["targets"]
        if any(
            s["start_byte"] <= t["start_byte"] < t["end_byte"] <= s["end_byte"]
            for s in spans
        )
    ]
    return {**copy.deepcopy(catalog), "targets": copy.deepcopy(selected)}


def focused_response_format(current, catalog, trace):
    return _RESPONSE_FORMAT(focused_catalog(current, catalog, trace))


def messages(context, current, catalog, failure, remaining):
    result = _MESSAGES(context, current, catalog, failure, remaining)
    packet = json.loads(result[-1]["content"])
    selected = focused_catalog(current, catalog, _TRACE)
    allowed = {t["target_id"] for t in selected["targets"]}
    packet["editable_targets"] = [
        t for t in packet["editable_targets"] if t["target_id"] in allowed
    ]
    packet["write_trace"] = trace_feedback(current, catalog, _TRACE)
    packet["selection_scope"] = (
        "Observed write and index setup only; SOURCE and whole CURRENT remain context"
        if _trace_current(current, catalog, _TRACE)
        else "Full current catalog; earlier trace observations omitted"
    )
    result[-1]["content"] = json.dumps(packet, ensure_ascii=False, separators=(",", ":"))
    return result


def load_diagnostic(folder):
    """Use a closed diagnostic and its sealed native result, never rerun it."""
    folder = Path(folder).resolve()
    if not folder.is_relative_to(ROOT.resolve()):
        raise ValueError("Diagnostic must stay inside the workspace")
    pilot.base.old.terminal_receipt(folder, verify=True)
    result = pilot.base.read(folder / "diagnostic-result.json")
    artifact = Path(result["artifact_directory"]).resolve()
    if not artifact.is_relative_to(folder):
        raise ValueError("Diagnostic native artifact lies outside its allocated folder")
    verify_seal(artifact)
    native = pilot.base.read(artifact / "result.json")
    if any(result.get(k) != v for k, v in native.items()):
        raise ValueError("Diagnostic summary differs from sealed trace result")
    return result


def _validate_trace(trace):
    if (
        trace.get("status") != "traced"
        or trace.get("fidelity_passed") is not True
        or trace.get("trace_complete") is not True
    ):
        raise ValueError("Measured trace did not complete; no model call authorized")
    write = _candidate_write(trace)
    if not write.get("statement") or not write.get("index_values"):
        raise ValueError("Measured trace is missing the first write selection")


def _validate_parent_binding(trace):
    protocol = pilot.base.read(PARENT / "protocol.json")
    current = pilot.base.read(PARENT / "results.json")[-1]["proposal"]
    expected = {
        "source_sha256": protocol["source_sha256"],
        "candidate_sha256": current["candidate_sha256"],
        "case_id": pilot.base.CASE,
    }
    if any(trace.get("binding", {}).get(k) != value for k, value in expected.items()):
        raise ValueError("Measured trace is not bound to the saved parent candidate")


def hashes():
    files = [
        Path(__file__).resolve(),
        _DIAGNOSTIC / "diagnostic-result.json",
        _DIAGNOSTIC / "terminal.json",
    ]
    artifact = Path(_TRACE["artifact_directory"])
    files += [artifact / "result.json", artifact / "receipt.json"]
    files += [
        ROOT / "eval/tsvc151" / name
        for name in (
            "write_trace_tools.py",
            "write_trace_native.py",
            "write_trace_pilot.py",
        )
    ]
    return {
        **_HASHES(),
        **{p.relative_to(ROOT).as_posix(): pilot.base.file_sha(p) for p in files},
    }


@contextmanager
def configured(diagnostic):
    """Bind the wrapper only for this invocation; frozen modules stay unchanged."""
    global _TRACE, _DIAGNOSTIC
    trace = load_diagnostic(diagnostic)
    _validate_trace(trace)
    _validate_parent_binding(trace)
    old_trace, old_diagnostic = _TRACE, _DIAGNOSTIC
    bindings = [
        (
            feedback,
            {
                "CAPS": CAPS,
                "ALLOWANCE": ALLOWANCE,
                "PARENT": PARENT,
                "SYSTEM": SYSTEM,
                "hashes": hashes,
            },
        ),
        (pilot, {}),
        (pilot.node_edits, {}),
    ]
    saved = [
        (module, {key: getattr(module, key) for key in values})
        for module, values in bindings
    ]
    pilot_keys = ("CAPS", "ALLOWANCE", "PARENT", "SYSTEM", "hashes", "messages")
    saved[1] = (pilot, {key: getattr(pilot, key) for key in pilot_keys})
    saved[2] = (
        pilot.node_edits,
        {
            "response_format": pilot.node_edits.response_format,
            "apply_edit": pilot.node_edits.apply_edit,
        },
    )
    original_configure = feedback.configure

    def response_format(catalog=None):
        if catalog is None:
            return _RESPONSE_FORMAT()
        current = {"candidate_sha256": catalog["candidate_sha256"]}
        return focused_response_format(current, catalog, trace)

    def apply_edit(current, catalog, action):
        allowed = {
            t["target_id"] for t in focused_catalog(current, catalog, trace)["targets"]
        }
        if any(e["target_id"] not in allowed for e in action.get("edits", [])):
            raise ValueError("Selected target lies outside measured write focus")
        return _APPLY_EDIT(current, catalog, action)

    def configure():
        _CONFIGURE()
        pilot.hashes, pilot.messages, pilot.SYSTEM = hashes, messages, SYSTEM
        pilot.node_edits.response_format, pilot.node_edits.apply_edit = (
            response_format,
            apply_edit,
        )

    try:
        _TRACE, _DIAGNOSTIC = trace, Path(diagnostic).resolve()
        for module, values in bindings:
            for key, value in values.items():
                setattr(module, key, value)
        feedback.configure = configure
        configure()
        yield
    finally:
        feedback.configure = original_configure
        for module, values in reversed(saved):
            for key, value in values.items():
                setattr(module, key, value)
        _TRACE, _DIAGNOSTIC = old_trace, old_diagnostic


def prepare(output, diagnostic=DIAGNOSTIC):
    with configured(diagnostic):
        return feedback.prepare(output)


def run(output, diagnostic=DIAGNOSTIC):
    with configured(diagnostic):
        return pilot.run(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--diagnostic", type=Path, default=DIAGNOSTIC)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        prepare(args.output, args.diagnostic)
    if args.run:
        print(json.dumps(run(args.output, args.diagnostic)))
