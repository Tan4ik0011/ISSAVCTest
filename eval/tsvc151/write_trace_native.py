"""Versioned native first-write observations; saved candidates are never edited."""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import time
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.benchmarker import BenchmarkStageError, CompilerConfig
from Backend.candidate_patch import function_contract, validate_candidate
from Backend.evidence_study import implementation_hash
from Backend.numerical_contract import contract
from Backend.numerical_tsvc import prepared_wrapper
from Backend.tsvc_context import source_case
from Backend.verification_feedback import parse_replay
from eval.tsvc151 import value_trace_native as value_native
from eval.tsvc151.baseline import _engine
from eval.tsvc151.experiment_native import _compiler
from eval.tsvc151.source_patch_native import SANITIZERS, inject_inputs, probe_cases
from eval.tsvc151.source_patch_tools import digest, identity, read
from eval.tsvc151.write_trace_tools import helper_hashes, validate_recipe

MARKER = "__ISAC_WRITE_TRACE__ "

CPP_HELPERS = (
    value_native.CPP_HELPERS
    + r"""
#include <type_traits>
namespace isac_write_trace {
static bool seen=false;
template<class T> static void decimal(T value){
  if constexpr(std::is_signed<T>::value)
    std::fprintf(stderr,"\"%lld\"",static_cast<long long>(value));
  else std::fprintf(stderr,"\"%llu\"",static_cast<unsigned long long>(value));
}
template<class T> static void begin(const char* side,int line,const char* statement,
    const char* base,const char* expression,T offset,int lanes){
  seen=true;
  std::fputs("__ISAC_WRITE_TRACE__ {\"kind\":\"write_index\",\"side\":",stderr);
  isac_value_trace::quoted(side);
  std::fprintf(stderr,",\"line\":%d,\"statement\":",line);
  isac_value_trace::quoted(statement);
  std::fputs(",\"base\":",stderr);isac_value_trace::quoted(base);
  std::fputs(",\"index_expression\":",stderr);isac_value_trace::quoted(expression);
  std::fputs(",\"element_offset\":",stderr);decimal(offset);
  std::fputs(",\"lanes\":",stderr);decimal(lanes);
  std::fputs(",\"index_values\":{",stderr);
}
template<class T> static void index(const char* name,T value,bool comma){
  if(comma)std::fputc(',',stderr);
  isac_value_trace::quoted(name);std::fputc(':',stderr);decimal(value);
}
static void end(){std::fputs("}}\n",stderr);std::fflush(stderr);}
}
"""
)

INTEGERS = {"INT", "UINT", "LONG", "ULONG", "LONGLONG", "ULONGLONG", "SHORT", "USHORT"}


def _unwrap(node):
    while node.kind.name in {"UNEXPOSED_EXPR", "PAREN_EXPR"}:
        children = list(node.get_children())
        if len(children) != 1:
            break
        node = children[0]
    return node


def _safe_index(node):
    allowed = {
        "DECL_REF_EXPR",
        "INTEGER_LITERAL",
        "UNEXPOSED_EXPR",
        "PAREN_EXPR",
        "BINARY_OPERATOR",
        "UNARY_OPERATOR",
    }
    for item in node.walk_preorder():
        if (
            item.kind.name not in allowed
            or item.type.get_canonical().kind.name not in INTEGERS
        ):
            raise ValueError(
                "Write index must be a simple side-effect-free integer expression"
            )
        if item.kind.name == "DECL_REF_EXPR" and "volatile" in item.type.spelling:
            raise ValueError("Volatile write index cannot be observed safely")
    if any(
        t.spelling not in {"+", "-", "*", "(", ")"}
        and not re.fullmatch(r"[A-Za-z_]\w*|[0-9]+[uUlL]*", t.spelling)
        for t in node.get_tokens()
    ):
        raise ValueError("Unsupported write index operator")


def _safe_value(node):
    """Fail closed if moving the index ahead of RHS evaluation could change it."""
    mutations = {
        "++",
        "--",
        "=",
        "+=",
        "-=",
        "*=",
        "/=",
        "%=",
        "&=",
        "|=",
        "^=",
        "<<=",
        ">>=",
    }
    if any(
        n.kind.name in {"CALL_EXPR", "CXX_NEW_EXPR", "CXX_DELETE_EXPR"}
        for n in node.walk_preorder()
    ) or any(t.spelling in mutations for t in node.get_tokens()):
        raise ValueError("Write index observation requires a side-effect-free stored value")


