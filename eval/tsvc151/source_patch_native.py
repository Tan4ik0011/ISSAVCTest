"""Source-bound experiments inside the existing isolated TSVC runner only."""

from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.benchmarker import BenchmarkStageError, CompilerConfig
from Backend.candidate_patch import (
    PatchRejected,
    function_contract,
    function_digest,
    validate_candidate,
)
from Backend.numerical_contract import contract
from Backend.numerical_tsvc import prepared_wrapper
from Backend.tsvc_context import source_case
from eval.tsvc151.baseline import _engine
from eval.tsvc151.experiment_native import _compiler
from eval.tsvc151.source_patch_tools import (
    ARRAYS,
    digest,
    helper_hashes,
    identity,
    read,
    validate_request,
)

SANITIZERS = (
    "-fsanitize=address,undefined",
    "-fno-sanitize-recover=all",
    "-fno-omit-frame-pointer",
    "-fno-pie",
    "-no-pie",
)


def describe_source(source):
    _, fn, _ = function_contract(source)
    raw = source.encode()
    nodes = list(fn.walk_preorder())
    body = next(n for n in fn.get_children() if n.kind.name == "COMPOUND_STMT")
    chosen = [body] + [
        n for n in nodes if n.kind.name in {"FOR_STMT", "WHILE_STMT", "DO_STMT", "IF_STMT"}
    ]
    regions = []
    for node in chosen[:30]:
        start, end = node.extent.start.offset, node.extent.end.offset
        fields = {
            "source_sha256": digest(source),
            "start": start,
            "end": end,
            "kind": node.kind.name,
        }
        regions.append(
            {**fields, "region_id": identity(fields)[:24], "code": raw[start:end].decode()}
        )
    return {
        "source_sha256": digest(source),
        "regions": regions,
        "function": raw[fn.extent.start.offset : fn.extent.end.offset].decode(),
    }


def materialize(source, description, request):
    region = next(
        (r for r in description["regions"] if r["region_id"] == request["region_id"]), None
    )
    if region is None:
        raise ValueError("Unknown source region")
    raw = source.encode()
    candidate = (
        raw[: region["start"]] + request["replacement"].encode() + raw[region["end"] :]
    )
    return (
        "".join("#include <" + h + ">\n" for h in request["headers"]) + candidate.decode()
    )


def probe_cases(case, explicit):
    legal = [
        n
        for n in (40, 80, 120, 160, 200, 280, 320, 440, 680, 1040, 2600, 5160, 10320, 32000)
        if n >= case["minimum_n"]
    ]
    n = legal[0]
    cases = []

    def add(name, size=n, offset=0, seed=17, profile=0, pattern=0, recipe=None):
        cases.append(
            {
                "input_id": name,
                "arguments": [
                    str(size),
                    str(offset),
                    str(seed),
                    str(profile),
                    str(pattern),
                ],
                "recipe": recipe
                or {
                    "n": size,
                    "offset": offset,
                    "seed": seed,
                    "profile": profile,
                    "index_pattern": pattern,
                    "arrays": {},
                },
            }
        )

    for size in legal[:2]:
        add(f"size_{size}", size=size)
    for offset in (1, 3, 7):
        add(f"offset_{offset}", offset=offset)
    for profile in range(1, 50):
        add(f"profile_{profile}", profile=profile)
    for pattern in (1, 2, 3, 4):
        add(f"indices_{pattern}", pattern=pattern)
    inputs = [
        (
            "joint_inactive_zero",
            {
                "n": n,
                "offset": 0,
                "seed": 17,
                "profile": 0,
                "index_pattern": 0,
                "arrays": {"a": "80000000", "b": "00000000", "c": "3f800000"},
            },
        ),
        (
            "joint_unary_zero",
            {
                "n": n,
                "offset": 0,
                "seed": 17,
                "profile": 0,
                "index_pattern": 0,
                "arrays": {
                    "a": "00000000",
                    "b": "00000000",
                    "c": "00000000",
                    "d": "80000000",
                    "e": "3f800000",
                },
            },
        ),
        *((f"explicit_{i}", row) for i, row in enumerate(explicit)),
    ]
    for i, (name, row) in enumerate(inputs):
        add(
            name,
            size=row["n"],
            offset=row["offset"],
            seed=row["seed"],
            profile=1000 + i,
            pattern=row["index_pattern"],
            recipe=row,
        )
    return cases


