"""Scoped source replacement, measured compile stages and exact failure feedback."""

from __future__ import annotations

import argparse
import copy
import os
import re
import time
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.benchmarker import BenchmarkStageError, CompilerConfig
from Backend.candidate_patch import (
    PatchRejected,
    function_contract,
    function_digest,
    validate_candidate,
)
from Backend.evidence_study import implementation_hash
from Backend.numerical_contract import contract
from Backend.numerical_tsvc import prepared_wrapper
from Backend.tsvc_context import source_case
from eval.tsvc151.baseline import _engine
from eval.tsvc151.experiment_native import _compiler
from eval.tsvc151.repair_patch_tools import helper_hashes
from eval.tsvc151.source_patch_native import (
    SANITIZERS,
    inject_inputs,
    materialize,
    probe_cases,
)
from eval.tsvc151.source_patch_tools import digest, identity, read, validate_request


def describe_source(source):
    tu, fn, _ = function_contract(source)
    raw = source.encode()
    parents = {}

    def descend(node):
        for child in node.get_children():
            parents[child.hash] = node
            descend(child)

    descend(fn)
    body = next(n for n in fn.get_children() if n.kind.name == "COMPOUND_STMT")
    nodes = list(fn.walk_preorder())
    scope_kinds = {
        "COMPOUND_STMT",
        "FOR_STMT",
        "IF_STMT",
        "WHILE_STMT",
        "DO_STMT",
        "SWITCH_STMT",
    }

    def ancestors(node):
        result = {node.hash}
        while node.hash in parents:
            node = parents[node.hash]
            result.add(node.hash)
        return result

    def declaration(node, category):
        group = parents.get(node.hash)
        if group is None or group.kind.name != "DECL_STMT":
            group = node
        names = (
            [n.spelling for n in group.get_children() if n.kind.name == "VAR_DECL"]
            if group != node
            else [node.spelling]
        )
        start, end = group.extent.start.offset, group.extent.end.offset
        return {
            "names": names,
            "type": node.type.spelling,
            "code": raw[start:end].decode(),
            "start": start,
            "end": end,
            "category": category,
            "basis": "source AST lexical declaration, not a dependence proof",
        }

    globals_ = [
        declaration(n, "global")
        for n in tu.cursor.get_children()
        if n.kind.name == "VAR_DECL"
        and n.location.file
        and n.location.file.name == fn.location.file.name
    ]
    params = [declaration(n, "parameter") for n in fn.get_arguments()]
    choices = [(body, "BODY_INTERIOR")] + [
        (n, n.kind.name)
        for n in nodes
        if n.kind.name in {"FOR_STMT", "WHILE_STMT", "IF_STMT", "DO_STMT"}
    ]
    regions = []
    for node, kind in choices[:30]:
        start, end = node.extent.start.offset, node.extent.end.offset
        if kind == "BODY_INTERIOR":
            if raw[start : start + 1] != b"{" or raw[end - 1 : end] != b"}":
                raise ValueError("Trusted body braces could not be established")
            start += 1
            end -= 1
        visible, inside, seen = list(params), [], set()
        chain = ancestors(node)
        for var in nodes:
            if var.kind.name != "VAR_DECL":
                continue
            decl = declaration(var, "enclosing_local")
            key = (decl["start"], decl["end"])
            if key in seen:
                continue
            seen.add(key)
            if start <= decl["start"] and decl["end"] <= end:
                decl["category"] = "inside_replacement"
                inside.append(decl)
                continue
            parent = parents.get(var.hash)
            while parent is not None and parent.kind.name not in scope_kinds:
                parent = parents.get(parent.hash)
            if decl["end"] <= start and parent is not None and parent.hash in chain:
                visible.append(decl)

        def point(offset):
            before = raw[:offset]
            return {
                "line": before.count(b"\n") + 1,
                "column_bytes": offset - (before.rfind(b"\n") + 1) + 1,
            }

        fields = {"source_sha256": digest(source), "start": start, "end": end, "kind": kind}
        regions.append(
            {
                **fields,
                "region_id": identity(fields)[:24],
                "code": raw[start:end].decode(),
                "range": {
                    "start_byte": start,
                    "end_byte_exclusive": end,
                    "start": point(start),
                    "end_exclusive": point(end),
                },
                "replacement_rule": (
                    "Replace only statements inside retained braces; omit outer braces"
                )
                if kind == "BODY_INTERIOR"
                else (
                    "Replace only this complete statement. Enclosing declarations "
                    "and following observations are preserved."
                ),
                "preserved_before": raw[fn.extent.start.offset : start].decode(),
                "preserved_after": raw[end : fn.extent.end.offset].decode(),
                "visible_declarations": visible,
                "declarations_inside_replacement": inside,
                "already_declared_names": [
                    name for d in [*globals_, *visible] for name in d["names"]
                ],
            }
        )
    return {
        "source_sha256": digest(source),
        "regions": regions,
        "function": raw[fn.extent.start.offset : fn.extent.end.offset].decode(),
        "environment_declarations": globals_,
        "scope_notice": (
            "Declarations and boundaries are source facts. Independence and "
            "transformation explanations remain unverified model assumptions."
        ),
    }


