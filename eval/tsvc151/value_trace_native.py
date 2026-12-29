"""C++ value observations on a counterexample; diagnostic copies are never promoted."""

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
from eval.tsvc151.baseline import _engine
from eval.tsvc151.experiment_native import _compiler
from eval.tsvc151.source_patch_native import SANITIZERS, inject_inputs, probe_cases
from eval.tsvc151.source_patch_tools import digest, identity, read
from eval.tsvc151.value_trace_tools import helper_hashes, validate_recipe

MARKER = "__ISAC_VALUE_TRACE__ "

# These helpers observe computed object representations. There is no implementation
# of any intrinsic, FP transformation, or expected expression in this code.
CPP_HELPERS = r"""
#include <cstdio>
#include <cstdint>
#include <cstring>
namespace isac_value_trace {
static unsigned condition_count=0,variable_count=0;
static void quoted(const char* p){
  std::fputc('"',stderr);
  for(;*p;++p){unsigned char c=static_cast<unsigned char>(*p);
    if(c=='"'||c=='\\'){std::fputc('\\',stderr);std::fputc(c,stderr);}
    else if(c=='\n')std::fputs("\\n",stderr);
    else if(c=='\r')std::fputs("\\r",stderr);
    else if(c=='\t')std::fputs("\\t",stderr);
    else if(c<32)std::fprintf(stderr,"\\u%04x",unsigned(c));
    else std::fputc(c,stderr);
  }std::fputc('"',stderr);
}
static bool condition(const char* side,int line,const char* expression,
                      long long index,bool value){
  if(condition_count++<8){
    std::fputs("__ISAC_VALUE_TRACE__ {\"kind\":\"condition\",\"side\":",stderr);
    quoted(side);
    std::fprintf(stderr,",\"line\":%d,\"expression\":",line);quoted(expression);
    std::fprintf(stderr,",\"index\":%lld,\"value\":%s}\n",index,value?"true":"false");
  }return value;
}
static void values(const char* side,int line,const char* name,const char* expression,
                   long long index,const void* pointer,int lanes,
                   const char* kind="variable"){
  if(std::strcmp(kind,"variable")==0&&variable_count++>=12)return;
  if(lanes<1||lanes>8)return;
  std::uint32_t bits[8]={};std::memcpy(bits,pointer,std::size_t(lanes)*sizeof(float));
  std::fputs("__ISAC_VALUE_TRACE__ {\"kind\":",stderr);quoted(kind);
  std::fputs(",\"side\":",stderr);quoted(side);
  std::fprintf(stderr,",\"line\":%d,\"name\":",line);quoted(name);
  std::fputs(",\"expression\":",stderr);quoted(expression);
  std::fprintf(stderr,",\"index\":%lld,\"values\":[",index);
  for(int i=0;i<lanes;++i){float value;std::memcpy(&value,bits+i,sizeof(float));
    if(i)std::fputc(',',stderr);std::fprintf(stderr,"\"%.9g\"",double(value));}
  std::fputs("],\"uint32_hex\":[",stderr);
  for(int i=0;i<lanes;++i){if(i)std::fputc(',',stderr);
    std::fprintf(stderr,"\"%08x\"",unsigned(bits[i]));}
  std::fputs("]}\n",stderr);
}
}
"""


def _literal(value):
    return json.dumps(value, ensure_ascii=True)