def inject_inputs(wrapper, cases):
    anchor = "State initial=input(n,offset,seed,profile,pattern),a=initial,b=initial;"
    main = "int main(int argc,char**argv){"
    if wrapper.count(anchor) != 1 or wrapper.count(main) != 1:
        raise ValueError("Trusted TSVC wrapper initialization changed")
    body = ["void source_patch_inputs(State& initial,int n,int offset,int profile){"]
    profiles = []
    for case in cases:
        actual_profile = int(case["arguments"][3])
        if actual_profile < 1000:
            continue
        row = case["recipe"]
        profiles.append(f"if(profile=={actual_profile})source_profile={row['profile']};")
        body.append(f"if(profile=={actual_profile}){{")
        for name, values in row["arrays"].items():
            index = ARRAYS.index(name)
            if isinstance(values, str):
                body.append(
                    f"for(int j=0;j<n;++j){{uint32_t bits=0x{values}u;"
                    f"std::memcpy(&initial.arrays[{index}][offset+j],&bits,4);}}"
                )
            else:
                bits = ",".join("0x" + v + "u" for v in values)
                body.append(
                    f"const uint32_t bits_{index}[]={{{bits}}};"
                    "for(int j=0;j<n;++j)"
                    f"std::memcpy(&initial.arrays[{index}][offset+j],&bits_{index}[j],4);"
                )
        body.append("}")
    body.append("}")
    setup = (
        "int source_profile=profile;"
        + "".join(profiles)
        + "State initial=input(n,offset,seed,source_profile,pattern);"
        + "source_patch_inputs(initial,n,offset,profile);State a=initial,b=initial;"
    )
    return wrapper.replace(main, "\n".join(body) + "\n" + main).replace(anchor, setup)


def classify(rows):
    errors = "\n".join(str(r.get("error", "")) for r in rows)
    if any(
        v in errors
        for v in ("AddressSanitizer", "UndefinedBehaviorSanitizer", "runtime error:")
    ):
        return (
            "reference_input_error"
            if any(r.get("runtime_error_origin") == "reference" for r in rows)
            else "memory_error"
        )
    if any(r.get("stage") == "compile" for r in rows):
        return "compile_failed"
    if any(r.get("error") for r in rows):
        return "experiment_failed"
    if len(rows) != 2 or not all(r.get("cases") for r in rows):
        return "experiment_failed"
    if any(
        "expected_case_count" in r and len(r["cases"]) != r["expected_case_count"]
        for r in rows
    ):
        return "experiment_failed"
    return (
        "no_counterexample"
        if all(r.get("valid") is True for r in rows)
        else "counterexample"
    )