def stage_metrics(reports):
    return {
        "compiled": len(reports) == 2 and all(r.get("compiled") is True for r in reports),
        "compilation_attempted": bool(reports),
        "experiments_executed": int(any(r.get("runtime_invocations", 0) for r in reports)),
        "compiler_invocations": sum(r.get("compiler_invocations", 0) for r in reports),
        "runtime_invocations": sum(r.get("runtime_invocations", 0) for r in reports),
    }


def classify_reports(reports):
    runtime = [r for r in reports if r.get("stage") in {"sanitizer", "execute"}]
    poisoned = [
        r
        for r in runtime
        if r.get("failure_details", {}).get("tool") in {"ASan", "UBSan"}
        or re.search(r"ERROR: AddressSanitizer|runtime error:", r.get("error", ""))
    ]
    if poisoned:
        return (
            "reference_input_error"
            if any(
                r.get("runtime_error_origin") in {"reference", "original"} for r in poisoned
            )
            else "memory_error"
        )
    if any(r.get("stage") == "compile" for r in reports):
        return "compile_failed"
    if any(r.get("error") for r in reports):
        return "experiment_failed"
    if len(reports) != 2 or any(
        not r.get("cases")
        or len(r["cases"]) != r.get("expected_case_count", len(r["cases"]))
        for r in reports
    ):
        return "experiment_failed"
    return (
        "no_counterexample"
        if all(r.get("valid") is True for r in reports)
        else "counterexample"
    )


def choose_witness(reports, cases, status):
    if status in {"memory_error", "reference_input_error", "experiment_failed"}:
        failed = [r for r in reports if r.get("stage") in {"sanitizer", "execute"}]
        if status == "reference_input_error":
            failed = [
                r
                for r in failed
                if r.get("runtime_error_origin") in {"reference", "original"}
            ]
        elif status == "memory_error":
            failed = [
                r
                for r in failed
                if r.get("failure_details", {}).get("tool") in {"ASan", "UBSan"}
                or re.search(r"ERROR: AddressSanitizer|runtime error:", r.get("error", ""))
            ]
        if failed:
            r = failed[0]
            return {
                "compiler": r["compiler"],
                **runtime_witness(r.get("failure_details"), cases),
            }
    if status == "counterexample":
        for r in reports:
            for c in r.get("cases", []):
                if c.get("valid") is False:
                    return {
                        "compiler": r["compiler"],
                        "case_id": c["case_id"],
                        "counterexample": c.get("counterexample"),
                        "input_recipe": c["source_input_recipe"],
                    }
    return None


