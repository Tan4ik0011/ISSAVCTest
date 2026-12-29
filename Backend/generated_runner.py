"""Run generated functions under the existing isolated numerical harness."""
from __future__ import annotations

import copy
import os
import re
import tempfile
from dataclasses import asdict, replace
from pathlib import Path

from .benchmarker import CompilerConfig
from .candidate_patch import harness_contract, validate_candidate
from .compiler_report import CompilerReportEngine
from .egunov_compiler_cost import parse_gcc_cost_models
from .vector_verification_matrix import (default_vector_verification_matrix, FloatingPointPolicy,
                                         VerificationInputCase, OverlapMode)

FLAGS = ("-O3", "-mavx2", "-std=c++17", "-ffp-contract=off", "-fopenmp-simd")


def compiler_evidence(engine, source, flags=None):
    flags=tuple(flags or FLAGS)
    reports = CompilerReportEngine(sandbox_uid=engine.sandbox_uid, sandbox_gid=engine.sandbox_gid)
    reports.compilers = [
        ("GCC", "g++", (*flags, "-fopt-info-vec-all")),
        ("Clang", "clang++", (*flags, "-Rpass=loop-vectorize", "-Rpass-missed=loop-vectorize")),
    ]
    remarks = [asdict(r) for r in reports.analyze(source)]
    # Inspect this function's object assembly, not the benchmark wrapper/stdlib.
    with tempfile.TemporaryDirectory(prefix="qwen-assembly-") as folder:
        directory = Path(folder)
        if engine.sandbox_uid is not None and os.name == "posix":
            os.chown(directory, engine.sandbox_uid, engine.sandbox_gid)
        src, assembly, dump = directory / "candidate.cpp", directory / "candidate.s", directory / "cost.txt"
        src.write_text(source, encoding="utf-8")
        src.chmod(0o644)
        process = engine._run_process(
            ["g++", *flags, "-S", f"-fdump-tree-vect-details={dump}", str(src), "-o", str(assembly)],
            cwd=directory, timeout=engine.compile_timeout, memory_limit=768 * 1024 * 1024,
            cpu_limit=engine.compile_timeout)
        text = assembly.read_text() if assembly.exists() else ""
        from .tsvc_context import split_context
        if split_context(source):
            # Immutable helpers must not supply the candidate's SIMD evidence.
            from .candidate_patch import function_contract
            _, target, _ = function_contract(source)
            symbol = re.escape(target.mangled_name)
            match = re.search(r'(?m)^'+symbol+r':\s*\n(.*?)^\s*\.size\s+'+symbol+r'\s*,',text,re.S)
            text = match[1] if match else ''
        # Packed arithmetic/data movement with vector registers; scalar vaddsd is excluded.
        instructions = [line.strip() for line in text.splitlines()
                        if re.search(r"\b(?:v?(?:add|sub|mul|div|min|max|sqrt|mov|blend|cmp|and|or|xor|unpck)[a-z0-9]*p[sd]|v?p[a-z0-9]+|v(?:insert|extract|perm|broadcast)[a-z0-9]+)\b", line)
                        and re.search(r"%[xy]mm\d+", line)]
        compute_operations = [line.strip() for line in text.splitlines()
            if re.search(r"%[xy]mm\d+", line) and
            re.search(r"\bv?(?:add|sub|mul|div|min|max|sqrt|blend|cmp)[a-z0-9_]*p[sd]\b", line)]
        if '-mfma' in flags:
            fma=[line.strip() for line in text.splitlines() if re.search(r'%[xy]mm\d+',line) and re.search(r'\bv(?:fmadd|fmsub|fnmadd|fnmsub)[a-z0-9_]*p[sd]\b',line)]
            compute_operations+=fma
        data_operations = [line.strip() for line in text.splitlines()
            if re.search(r"%[xy]mm\d+", line) and (
                re.search(r"\bv?(?:add|sub|mul|div|min|max|sqrt|blend|cmp)[a-z0-9]*p[sd]\b", line)
                or re.search(r"\bv?mov(?:[au]|nt)p[sd]\b", line) and '(' in line
                or re.search(r"\bv?broadcast[a-z0-9]+\b", line))]
        models = parse_gcc_cost_models(dump.read_text(errors="replace")) if dump.exists() else []
        if '-mfma' in flags:data_operations+=fma;instructions+=fma
        return {"reports": remarks, "gcc_cost_models": models,
                "packed_simd_present": bool(instructions), "packed_instruction_count": len(instructions),
                "packed_data_operation_count": len(data_operations), "packed_data_operation_examples": data_operations[:24],
                "packed_compute_operation_count": len(compute_operations), "packed_compute_operation_examples": compute_operations[:24],
                "assembly_examples": instructions[:24], "assembly_compile_ok": process.returncode == 0,
                "scope": "instructions present in target compiled function (immutable helpers excluded); runtime path is not inferred",
                "flags": list(flags)}