def instrument_source(source, side):
    """Observe the first executed scalar write/SIMD store without forming its pointer."""
    if side not in {"SOURCE", "CANDIDATE"}:
        raise ValueError("Unknown diagnostic side")
    _, fn, _ = function_contract(source)
    raw = source.encode()
    nodes = list(fn.walk_preorder())
    parents = {child.hash: node for node in nodes for child in node.get_children()}
    edits, sites = [], []
    for node in nodes:
        target, lanes = None, 1
        children = list(node.get_children())
        if (
            node.kind.name in {"BINARY_OPERATOR", "COMPOUND_ASSIGNMENT_OPERATOR"}
            and children
        ):
            lhs = _unwrap(children[0])
            if lhs.kind.name == "ARRAY_SUBSCRIPT_EXPR":
                between = raw[
                    children[0].extent.end.offset : children[1].extent.start.offset
                ].strip()
                if between in {b"=", b"+=", b"-=", b"*=", b"/="}:
                    _safe_value(children[1])
                    target = lhs
        elif node.kind.name == "CALL_EXPR" and node.spelling in {
            "_mm_storeu_ps",
            "_mm_store_ps",
            "_mm256_storeu_ps",
            "_mm256_store_ps",
        }:
            arguments = list(node.get_arguments())
            if arguments:
                for argument in arguments[1:]:
                    _safe_value(argument)
                pointer = _unwrap(arguments[0])
                if (
                    pointer.kind.name == "UNARY_OPERATOR"
                    and next(iter(pointer.get_tokens())).spelling == "&"
                ):
                    target = _unwrap(next(iter(pointer.get_children())))
                if target is None or target.kind.name != "ARRAY_SUBSCRIPT_EXPR":
                    raise ValueError(
                        "SIMD write index requires an explicit &base[index] target"
                    )
                lanes = 8 if node.spelling.startswith("_mm256") else 4
        if target is None:
            continue
        base, index = list(target.get_children())
        base_text = raw[base.extent.start.offset : base.extent.end.offset].decode()
        if not re.fullmatch(r"[A-Za-z_]\w*", base_text):
            raise ValueError("Write index requires a simple base identifier")
        if _unwrap(base).type.get_canonical().kind.name not in {"POINTER", "CONSTANTARRAY"}:
            continue
        _safe_index(index)
        # Expression statements only: wrapping the whole statement keeps an unbraced
        # IF/ELSE or FOR body one statement and cannot capture an adjacent ELSE.
        parent = parents.get(node.hash)
        if parent is None or parent.kind.name not in {
            "COMPOUND_STMT",
            "IF_STMT",
            "FOR_STMT",
            "WHILE_STMT",
        }:
            raise ValueError(
                "Write index observation requires a standalone write statement"
            )
        start, end = node.extent.start.offset, node.extent.end.offset
        while raw[end : end + 1] in {b" ", b"\t", b"\n", b"\r"}:
            end += 1
        if raw[end : end + 1] != b";":
            raise ValueError("Write statement terminator was not found")
        end += 1
        expression = raw[index.extent.start.offset : index.extent.end.offset].decode()
        statement = raw[start:end].decode()
        line = raw[:start].count(b"\n") + 1
        names = {
            n.spelling for n in index.walk_preorder() if n.kind.name == "DECL_REF_EXPR"
        }
        ancestor = parent
        while ancestor is not None:
            if ancestor.kind.name == "FOR_STMT":
                first = next(iter(ancestor.get_children()), None)
                if first is not None and first.kind.name == "DECL_STMT":
                    names.update(
                        var.spelling
                        for var in first.get_children()
                        if var.kind.name == "VAR_DECL"
                        and var.type.get_canonical().kind.name in INTEGERS
                        and any(c.kind.is_expression() for c in var.get_children())
                    )
            ancestor = parents.get(ancestor.hash)
        temporary = f"isac_write_index_{start}"
        changed_statement = (
            raw[start : index.extent.start.offset].decode()
            + temporary
            + raw[index.extent.end.offset : end].decode()
        )
        literal = value_native._literal
        call = (
            f"::isac_write_trace::begin({literal(side)},{line},{literal(statement)},"
            f"{literal(base_text)},{literal(expression)},{temporary},{lanes});"
        )
        for position, name in enumerate(sorted(names)):
            value = temporary if name == expression else name
            comma = str(bool(position)).lower()
            call += f"::isac_write_trace::index({literal(name)},{value},{comma});"
        wrapped = (
            f"{{const auto {temporary}=({expression});"
            f"if(!::isac_write_trace::seen){{{call}::isac_write_trace::end();}}"
            f"{changed_statement}}}"
        )
        edits.append((start, end, wrapped))
        sites.append(
            {
                "kind": "write_index",
                "line": line,
                "statement": statement,
                "base": base_text,
                "index_expression": expression,
                "lanes": str(lanes),
                "start_offset": start,
                "end_offset": end,
            }
        )
    if not sites:
        raise ValueError("No supported write index observation sites")
    for start, end, text in sorted(edits, reverse=True):
        raw = raw[:start] + text.encode() + raw[end:]
    return raw.decode(), sites


