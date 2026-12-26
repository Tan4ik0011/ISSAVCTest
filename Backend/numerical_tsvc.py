"""Split-TU TSVC differential tests with immutable per-mode compiler flags.

The model body is never rewritten. Only the trusted harness/declarations differ.
No LTO and no fast-math link flags: special-value checks stay observable.
"""

import re
import shutil

from .benchmarker import BenchmarkStageError, CompilerConfig
from .generated_tsvc import (
    build_wrapper,
    measurement_protocol,
    record_measurement,
    verification_cases,
)
from .numerical_contract import validate
from .tsvc_context import source_case, split_context
from .tsvc_storage import wrapper_with_globals


def globalize(text):
    for before, after in {
        "real_t *a, *b, *c, *d, *e, *x;": "alignas(64) real_t a[32000],b[32000],c[32000],d[32000],e[32000],x[32000];",
        "real_t (*aa)[LEN_2D], (*bb)[LEN_2D], (*cc)[LEN_2D], (*tt)[LEN_2D];": "alignas(64) real_t aa[LEN_2D][LEN_2D],bb[LEN_2D][LEN_2D],cc[LEN_2D][LEN_2D],tt[LEN_2D][LEN_2D];",
        "real_t *flat_2d_array;": "alignas(64) real_t flat_2d_array[LEN_2D*LEN_2D];",
        "int *indx;": "alignas(64) int indx[32000];",
    }.items():
        text = text.replace(before, after)
    return text


def declarations(source, globals=False):
    import clang.cindex as c

    from .analyzer import setup_clang

    setup_clang()
    prefix = split_context(source)[0]
    name = "numerical-declarations.cpp"
    raw = prefix.encode()
    tu = c.Index.create().parse(
        name, args=["-x", "c++", "-std=c++17"], unsaved_files=[(name, prefix)]
    )
    output = []
    for node in tu.cursor.get_children():
        if not node.location.file or node.location.file.name != name:
            continue
        text = raw[node.extent.start.offset : node.extent.end.offset].decode()
        if node.kind == c.CursorKind.FUNCTION_DECL:
            body = next(
                (n for n in node.get_children() if n.kind == c.CursorKind.COMPOUND_STMT),
                None,
            )
            if body:
                text = raw[node.extent.start.offset : body.extent.start.offset].decode()
        elif node.kind == c.CursorKind.VAR_DECL and not text.lstrip().startswith(
            "constexpr"
        ):
            text = "extern " + text
            if globals:
                if node.spelling in {"a", "b", "c", "d", "e", "x", "flat_2d_array"}:
                    text = f"extern real_t {node.spelling}[{65536 if node.spelling == 'flat_2d_array' else 32000}]"
                elif node.spelling in {"aa", "bb", "cc", "tt"}:
                    text = f"extern real_t {node.spelling}[LEN_2D][LEN_2D]"
                elif node.spelling == "indx":
                    text = "extern int indx[32000]"
        output.append(text + ";")
    output.append(f"float {source_case(source)['id']}(int,void*);")
    return "\n".join(output)