def runtime_witness(details, cases):
    details = copy.deepcopy(details or {})
    matching = next((c for c in cases if c["arguments"] == details.get("arguments")), None)
    return {
        "failure": {k: v for k, v in details.items() if k not in {"raw_log", "replay"}},
        "input_recipe": matching["recipe"] if matching else None,
        "case_id": details.get("case_id"),
        "replay_complete": matching is not None,
    }


def diagnostic_focus(diagnostic, unit_code, replacement):
    match = re.search(r"(?:unit-2|generation)\.cpp:(\d+)(?::\d+)?", diagnostic)
    start = unit_code.find(replacement)
    line = int(match[1]) if match else None
    first = (
        unit_code[:start].count("\n") + 1
        if start >= 0 and unit_code.count(replacement) == 1
        else None
    )
    rel = line - first + 1 if line is not None and first is not None else None
    lines = replacement.splitlines()
    rel = rel if rel is not None and 1 <= rel <= len(lines) else None
    return {
        "diagnostic": diagnostic[:1200],
        "replacement_line": rel,
        "line_code": lines[rel - 1] if rel else None,
        "nearby_replacement_lines": [
            {"line": i + 1, "code": lines[i]}
            for i in range(max(0, (rel or 1) - 2), min(len(lines), (rel or 1) + 1))
        ],
        "mapping": "exact unique replacement in compiler translation unit"
        if rel
        else "not established; consult complete replacement and preserved context",
    }