def run_probe(source, candidate, case, request, output):
    try:
        diagnostics = validate_candidate(source, candidate)
    except PatchRejected as error:
        return {
            "status": "policy_rejected",
            "executed": False,
            "error": str(error),
            "reports": [],
        }
    if function_digest(source) == function_digest(candidate):
        return {
            "status": "non_distinguishing_hypothesis",
            "executed": False,
            "proof": False,
            "error": "Replacement has the same target-function tokens as SOURCE. "
            "Propose a concrete change rather than comments or formatting.",
            "reports": [],
        }
    engine = _engine()
    numerical = contract("strict")
    wrapper, units = prepared_wrapper(
        source,
        candidate,
        case,
        engine,
        numerical,
        independent_specials=True,
        public_replay=True,
    )
    cases = probe_cases(case, request["inputs"])
    wrapper = inject_inputs(wrapper, cases)
    (output / "wrapper.cpp").write_text(wrapper, encoding="utf-8")
    write_json(output / "input-cases.json", cases)
    reports = []
    for name, executable in (("GCC", "g++"), ("Clang", "clang++")):
        found, version = _compiler(executable)
        for i, key in enumerate(("reference_flags", "candidate_flags")):
            units[i]["flags"] = (*numerical[key], *SANITIZERS)
        config = CompilerConfig(
            name + " ASan", executable, (*numerical["checker_flags"], *SANITIZERS)
        )
        try:
            report = engine._compile_and_run(
                wrapper,
                config,
                found,
                run_arguments=[c["arguments"] for c in cases],
                run_case_ids=[c["input_id"] for c in cases],
                measure_performance=False,
                translation_units=units,
            )
            report = {
                "compiler": name,
                "version": version,
                "executable": found,
                "expected_case_count": len(cases),
                "flags": {
                    "reference": list(units[0]["flags"]),
                    "candidate": list(units[1]["flags"]),
                    "checker": list(config.flags),
                },
                **report,
            }
            for result in report.get("cases", []):
                if result.get("valid") is False:
                    exact = next(c for c in cases if c["input_id"] == result["case_id"])
                    result["source_input_recipe"] = exact["recipe"]
            reports.append(report)
        except BenchmarkStageError as error:
            location = re.search(r"\b(reference|candidate)::", str(error))
            reports.append(
                {
                    "compiler": name,
                    "version": version,
                    "executable": found,
                    "flags": {
                        "reference": list(units[0]["flags"]),
                        "candidate": list(units[1]["flags"]),
                        "checker": list(config.flags),
                    },
                    "valid": False,
                    "error": str(error),
                    "stage": getattr(error, "stage", "unknown"),
                    "runtime_error_origin": location[1] if location else "unknown",
                }
            )
    status = classify(reports)
    witness = next(
        (
            {
                "compiler": r["compiler"],
                "case_id": c["case_id"],
                "counterexample": c.get("counterexample"),
                "input_recipe": c["source_input_recipe"],
            }
            for r in reports
            for c in r.get("cases", [])
            if c.get("valid") is False
        ),
        None,
    )
    concise = []
    for report in reports:
        name = report["compiler"]
        write_json(output / f"native-report-{name}.json", report)
        concise.append(
            {
                k: report[k]
                for k in (
                    "compiler",
                    "version",
                    "executable",
                    "flags",
                    "valid",
                    "error",
                    "stage",
                    "runtime_error_origin",
                )
                if k in report
            }
        )
        concise[-1].update(
            tested_cases=len(report.get("cases", [])), artifact=f"native-report-{name}.json"
        )
    return {
        "status": status,
        "executed": any(
            r.get("cases") or r.get("stage") in {"execute", "sanitizer"} for r in reports
        ),
        "proof": False,
        "claim": request["claim"],
        "reports": concise,
        "counterexample": witness,
        "diagnostics": diagnostics,
        "standard_and_explicit_cases": len(cases),
        "explicit_input_count": len(request["inputs"]),
        "scope": "Finite SOURCE-versus-patch checks in the actual TSVC environment. "
        "All existing observations retained. No timing or universal equivalence proof.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    if os.name != "posix" or os.environ.get("LLM_ENABLED") != "0":
        raise RuntimeError("Use the existing isolated runner entrypoint")
    request = read(output / "request.json")
    source = (output / "source.cpp").read_text(encoding="utf-8")
    case = source_case(source)
    binding = request["binding"]
    from Backend.evidence_study import implementation_hash

    if binding != {
        "source_sha256": digest(source),
        "case_id": case["id"],
        "helpers": helper_hashes(),
        "implementation": implementation_hash(),
    }:
        raise ValueError("Source or implementation binding differs in runner")
    description = describe_source(source)
    if request["action"] == "describe":
        result = description
    elif request["action"] == "hypothesis":
        patch = validate_request(request["patch"], case["minimum_n"])
        candidate = materialize(source, description, patch)
        (output / "candidate.cpp").write_bytes(candidate.encode())
        result = {
            **run_probe(source, candidate, case, patch, output),
            "source_sha256": digest(source),
            "candidate_sha256": digest(candidate),
        }
    else:
        raise ValueError("Unknown native source-patch action")
    write_json(
        output / "result.json",
        {**result, "binding": binding, "request_sha256": identity(request)},
    )


if __name__ == "__main__":
    main()