def prepared_wrapper(
    original,
    candidate,
    case,
    engine,
    numerical,
    *,
    globals=False,
    independent_specials=False,
    public_replay=False,
):
    validate(numerical)
    wrapper = (
        wrapper_with_globals(
            original,
            candidate,
            case,
            engine,
            independent_specials=independent_specials,
            public_replay=public_replay,
        )
        if globals
        else build_wrapper(
            original,
            candidate,
            case,
            engine,
            independent_specials=independent_specials,
            public_replay=public_replay,
        )
    )
    clean = lambda text: re.sub(r"(?m)^\s*#\s*include[^\n]*\n", "", text)
    block = (
        "namespace reference {\n"
        + clean(original)
        + "\n}\nnamespace candidate {\n"
        + clean(candidate)
        + "\n}\n"
    )
    if globals:
        block = globalize(block)
    assert wrapper.count(block) == 1
    decl = declarations(original, globals)
    wrapper = wrapper.replace(
        block,
        "namespace reference {\n" + decl + "\n}\nnamespace candidate {\n" + decl + "\n}\n",
    )
    exact = "bool same(float a,float b) {if(std::isnan(a)&&std::isnan(b))return true;return a==b&&(a!=0||std::signbit(a)==std::signbit(b));}"
    comparator = """double numerical_abs=0,numerical_rel=0,numerical_scaled=0;unsigned long long numerical_samples=0,special_mismatches=0;
bool same(float a,float b) {
  if(std::isnan(a)){bool ok=std::isnan(b);special_mismatches+=!ok;return ok;}
  if(std::isnan(b)){++special_mismatches;return false;}
  if(std::isinf(a)){bool ok=std::isinf(b)&&std::signbit(a)==std::signbit(b);special_mismatches+=!ok;return ok;}
  if(!std::isfinite(b)){++special_mismatches;return false;}
  double error=std::fabs(double(a)-double(b));++numerical_samples;
  double allowed=ATOL+RTOL*std::fabs(double(a));
  numerical_abs=std::max(numerical_abs,error);
  if(a!=0)numerical_rel=std::max(numerical_rel,error/std::fabs(double(a)));
  numerical_scaled=std::max(numerical_scaled,allowed>0?error/allowed:(error==0?0.0:1.7976931348623157e308));
  if(a==0){bool ok=b==0&&std::signbit(a)==std::signbit(b);special_mismatches+=!ok;return ok;}
  return error<=allowed;
}""".replace("ATOL", repr(numerical["atol"])).replace("RTOL", repr(numerical["rtol"]))
    assert wrapper.count(exact) == 1
    wrapper = wrapper.replace(exact, comparator)
    wrapper = wrapper.replace(
        '<<" 0 0 0 0 first_buffer="', '<<" "<<numerical_abs<<" 0 0 0 first_buffer="'
    )
    marker = '<<"\\n";return 0;'
    metrics = '<<" numerical_max_rel="<<numerical_rel<<" numerical_max_scaled="<<numerical_scaled<<" numerical_samples="<<numerical_samples<<" special_mismatches="<<special_mismatches'
    assert wrapper.count(marker) == 1
    wrapper = wrapper.replace(marker, metrics + marker)
    wrapper = wrapper.replace(
        '<<"__HPC_RESULT__ 1 0 0 "', '<<"__HPC_RESULT__ 1 0 "<<numerical_abs<<" "'
    )
    wrapper = wrapper.replace(
        '<<" first_buffer=none\\n";', '<<" first_buffer=none"' + metrics + '<<"\\n";'
    )
    includes = "".join(
        f"#include <{h}>\n"
        for h in sorted(
            set(re.findall(r"(?m)^\s*#\s*include\s*<([^>]+)>\s*$", original + candidate))
        )
    )
    units = [
        {"code": includes + "namespace " + owner + " {\n" + clean(code) + "\n}\n"}
        for owner, code in (("reference", original), ("candidate", candidate))
    ]
    if globals:
        for unit in units:
            unit["code"] = globalize(unit["code"])
    return wrapper, units


def execute(
    engine,
    original,
    candidate,
    case,
    config,
    numerical,
    args,
    ids,
    *,
    timing=False,
    globals=False,
    relaxed_reference=False,
    independent_specials=False,
    public_replay=False,
):
    numerical = validate(numerical)
    wrapper, units = prepared_wrapper(
        original,
        candidate,
        case,
        engine,
        numerical,
        globals=timing or globals,
        independent_specials=independent_specials,
        public_replay=public_replay,
    )
    extra = tuple(
        f
        for f in config.flags
        if f.startswith(("-fsanitize=", "-fno-sanitize-recover="))
        or f in {"-fno-omit-frame-pointer", "-fno-pie", "-no-pie"}
    )
    reference_key = "speed_baseline_flags" if relaxed_reference else "reference_flags"
    units[0]["flags"] = (*numerical[reference_key], *extra)
    units[1]["flags"] = (*numerical["candidate_flags"], *extra)
    checked = CompilerConfig(
        config.name, config.executable, (*numerical["checker_flags"], *extra)
    )
    row = engine._compile_and_run(
        wrapper,
        checked,
        shutil.which(config.executable),
        run_arguments=args,
        run_case_ids=ids,
        measure_performance=timing,
        translation_units=units,
    )
    return {
        **record_measurement(row, engine, timing),
        "compiler_flags": {
            "reference": list(units[0]["flags"]),
            "candidate": list(units[1]["flags"]),
            "checker": list(checked.flags),
        },
    }