def parse_events(stderr):
    # Existing value records remain parsed by the frozen value parser.
    events = value_native.parse_events(stderr)
    for line in stderr.splitlines():
        if not line.startswith(MARKER):
            continue
        event = json.loads(line[len(MARKER) :])
        if (
            not isinstance(event, dict)
            or event.get("kind") != "write_index"
            or event.get("side") not in {"SOURCE", "CANDIDATE"}
            or type(event.get("line")) is not int
            or not all(
                isinstance(event.get(k), str)
                for k in ("statement", "base", "index_expression")
            )
            or not isinstance(event.get("index_values"), dict)
            or not all(
                isinstance(k, str) and isinstance(v, str) and re.fullmatch(r"-?[0-9]+", v)
                for k, v in event["index_values"].items()
            )
            or not isinstance(event.get("element_offset"), str)
            or not re.fullmatch(r"-?[0-9]+", event["element_offset"])
            or event.get("lanes") not in {"1", "4", "8"}
        ):
            raise ValueError("Invalid native write index event")
        events.append(event)
    return events


def sanitizer_signature(stderr):
    """Require complete ASan access geometry; an abort alone is never fidelity."""
    kind = re.search(r"ERROR: AddressSanitizer: ([a-z-]+) on address", stderr)
    access = re.search(r"\b(READ|WRITE) of size ([0-9]+) at", stderr)
    region = re.search(
        r"is located ([0-9]+) bytes to the (left|right) of ([0-9]+)-byte region", stderr
    )
    if not (kind and access and region):
        return None
    return {
        "sanitizer": "AddressSanitizer",
        "kind": kind[1],
        "action": access[1],
        "access_bytes": access[2],
        "allocation_bytes": region[3],
        "offset_bytes": region[1],
        "offset_direction": region[2],
    }


def _replace_unit(unit, old, new, instrumented=False):
    clean = value_native._clean(old)
    if unit["code"].count(clean) != 1:
        raise ValueError("Trusted translation-unit content changed")
    return {
        **unit,
        "code": (CPP_HELPERS if instrumented else "")
        + unit["code"].replace(clean, value_native._clean(new), 1),
    }


_final_outputs = value_native._final_outputs