def instrument_source(source, side):
    """Wrap IF values once and observe initialized float/vector declarations only."""
    if side not in {"SOURCE", "CANDIDATE"}:
        raise ValueError("Unknown diagnostic side")
    _, fn, _ = function_contract(source)
    raw = source.encode()
    nodes, parents = list(fn.walk_preorder()), {}
    for node in nodes:
        for child in node.get_children():
            parents[child.hash] = node
    edits, sites = [], []

    def index_name(node):
        parent = parents.get(node.hash)
        while parent is not None:
            if parent.kind.name == "FOR_STMT":
                first = next(iter(parent.get_children()), None)
                if first is not None and first.kind.name == "DECL_STMT":
                    for var in first.get_children():
                        if (
                            var.kind.name == "VAR_DECL"
                            and var.type.get_canonical().kind.name
                            in {"INT", "UINT", "LONG", "ULONG", "LONGLONG", "ULONGLONG"}
                            and re.fullmatch(r"[A-Za-z_]\w*", var.spelling)
                            and any(
                                child.kind.is_expression() for child in var.get_children()
                            )
                        ):
                            return var.spelling
            parent = parents.get(parent.hash)
        return "-1"

    for node in nodes:
        if node.kind.name == "IF_STMT":
            cond = next(iter(node.get_children()), None)
            if cond is None or cond.kind.name in {"VAR_DECL", "DECL_STMT"}:
                continue
            start, end = cond.extent.start.offset, cond.extent.end.offset
            text = raw[start:end].decode()
            line = raw[:start].count(b"\n") + 1
            index = index_name(node)
            if any(t.spelling in {"++", "--", "="} for t in cond.get_tokens()):
                index = "-1"
            wrapped = (
                f"::isac_value_trace::condition({_literal(side)},{line},"
                f"{_literal(text)},{index},({text}))"
            )
            edits.append((start, end, wrapped))
            sites.append({"kind": "condition", "line": line, "expression": text})
        if node.kind.name != "DECL_STMT":
            continue
        parent = parents.get(node.hash)
        if parent is None or parent.kind.name != "COMPOUND_STMT":
            continue
        calls = []
        for var in node.get_children():
            if var.kind.name != "VAR_DECL" or not re.fullmatch(
                r"[A-Za-z_]\w*", var.spelling
            ):
                continue
            initializers = [
                n
                for n in var.get_children()
                if n.kind.name
                not in {"TYPE_REF", "NAMESPACE_REF", "ANNOTATE_ATTR", "ALIGNED_ATTR"}
            ]
            if not initializers:
                continue
            dtype = var.type.get_canonical()
            lanes = 1 if dtype.kind.name == "FLOAT" else 0
            if dtype.kind.name in {"VECTOR", "EXTVECTOR"}:
                size = dtype.get_size()
                if (
                    size in {16, 32}
                    and dtype.element_type.get_canonical().kind.name == "FLOAT"
                ):
                    lanes = size // 4
            if not lanes:
                continue
            expression = raw[var.extent.start.offset : var.extent.end.offset].decode()
            line = raw[: var.extent.start.offset].count(b"\n") + 1
            calls.append(
                f"::isac_value_trace::values({_literal(side)},{line},"
                f"{_literal(var.spelling)},{_literal(expression)},"
                f"{index_name(node)},&{var.spelling},{lanes});"
            )
            sites.append(
                {
                    "kind": "variable",
                    "name": var.spelling,
                    "line": line,
                    "lanes": lanes,
                    "expression": expression,
                }
            )
        if calls:
            pos = node.extent.end.offset
            if raw[pos : pos + 1] == b";":
                pos += 1
            edits.append((pos, pos, "\n" + "\n".join(calls)))
    changed = raw
    for start, end, text in sorted(edits, reverse=True):
        changed = changed[:start] + text.encode() + changed[end:]
    return changed.decode(), sites


def parse_events(stderr):
    result = []
    for line in stderr.splitlines():
        if not line.startswith(MARKER):
            continue
        value = json.loads(line[len(MARKER) :])
        if not isinstance(value, dict) or value.get("kind") not in {
            "condition",
            "variable",
            "final",
        }:
            raise ValueError("Invalid native value trace event")
        if value.get("kind") != "condition":
            values, bits = value.get("values"), value.get("uint32_hex")
            if (
                not isinstance(values, list)
                or not isinstance(bits, list)
                or not 1 <= len(values) == len(bits) <= 8
                or not all(isinstance(x, str) for x in values)
            ):
                raise ValueError("Native floats must remain strings")
            if not all(
                isinstance(x, str) and re.fullmatch(r"[0-9a-f]{8}", x) for x in bits
            ):
                raise ValueError("Invalid native object representation")
        elif type(value.get("value")) is not bool:
            raise ValueError("Native condition must remain boolean")
        result.append(value)
    return result


def _clean(text):
    return re.sub(r"(?m)^\s*#\s*include[^\n]*\n", "", text)


def _replace_unit(unit, old, new, instrumented=False):
    clean = _clean(old)
    if unit["code"].count(clean) != 1:
        raise ValueError("Trusted translation-unit content changed")
    return {
        **unit,
        "code": (CPP_HELPERS if instrumented else "")
        + unit["code"].replace(clean, _clean(new), 1),
    }


def _final_outputs(wrapper):
    anchor = "Observation oa=call_reference(a,n,offset),ob=call_candidate(b,n,offset);"
    if wrapper.count(anchor) != 1:
        raise ValueError("Trusted TSVC invocation changed")
    addition = r"""
    {const char* trace_names[]={"a","b","c","d","e","x"};
    for(int k=0;k<6;++k){int count=std::min(n,8);
      ::isac_value_trace::values("reference",0,trace_names[k],"final buffer",offset,
        a.arrays[k].data()+offset,count,"final");
      ::isac_value_trace::values("candidate",0,trace_names[k],"final buffer",offset,
        b.arrays[k].data()+offset,count,"final");}}
"""
    return CPP_HELPERS + wrapper.replace(anchor, anchor + addition)