def run_generated_job(base_engine, original, candidate, on_progress=None, *, verification_profile="standard",numerical_contract=None,baseline=False,measurement_phase=None):
    if verification_profile not in {"standard", "tsvc1d_v1", "tsvc151_v1"}:
        raise ValueError("Unsupported generated verification profile")
    contract = harness_contract(original)
    if numerical_contract is not None:
        from .numerical_contract import validate
        validate(numerical_contract)
        if verification_profile != 'tsvc151_v1' or contract.get('kind') != 'tsvc_context':
            raise ValueError('Numerical tolerance requires the pinned TSVC151 adapter')
    if verification_profile == 'tsvc151_v1' and contract.get('kind') != 'tsvc_context':
        raise ValueError('TSVC151 profile requires an unchanged pinned TSVC source environment')
    validate_candidate(original, original, numerical_contract=numerical_contract)
    validate_candidate(original, candidate, numerical_contract=numerical_contract)
    engine = copy.copy(base_engine)
    if measurement_phase is not None:
        if type(measurement_phase) is not int or measurement_phase not in {0, 1} or verification_profile != 'tsvc151_v1':
            raise ValueError('Measurement phase requires TSVC151 and integer 0 or 1')
        engine.measurement_order_phase = measurement_phase
    engine.configs = (CompilerConfig("GCC -O3", "g++", FLAGS), CompilerConfig("Clang -O3", "clang++", FLAGS))
    engine.sanitizer_flags = tuple((name, tuple(f for f in flags if not f.startswith("-march=") and not f.startswith("-fopenmp"))
                                  + ("-mavx2", "-ffp-contract=off")) for name, flags in engine.sanitizer_flags)
    if contract.get('kind') == 'tsvc_context':
        if verification_profile != 'tsvc151_v1':
            raise ValueError('Pinned TSVC environment requires the TSVC151 verification profile')
        from .generated_tsvc import run_tsvc_job
        if numerical_contract:
            from .numerical_contract import validate
            from .numerical_tsvc import run
            validate(numerical_contract)
            result=run(engine,original,candidate,contract,numerical_contract,on_progress,baseline=baseline)
        else:
            result = run_tsvc_job(engine, original, candidate, contract, on_progress)
        if result.get('validation_passed') is True:
            (on_progress or (lambda stage: None))('compiler_evidence')
            result['compiler_feedback'] = compiler_evidence(engine, candidate,numerical_contract['candidate_flags'] if numerical_contract else None)
        return result
    if contract.get("kind") == "matrix_dot_update":
        if verification_profile != "standard":
            raise ValueError("TSVC1D profile requires a one-dimensional source")
        from .generated_matrix import run_matrix_job
        result = run_matrix_job(engine, original, candidate, contract, on_progress)
        result["harness_contract"] = contract
        result["flags"] = list(FLAGS)
        result["benchmark_geometry"] = contract["benchmark_geometry"]
        if result.get("validation_passed") is True:
            (on_progress or (lambda stage: None))("compiler_evidence")
            result["compiler_feedback"] = compiler_evidence(engine, candidate)
        return result
    width = 4 if contract["pointers"][0][0] == "double" else 8
    matrix = default_vector_verification_matrix(width, floating_point_policy=FloatingPointPolicy.EXACT, max_ulp=None)
    matrix = replace(matrix, inputs=tuple(c for c in matrix.inputs if c.case_id not in {"leading_dimension", "constant_stride"}))
    extended = tuple(VerificationInputCase(f"size_{n}_extended", n, 0, OverlapMode.NONE)
                     for n in (31, 32, 33, 65, 257))
    offsets = tuple(VerificationInputCase(f"offset_{offset}_extended", 67, offset, OverlapMode.NONE)
                    for offset in range(1, width))
    special = VerificationInputCase("special_fp_extended", 67, 0, OverlapMode.NONE,
                                    special_values=("+0", "-0", "nan", "+inf", "-inf", "denormal"))
    matrix = replace(matrix, inputs=(*matrix.inputs, *extended, *offsets, special))
    aliases = tuple(VerificationInputCase(f"alias_{mode.value}_{distance}_{n}_extended", n, 0, mode,
                    expected_path="fallback", overlap_distance=distance, data_seed=29)
                    for distance in sorted({2, 3, width, width + 1})
                    for n in (2 * width + 3, 67) for mode in (OverlapMode.FORWARD, OverlapMode.BACKWARD))
    seeds = tuple(VerificationInputCase(f"seed_{seed}_extended", 131, 0, OverlapMode.NONE, data_seed=seed)
                  for seed in (7, 29, 101))
    matrix = replace(matrix, inputs=(*matrix.inputs, *aliases, *seeds))
    benchmark_size=1024 * 1024
    if verification_profile == "tsvc1d_v1":
        matrix=tsvc_verification_matrix(width)
        benchmark_size=32000
        contract.update(verification_profile=verification_profile, benchmark_size=benchmark_size,
            size_domain="n >= 40 and n is divisible by 40; each disjoint TSVC array has exactly n elements",
            scope="Standalone TSVC1D computation with original positive multiple-of-40 sizes, tight buffers and recorded inputs")
    progress = on_progress or (lambda stage: None)
    result = engine.run(original, candidate, verification_matrix=matrix, on_progress=progress,
                        single_size_parameter=contract["size_parameter"], tight_size_arrays=verification_profile=="tsvc1d_v1",
                        benchmark_size=benchmark_size)
    result["harness_contract"] = contract
    result["flags"] = list(FLAGS)
    result["benchmark_size"] = benchmark_size
    if result.get("validation_passed") is True:
        progress("compiler_evidence")
        result["compiler_feedback"] = compiler_evidence(engine, candidate)
    return result


def tsvc_verification_matrix(width=8):
    matrix=default_vector_verification_matrix(width,floating_point_policy=FloatingPointPolicy.EXACT,max_ulp=None)
    sizes=tuple(VerificationInputCase(f"tsvc_size_{n}",n,0,OverlapMode.NONE)
                for n in (40,80,120,160,200,240,320,400,640,1280,32000))
    offsets=tuple(VerificationInputCase(f"tsvc_offset_{offset}",120,offset,OverlapMode.NONE) for offset in range(1,width))
    special=tuple(VerificationInputCase(f"tsvc_special_{n}",n,0,OverlapMode.NONE,
                    special_values=("+0","-0","nan","+inf","-inf","denormal")) for n in (40,120,320))
    seeds=tuple(VerificationInputCase(f"tsvc_seed_{seed}",200,0,OverlapMode.NONE,data_seed=seed) for seed in (7,29,101))
    return replace(matrix,inputs=(*sizes,*offsets,*special,*seeds))