def summarize(reports, recipe):
    fidelity, observations = {}, {}
    for compiler in ("GCC", "Clang"):
        rows = {r["pair"]: r for r in reports if r.get("compiler") == compiler}
        baseline = rows.get("baseline", {})
        source = rows.get("source_fidelity", {})
        candidate = rows.get("candidate_fidelity", {})
        raw_failure = baseline.get("sanitizer_signature")
        candidate_failure = candidate.get("sanitizer_signature")
        failure_matches = (
            raw_failure is not None
            and raw_failure == candidate_failure
            and baseline.get("stage") == candidate.get("stage") == "sanitizer"
            and baseline.get("compiled") is True
            and candidate.get("compiled") is True
        )
        fidelity[compiler] = {
            "source": source.get("valid") is True,
            "candidate": (candidate.get("valid") is True and raw_failure is None)
            or failure_matches,
            "candidate_mode": "matching_asan_failure"
            if failure_matches
            else "numeric_comparison",
            "raw_failure": raw_failure,
            "instrumented_failure": candidate_failure,
        }
        observations[compiler] = {}
        for side, row in (("SOURCE", source), ("CANDIDATE", candidate)):
            events = [
                e
                for e in row.get("events", [])
                if e.get("kind") == "write_index" and e.get("side") == side
            ]
            selected = events[0] if len(events) == 1 else None
            matches = [
                s
                for s in row.get("trace_sites", [])
                if selected
                and all(
                    s.get(k) == selected.get(k)
                    for k in ("line", "statement", "base", "index_expression", "lanes")
                )
            ]
            observations[compiler][side] = (
                selected
                | {
                    "start_offset": matches[0]["start_offset"],
                    "end_offset": matches[0]["end_offset"],
                }
                if len(matches) == 1
                else None
            )
    passed = all(v["source"] and v["candidate"] for v in fidelity.values())
    baseline_complete = all(
        any(
            r.get("compiler") == compiler
            and r.get("pair") == "baseline"
            and (r.get("replay") or {}).get("version") == "input_snapshot_v1"
            for r in reports
        )
        for compiler in ("GCC", "Clang")
    )
    complete = (
        len(reports) == 6
        and baseline_complete
        and all(r.get("compiled") for r in reports)
        and all(
            observations[c][s] is not None
            for c in observations
            for s in ("SOURCE", "CANDIDATE")
        )
        and not any(r.get("trace_parse_error") for r in reports)
    )
    feedback = None
    if passed and complete:
        feedback = {
            "version": "write_index_trace_v1",
            "input_recipe": recipe,
            "source": {"first_write": observations["GCC"]["SOURCE"]},
            "candidate": {"first_write": observations["GCC"]["CANDIDATE"]},
            "by_compiler": observations,
            "fidelity": fidelity,
            "representation": (
                "Indices and lane counts are native C++ decimal strings. "
                "No Python index arithmetic."
            ),
            "scope": (
                "Runtime diagnostic observations only; matching ASan failure is "
                "not candidate correctness or full output equivalence."
            ),
        }
    return {
        "status": "traced"
        if passed and complete
        else "fidelity_failed"
        if not passed
        else "trace_failed",
        "fidelity_passed": passed,
        "trace_complete": complete,
        "fidelity": fidelity,
        "feedback": feedback,
        "compiled": len(reports) == 6 and all(r.get("compiled") for r in reports),
        "experiments_executed": int(any(r.get("runtime_invocations", 0) for r in reports)),
        **{
            key: sum(r.get(key, 0) for r in reports)
            for key in (
                "compiler_invocations",
                "runtime_invocations",
                "compile_seconds",
                "experiment_seconds",
            )
        },
        "reports": [
            {k: v for k, v in r.items() if k not in {"events", "replay", "cases"}}
            for r in reports
        ],
        "proof": False,
    }