def summary(rows):
    cases = [
        c
        for r in rows
        for c in r.get("cases", [])
        if c.get("case_id") is not None and c.get("case_id") != "same_relaxation_storage"
    ]
    return {
        "max_abs_error": max((c.get("max_abs_diff", 0.0) for c in cases), default=0.0),
        "max_rel_error": max((c.get("numerical_max_rel", 0.0) for c in cases), default=0.0),
        "max_normalized_error": max(
            (c.get("numerical_max_scaled", 0.0) for c in cases), default=0.0
        ),
        "special_mismatches": sum(c.get("special_mismatches", 0) for c in cases),
        "comparisons": sum(c.get("numerical_samples", 0) for c in cases),
    }


def run(
    engine,
    original,
    candidate,
    harness,
    numerical,
    on_progress=None,
    *,
    heldout_count=None,
    seed=28592171,
    measure_performance=True,
    independent_specials=False,
    baseline=False,
):
    numerical = validate(numerical)
    case = source_case(original)
    progress = on_progress or (lambda stage: None)
    public_replay = heldout_count is None
    cases = verification_cases(case, heldout_count, seed)
    if independent_specials:
        arrays = ("a", "b", "c", "d", "e", "x", "aa", "bb", "cc", "tt", "flat_2d_array")
        cases = [
            (
                f"isolated_{kind}_{array}",
                [str(max(280, case["minimum_n"])), "3", "101", str(6 + j * 11 + i), "2"],
            )
            for j, kind in enumerate(("nan", "posinf", "neginf", "negzero"))
            for i, array in enumerate(arrays)
        ]
    args = [v for _, v in cases]
    ids = [k for k, _ in cases]
    reports = []
    sanitizers = []
    speed_baseline = []
    global_checks = []
    configs = [
        CompilerConfig("g++ " + n, "g++", f) for n, f in engine.sanitizer_flags
    ] + list(engine.configs)
    common = {
        "harness_contract": {**harness, "numerical_contract": numerical},
        "numerical_contract": numerical,
        "verification_matrix": {
            "kind": "tsvc151_" + numerical["mode"] + "_split_tu",
            "case_ids": ids,
            "floating_point_policy": "exact"
            if numerical["mode"] == "strict"
            else "tolerance",
            "numerical_mode": numerical["mode"],
            "verified": False,
        },
        "measurement_protocol": {
            **measurement_protocol(engine, measure_performance),
            "numerical_baseline_protocol": "strict_oracle_same_contract_baseline_v1",
            "benchmark_storage": "original_global_arrays" if measure_performance else None,
            "restore_outside_timer": True,
            "samples": engine.performance_samples,
            "pairs_alternate_order": True,
            "reference_flags": list(numerical["reference_flags"]),
            "candidate_flags": list(numerical["candidate_flags"]),
            "speed_baseline_flags": list(numerical["speed_baseline_flags"]),
            "checker_flags": list(numerical["checker_flags"]),
            "no_lto": True,
            "original_global_strict_oracle_check": True,
            "public_input_replay_enabled": public_replay,
        },
    }
    try:
        for index, config in enumerate(configs):
            progress(config.name)
            row = execute(
                engine,
                original,
                candidate,
                case,
                config,
                numerical,
                args,
                ids,
                independent_specials=independent_specials,
                public_replay=public_replay,
            )
            if index < 2:
                sanitizers.append(row)
                if not row["valid"] and not baseline:
                    return {
                        **common,
                        "success": True,
                        "validation_passed": False,
                        "failure_stage": "sanitizer_correctness",
                        "sanitizers": sanitizers,
                        "results": reports,
                        "numerical_error": summary(sanitizers),
                    }
            else:
                progress(config.name + ": speed_baseline_contract")
                base = execute(
                    engine,
                    original,
                    original,
                    case,
                    config,
                    numerical,
                    args,
                    ids,
                    independent_specials=independent_specials,
                    public_replay=public_replay,
                )
                speed_baseline.append(base)
                # Global arrays expose different alias/alignment facts to the
                # optimizer. Check both kernels against the strict global
                # oracle; passing a pointer-bound wrapper is insufficient.
                progress(config.name + ": original_global_strict_oracle")
                global_args = [[arg[0], "0", *arg[2:]] for arg in args]
                global_ids = ["original_global_" + case_id for case_id in ids]
                global_candidate = execute(
                    engine,
                    original,
                    candidate,
                    case,
                    config,
                    numerical,
                    global_args,
                    global_ids,
                    globals=True,
                    independent_specials=independent_specials,
                    public_replay=public_replay,
                )
                global_baseline = execute(
                    engine,
                    original,
                    original,
                    case,
                    config,
                    numerical,
                    global_args,
                    global_ids,
                    globals=True,
                    independent_specials=independent_specials,
                    public_replay=public_replay,
                )
                global_checks.append(
                    {
                        "config": config.name,
                        "candidate": global_candidate,
                        "baseline": global_baseline,
                    }
                )
                speed_baseline.append(global_baseline)
                candidate_valid = row["valid"] and global_candidate["valid"]
                baseline_valid = base["valid"] and global_baseline["valid"]
                row = {
                    **row,
                    "valid": candidate_valid,
                    "candidate_contract_passed": candidate_valid,
                    "speed_baseline_contract_passed": baseline_valid,
                    "cases": row["cases"] + global_candidate["cases"],
                }
                if measure_performance and row["valid"]:
                    # Separately establish that the same-contract compiler
                    # baseline itself obeys the strict oracle's contract.
                    progress(config.name + ": original_global_storage_timing")
                    measured = execute(
                        engine,
                        original,
                        candidate,
                        case,
                        config,
                        numerical,
                        [["32000", "0", "17", "0", "0", str(getattr(engine, "measurement_order_phase", 1))]],
                        ["same_relaxation_storage"],
                        timing=True,
                        relaxed_reference=True,
                        public_replay=public_replay,
                    )
                    row = {
                        **measured,
                        "valid": candidate_valid and measured["valid"] and baseline_valid,
                        "candidate_contract_passed": candidate_valid,
                        "speed_baseline_contract_passed": baseline_valid,
                        "cases": row["cases"] + measured["cases"],
                        "baseline_error": summary([base, global_baseline]),
                    }
                    row["timing_protocol"] = common["measurement_protocol"][
                        "timing_protocol"
                    ]
                    common["measurement_protocol"]["actual_sample_counts"][config.name] = (
                        row.get("sample_count")
                    )
                reports.append(row)
    except BenchmarkStageError as exc:
        return {
            **common,
            "success": False,
            "validation_passed": False,
            "failure_stage": exc.stage,
            "error": str(exc),
            "execution_failure": exc.details,
            "results": reports,
            "sanitizers": sanitizers,
        }
    valid = all(
        r.get("candidate_contract_passed", r["valid"]) for r in reports + sanitizers
    )
    if baseline:
        # Analysis needs a valid strict source, even when relaxed compiler
        # output fails the declared contract. Generation may repair that case.
        from .generated_tsvc import run_tsvc_job

        strict = run_tsvc_job(
            engine,
            original,
            original,
            harness,
            heldout_count=heldout_count,
            seed=seed,
            measure_performance=False,
        )
        valid = strict.get("validation_passed") is True
        common["strict_source_baseline"] = strict
    common["verification_matrix"]["verified"] = valid
    common["speed_baseline_contract_passed"] = (
        all(r["valid"] for r in speed_baseline) if speed_baseline else None
    )
    return {
        **common,
        "success": True,
        "validation_passed": valid,
        "failure_stage": None if valid else "correctness",
        "results": reports,
        "sanitizers": sanitizers,
        "speed_baseline_checks": speed_baseline,
        "original_global_contract_checks": global_checks,
        "numerical_error": summary(reports + sanitizers),
    }