def run_probe(source, candidate, case, patch, output):
    empty = {
        "compiled": False,
        "compilation_attempted": False,
        "experiments_executed": 0,
        "compiler_invocations": 0,
        "runtime_invocations": 0,
    }
    try:
        diagnostics = validate_candidate(source, candidate)
        if function_digest(source) == function_digest(candidate):
            return {
                **empty,
                "status": "non_distinguishing_hypothesis",
                "executed": False,
                "proof": False,
                "error": "The replacement has unchanged function tokens",
            }
    except PatchRejected as error:
        return {
            **empty,
            "status": "policy_rejected",
            "executed": False,
            "proof": False,
            "error": str(error),
        }
    engine, numerical = _engine(), contract("strict")
    wrapper, units = prepared_wrapper(
        source,
        candidate,
        case,
        engine,
        numerical,
        independent_specials=True,
        public_replay=True,
    )
    cases = probe_cases(case, patch["inputs"])
    # Explicit counterexamples run first; every standard case remains in the suite.
    cases.sort(key=lambda c: not c["input_id"].startswith("explicit_"))
    wrapper = inject_inputs(wrapper, cases)
    (output / "wrapper.cpp").write_text(wrapper, encoding="utf-8")
    write_json(output / "input-cases.json", cases)
    reports, focus = [], []
    original_process = engine._run_process
    for name, executable in (("GCC", "g++"), ("Clang", "clang++")):
        found, version = _compiler(executable)
        events = []

        def measured(command, _executable=found, _events=events, **kwargs):
            event = {
                "kind": "compiler" if command[0] == _executable else "runtime",
                "arguments": command[1:] if command[0] != _executable else None,
            }
            _events.append(event)
            began = time.monotonic()
            try:
                value = original_process(command, **kwargs)
                event["returncode"] = value.returncode
                if event["kind"] == "runtime":
                    marker = next(
                        (
                            line.split()
                            for line in value.stdout.splitlines()
                            if line.startswith("__HPC_RESULT__ ")
                        ),
                        None,
                    )
                    if marker and len(marker) > 1:
                        event["numerical_passed"] = marker[1] == "1"
                return value
            finally:
                event["seconds"] = time.monotonic() - began

        engine._run_process = measured
        for i, key in enumerate(("reference_flags", "candidate_flags")):
            units[i]["flags"] = (*numerical[key], *SANITIZERS)
        config = CompilerConfig(
            name + " ASan", executable, (*numerical["checker_flags"], *SANITIZERS)
        )
        row = {
            "compiler": name,
            "version": version,
            "expected_case_count": len(cases),
            "flags": {
                "reference": list(units[0]["flags"]),
                "candidate": list(units[1]["flags"]),
                "checker": list(config.flags),
            },
        }
        try:
            row.update(
                engine._compile_and_run(
                    wrapper,
                    config,
                    found,
                    run_arguments=[c["arguments"] for c in cases],
                    run_case_ids=[c["input_id"] for c in cases],
                    measure_performance=False,
                    translation_units=units,
                )
            )
            for c in row.get("cases", []):
                if c.get("valid") is False:
                    c["source_input_recipe"] = next(
                        x["recipe"] for x in cases if x["input_id"] == c["case_id"]
                    )
        except BenchmarkStageError as error:
            details = copy.deepcopy(error.details or {})
            location = re.search(r"\b(reference|candidate)::", str(error))
            row.update(
                valid=False,
                error=str(error),
                stage=error.stage,
                runtime_error_origin=location[1]
                if location
                else details.get("location", "unknown"),
                failure_details=details,
            )
            if error.stage == "compile":
                focus.append(
                    diagnostic_focus(str(error), units[1]["code"], patch["replacement"])
                )
        finally:
            engine._run_process = original_process
        row.update(
            compiled=bool(any(e["kind"] == "runtime" for e in events)),
            compiler_invocations=sum(e["kind"] == "compiler" for e in events),
            runtime_invocations=sum(e["kind"] == "runtime" for e in events),
            compile_seconds=sum(e["seconds"] for e in events if e["kind"] == "compiler"),
            experiment_seconds=sum(e["seconds"] for e in events if e["kind"] == "runtime"),
            process_events=events,
        )
        reports.append(row)
        write_json(output / f"native-report-{name}.json", row)
    status = classify_reports(reports)
    witness = choose_witness(reports, cases, status)
    for diagnostic in diagnostics[:2]:
        focus.append(diagnostic_focus(diagnostic, candidate, patch["replacement"]))
    concise = [
        {
            k: v
            for k, v in r.items()
            if k not in {"cases", "process_events", "failure_details"}
        }
        for r in reports
    ]
    return {
        **stage_metrics(reports),
        "status": status,
        "executed": bool(any(r["runtime_invocations"] for r in reports)),
        "proof": False,
        "claim": patch["claim"],
        "reports": concise,
        "counterexample": witness,
        "diagnostics": diagnostics,
        "error_focus": focus[:3],
        "input_case_count": len(cases),
        "scope": (
            "Finite checks against pinned SOURCE in its real TSVC frame; "
            "no timing or equivalence proof"
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    folder = parser.parse_args().output
    if os.name != "posix" or os.environ.get("LLM_ENABLED") != "0":
        raise RuntimeError("Use the existing isolated runner only")
    request = read(folder / "request.json")
    source = (folder / "source.cpp").read_text(encoding="utf-8")
    case = source_case(source)
    binding = {
        "source_sha256": digest(source),
        "case_id": case["id"],
        "helpers": helper_hashes(),
        "implementation": implementation_hash(),
    }
    if request["binding"] != binding:
        raise ValueError("Pinned source or implementation differs")
    description = describe_source(source)
    if request["action"] == "describe":
        result = description
    elif request["action"] == "hypothesis":
        patch = validate_request(request["patch"], case["minimum_n"])
        candidate = materialize(source, description, patch)
        (folder / "candidate.cpp").write_bytes(candidate.encode())
        result = {
            **run_probe(source, candidate, case, patch, folder),
            "source_sha256": digest(source),
            "candidate_sha256": digest(candidate),
        }
    else:
        raise ValueError("Unknown repair native action")
    write_json(
        folder / "result.json",
        {**result, "binding": binding, "request_sha256": identity(request)},
    )


if __name__ == "__main__":
    main()