def run_trace(source, candidate, case, recipe, output):
    validate_candidate(source, candidate)
    engine, numerical = _engine(), contract("strict")
    source_instrumented, source_sites = instrument_source(source, "SOURCE")
    candidate_instrumented, candidate_sites = instrument_source(candidate, "CANDIDATE")
    write_json(
        output / "trace-sites.json", {"source": source_sites, "candidate": candidate_sites}
    )
    (output / "source-instrumented.cpp").write_text(source_instrumented, encoding="utf-8")
    (output / "candidate-instrumented.cpp").write_text(
        candidate_instrumented, encoding="utf-8"
    )
    reports = []
    process = engine._run_process
    for name, executable in (("GCC", "g++"), ("Clang", "clang++")):
        found, version = _compiler(executable)
        for pair in ("baseline", "source_fidelity", "candidate_fidelity"):
            wrapper, units = prepared_wrapper(
                source,
                candidate,
                case,
                engine,
                numerical,
                independent_specials=True,
                public_replay=True,
            )
            if pair == "source_fidelity":
                units[1] = _replace_unit(units[1], candidate, source_instrumented, True)
            if pair == "candidate_fidelity":
                # Observe before the failing store, before the raw side can abort.
                units[0] = _replace_unit(units[0], source, candidate_instrumented, True)
            arguments = [
                str(recipe[k]) for k in ("n", "offset", "seed", "profile", "index_pattern")
            ]
            if recipe["arrays"]:
                selected = next(
                    c for c in probe_cases(case, [recipe]) if c["input_id"] == "explicit_0"
                )
                wrapper = inject_inputs(wrapper, [selected])
                arguments = selected["arguments"]
            wrapper = _final_outputs(wrapper)
            stem = name + "-" + pair
            (output / (stem + "-wrapper.cpp")).write_text(wrapper, encoding="utf-8")
            for i, key in enumerate(("reference_flags", "candidate_flags")):
                units[i]["flags"] = (*numerical[key], *SANITIZERS)
                (output / f"{stem}-unit-{i}.cpp").write_text(
                    units[i]["code"], encoding="utf-8"
                )
            config = CompilerConfig(
                name + " ASan", executable, (*numerical["checker_flags"], *SANITIZERS)
            )
            events, raws = [], []

            def measured(command, _found=found, _events=events, _raws=raws, **kwargs):
                record = {"kind": "compiler" if command[0] == _found else "runtime"}
                _events.append(record)
                began = time.monotonic()
                try:
                    completed = process(command, **kwargs)
                    record["returncode"] = completed.returncode
                    if record["kind"] == "runtime":
                        _raws.append(
                            {"stdout": completed.stdout, "stderr": completed.stderr}
                        )
                    return completed
                finally:
                    record["seconds"] = time.monotonic() - began

            engine._run_process = measured
            row = {
                "compiler": name,
                "compiler_version": version,
                "pair": pair,
                "trace_sites": source_sites
                if pair == "source_fidelity"
                else candidate_sites
                if pair == "candidate_fidelity"
                else [],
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
                        run_arguments=[arguments],
                        run_case_ids=["counterexample"],
                        measure_performance=False,
                        translation_units=units,
                    )
                )
            except BenchmarkStageError as error:
                row.update(
                    valid=False,
                    stage=error.stage,
                    error=str(error),
                    failure_details=copy.deepcopy(error.details or {}),
                )
            finally:
                engine._run_process = process
            write_json(output / (stem + "-runtime.json"), {"runs": raws})
            try:
                observed = [e for r in raws for e in parse_events(r["stderr"])]
            except (ValueError, TypeError) as error:
                observed = []
                row["trace_parse_error"] = str(error)
            row.update(
                compiled=bool(raws),
                compiler_invocations=sum(e["kind"] == "compiler" for e in events),
                runtime_invocations=sum(e["kind"] == "runtime" for e in events),
                compile_seconds=sum(
                    e["seconds"] for e in events if e["kind"] == "compiler"
                ),
                experiment_seconds=sum(
                    e["seconds"] for e in events if e["kind"] == "runtime"
                ),
                process_events=events,
                sanitizer_signature=sanitizer_signature(raws[0]["stderr"])
                if raws
                else None,
                events=observed,
                replay=parse_replay(raws[0]["stderr"]) if raws else None,
            )
            write_json(output / (stem + "-report.json"), row)
            reports.append(row)
    return summarize(reports, recipe)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    if os.name != "posix" or os.environ.get("LLM_ENABLED") != "0":
        raise RuntimeError("Use the existing isolated runner only")
    request = read(output / "request.json")
    source = (output / "source.cpp").read_text(encoding="utf-8")
    candidate = (output / "candidate.cpp").read_text(encoding="utf-8")
    case = source_case(source)
    binding = {
        "source_sha256": digest(source),
        "candidate_sha256": digest(candidate),
        "case_id": case["id"],
        "helpers": helper_hashes(),
        "implementation": implementation_hash(),
    }
    if request.get("binding") != binding or request.get("action") != "trace":
        raise ValueError("Trace implementation or content binding changed")
    recipe = validate_recipe(request["input_recipe"], case["minimum_n"])
    result = run_trace(source, candidate, case, recipe, output)
    write_json(
        output / "result.json",
        {**result, "binding": binding, "request_sha256": identity(request)},
    )


if __name__ == "__main__":
    main()