def trace_coverage(report, side):
    """Require actual records for every AST-selected site; never infer missing values."""
    sites = report.get("trace_sites")
    if not isinstance(sites, list) or not sites:
        return {"complete": False, "reason": "no_selected_trace_sites", "missing": []}
    events = [e for e in report.get("events", []) if e.get("side") == side]
    variables = [e for e in events if e.get("kind") == "variable"]
    first_index = variables[0].get("index") if variables else None
    missing = []
    for site in sites:
        matches = [
            e
            for e in events
            if e.get("kind") == site.get("kind")
            and e.get("line") == site.get("line")
            and e.get("expression") == site.get("expression")
        ]
        if site.get("kind") == "variable":
            matches = [
                e
                for e in matches
                if e.get("name") == site.get("name")
                and (side != "CANDIDATE" or e.get("index") == first_index)
                and isinstance(e.get("values"), list)
                and isinstance(e.get("uint32_hex"), list)
                and len(e["values"]) == len(e["uint32_hex"]) == site.get("lanes")
            ]
        elif site.get("kind") == "condition":
            matches = [e for e in matches if type(e.get("value")) is bool]
        else:
            matches = []
        if not matches:
            missing.append(site)
    return {
        "complete": not missing,
        "reason": "observed_all_selected_sites" if not missing else "missing_trace_sites",
        "first_candidate_index": first_index if side == "CANDIDATE" else None,
        "missing": missing,
    }


def summarize(reports, recipe):
    fidelity = {
        side: all(
            any(
                r.get("compiler") == name
                and r.get("pair") == side + "_fidelity"
                and r.get("valid") is True
                for r in reports
            )
            for name in ("GCC", "Clang")
        )
        for side in ("source", "candidate")
    }
    passed = all(fidelity.values())
    baseline_complete = all(
        any(
            r.get("compiler") == name
            and r.get("pair") == "baseline"
            and r.get("compiled")
            and (r.get("replay") or {}).get("version") == "input_snapshot_v1"
            and any(e.get("kind") == "final" for e in r.get("events", []))
            for r in reports
        )
        for name in ("GCC", "Clang")
    )
    coverage = [
        {
            "compiler": r.get("compiler"),
            "pair": r.get("pair"),
            **trace_coverage(
                r, "SOURCE" if r.get("pair") == "source_fidelity" else "CANDIDATE"
            ),
        }
        for r in reports
        if r.get("pair") in {"source_fidelity", "candidate_fidelity"}
    ]
    trace_complete = (
        baseline_complete
        and len(coverage) == 4
        and all(c["complete"] for c in coverage)
        and not any(r.get("trace_parse_error") for r in reports)
    )
    feedback = None
    if passed and trace_complete:
        baseline = next(
            r for r in reports if r["compiler"] == "GCC" and r["pair"] == "baseline"
        )
        source = next(
            r for r in reports if r["compiler"] == "GCC" and r["pair"] == "source_fidelity"
        )
        candidate = next(
            r
            for r in reports
            if r["compiler"] == "GCC" and r["pair"] == "candidate_fidelity"
        )
        replay = baseline.get("replay") or {}
        offset = recipe.get("offset", 0)
        buffers = {}
        for name, buffer in replay.get("buffers", {}).items():
            if name not in {"a", "b", "c", "d", "e", "x"}:
                continue
            buffers[name] = {
                key: buffer.get(key, [])[offset : offset + 8]
                for key in ("values", "object_bytes_hex")
            }
        variables = [e for e in candidate["events"] if e["kind"] == "variable"]
        first_index = variables[0].get("index") if variables else None
        variables = [e for e in variables if e.get("index") == first_index]
        feedback = {
            "compiler": "GCC",
            "byte_order": replay.get("byte_order"),
            "representation": {
                "object_bytes_hex": "Memory-order bytes in the recorded byte_order",
                "uint32_hex": "Native uint32 bit word copied from each float lane",
                "values": "Native C++ decimal strings; no Python floating-point evaluation",
            },
            "input_recipe": recipe,
            "initial_buffers": buffers,
            "source_conditions": [e for e in source["events"] if e["kind"] == "condition"],
            "candidate_values": [
                {k: e[k] for k in ("line", "name", "expression", "index")}
                | {
                    "lane0": {"decimal": e["values"][0], "uint32_hex": e["uint32_hex"][0]},
                    "lane_count": len(e["values"]),
                    "uint32_hex": e["uint32_hex"],
                }
                for e in variables
            ],
            "outputs": [
                e for e in baseline["events"] if e["kind"] == "final" and e["name"] == "a"
            ],
            "fidelity": fidelity,
            "scope": (
                "Runtime observations only; diagnostic code is never a candidate or proof"
            ),
        }
    return {
        "status": (
            "traced"
            if passed and trace_complete
            else "fidelity_failed"
            if not passed
            else "trace_failed"
        ),
        "fidelity_passed": passed,
        "trace_complete": trace_complete,
        "trace_coverage": coverage,
        "fidelity": fidelity,
        "feedback": feedback,
        "compiled": len(reports) == 6 and all(r.get("compiled") for r in reports),
        "experiments_executed": int(any(r.get("runtime_invocations", 0) for r in reports)),
        "compiler_invocations": sum(r.get("compiler_invocations", 0) for r in reports),
        "runtime_invocations": sum(r.get("runtime_invocations", 0) for r in reports),
        "compile_seconds": sum(r.get("compile_seconds", 0) for r in reports),
        "experiment_seconds": sum(r.get("experiment_seconds", 0) for r in reports),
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
                units[0] = _replace_unit(units[0], source, candidate)
                units[1] = _replace_unit(units[1], candidate, candidate_instrumented, True)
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
