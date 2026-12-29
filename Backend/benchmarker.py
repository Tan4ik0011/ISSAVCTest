from __future__ import annotations

import ctypes
import json
import math
import os
import re
import shutil
import signal
import subprocess
import tempfile
from .branch_verification import branch_probe, coverage_summary, scalar_values
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .benchmark_stats import (
    DEFAULT_MAX_SPEEDUP_CV,
    DEFAULT_PERFORMANCE_SAMPLES,
    summarize_paired_timings,
)
from .vector_verification_matrix import (
    FloatingPointPolicy,
    OverlapMode,
    VerificationInputCase,
    VerificationMatrix,
)

if os.name == "posix":
    import resource


class BenchmarkError(RuntimeError):
    pass


class BenchmarkPolicyError(BenchmarkError):
    pass


class BenchmarkStageError(BenchmarkError):
    """Failure attributed to one explicit P4 verification stage."""

    def __init__(self, stage: str, message: str, *, details=None):
        self.stage = stage
        self.details = details
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class CompilerConfig:
    name: str
    executable: str
    flags: tuple[str, ...]


def _supports_first_pointer_alias(sig: dict[str, object]) -> bool:
    """Whether another pointer may share the first pointer's storage."""
    pointers = sig.get("pointers", [])
    return bool(
        not sig.get("has_restrict")
        and len(pointers) > 1
        and any(dtype == pointers[0][0] for dtype, _name in pointers[1:])
    )


_BANNED_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bmain\s*\("), "a custom main function is not allowed"),
    (re.compile(r"\b(?:asm|__asm__?)\b"), "inline assembly is not allowed"),
    (
        re.compile(
            r"\b(?:system|popen|fork|vfork|exec\w*|dlopen|socket|connect|"
            r"fopen|freopen|open|ofstream|ifstream|filesystem)\b"
        ),
        "system, file, process, and network APIs are not allowed",
    ),
    (
        re.compile(r"\b(?:printf|puts|cout|cerr|clog)\b"),
        "console output is not allowed in benchmark kernels",
    ),
)

_ALLOWED_HEADERS = {
    "cstddef",
    "cstring",
    "cstdint",
    "immintrin.h",
    "simd",
    "experimental/simd",
}

_ALIAS_GUARD_MARKERS = (
    "ISSAVCT_ALIAS_GUARD_V1",
    "ISSAVCT_ALIAS_RANGE_PROOF_V1",
    "ISSAVCT_ALIAS_FAST_PATH",
    "ISSAVCT_ALIAS_FALLBACK_PATH",
)


def _instrument_alias_guard(code: str, *, checked_alias: bool = False) -> tuple[str, bool]:
    """Instrument a generated alias guard only inside the verifier wrapper.

    The production candidate remains counter-free.  The wrapper uses the two
    counters to prove that non-overlap and overlap test cases really executed
    the fast and scalar fallback branches respectively.
    """

    checked_markers = (
        "ISAC_CHECKED_ALIAS_GUARD_V1",
        "ISAC_CHECKED_ALIAS_FAST_PATH",
        "ISAC_CHECKED_ALIAS_FALLBACK_PATH",
    )
    if checked_alias:
        if any(marker in code for marker in _ALIAS_GUARD_MARKERS):
            raise BenchmarkPolicyError("mixed alias guard contracts")
        if [code.count(marker) for marker in checked_markers] != [1, 1, 2]:
            raise BenchmarkPolicyError("incomplete checked alias guard contract")
        fast = "/* ISAC_CHECKED_ALIAS_FAST_PATH */"
        fallback = "/* ISAC_CHECKED_ALIAS_FALLBACK_PATH */"
        if code.index(fast) >= code.index(fallback):
            raise BenchmarkPolicyError("checked alias guard branches are out of order")
        return code.replace(
            fast, fast + "\n        ++__issavct_alias_fast_path_hits;", 1
        ).replace(
            fallback, fallback + "\n    ++__issavct_alias_fallback_path_hits;"
        ), True
    if any(marker in code for marker in checked_markers):
        raise BenchmarkPolicyError("checked alias guard requires a validated plan")
    present = [marker in code for marker in _ALIAS_GUARD_MARKERS]
    if not any(present):
        return code, False
    if not all(present) or any(code.count(marker) != 1 for marker in _ALIAS_GUARD_MARKERS):
        raise BenchmarkPolicyError("incomplete or duplicated ISSAVCT alias guard contract")
    if not re.search(r"if\s*\(\s*_issavct_no_overlap\s*\)\s*\{", code):
        raise BenchmarkPolicyError("alias guard contract has no no-overlap dispatch")
    fast = "/* ISSAVCT_ALIAS_FAST_PATH */"
    fallback = "/* ISSAVCT_ALIAS_FALLBACK_PATH */"
    if code.index(fast) >= code.index(fallback):
        raise BenchmarkPolicyError("alias guard branches are out of order")
    instrumented = code.replace(
        fast,
        fast + "\n        ++__issavct_alias_fast_path_hits;",
        1,
    ).replace(
        fallback,
        fallback + "\n    ++__issavct_alias_fallback_path_hits;",
        1,
    )
    return instrumented, True

# Pointer type regex for signature parsing
_PTR_TYPES = r'(?:const\s+)?(double|float|int|short|char|long|size_t|unsigned|int8_t|int16_t|int32_t|int64_t|uint8_t|uint16_t|uint32_t|uint64_t)'

# Supported kernel signatures for benchmarking (informational).
# The parser extracts parameters dynamically — these are only for the error message.
_SUPPORTED_SIGNATURES: list[dict[str, object]] = [
    {"desc": "void <name>(double*, double*, int, int)"},
    {"desc": "void <name>(double*, double*, int)"},
    {"desc": "void <name>(double*, double*, int, int, int)"},
    {"desc": "void <name>(float*, float*, int, int)"},
    {"desc": "void <name>(float*, float*, int)"},
    {"desc": "void <name>(int*, int*, int)"},
    {"desc": "void <name>(int*, int*, int, int)"},
    {"desc": "double <name>(double*, int)"},
    {"desc": "double <name>(float*, int)"},
    {"desc": "void <name>(double*, double*, double*, int, int, int)"},
    {"desc": "<type> <name>(<type>*, …) — any ptr type, 1-4 pointers, up to 4 ints, 0-2 doubles"},
]


def _parse_kernel_sig(code: str) -> dict | None:
    """Parse a C++ kernel function signature and return structured metadata.

    Returns dict with keys:
        ``return_type`` — function return type (``"void"``, ``"double"``, ...)
        ``name``        — function name
        ``ptype``       — element type of pointer params (``"double"``, ``"float"``, ``"int"``, ...)
        ``pointers``    — list of ``(type, var_name)`` for each pointer param
        ``ints``        — list of ``(type, var_name)`` for each int param
        ``doubles``     — list of ``(type, var_name)`` for each scalar double param
    Returns ``None`` when the signature cannot be parsed or is unsupported.
    """
    m = re.search(
        r'\b('
        r'void|double|float|int|long|short|char|size_t|bool|unsigned|'
        r'int8_t|int16_t|int32_t|int64_t|uint8_t|uint16_t|uint32_t|uint64_t|auto'
        r')\s+(\w+)\s*\(([^)]+)\)',
        code,
    )
    if not m:
        return None
    return_type = m.group(1)
    name = m.group(2)
    raw = m.group(3)

    pointers: list[tuple[str, str]] = []
    ints: list[tuple[str, str]] = []
    doubles: list[tuple[str, str]] = []
    others: list[tuple[str, str]] = []
    parameters: list[tuple[str, str]] = []
    parameter_order: list[tuple[str, str]] = []
    ptype: str | None = None
    has_restrict = False
    struct_fields: dict[str, tuple[tuple[str, str], ...]] = {}

    for struct_match in re.finditer(
        r"\bstruct\s+(\w+)\s*\{(?P<body>[^{}]*)\}\s*;", code, re.DOTALL
    ):
        fields = tuple(
            (field.group(1), field.group(2))
            for field in re.finditer(
                r"\b(double|float|int|short|char|long|bool)\s+(\w+)\s*;",
                struct_match.group("body"),
            )
        )
        if fields:
            struct_fields[struct_match.group(1)] = fields

    for part in re.split(r',\s*', raw):
        part = part.strip()
        if not part:
            continue
        part = re.sub(r'\s*=\s*[^,)]+', '', part)

        # Pointer param
        pm = re.match(
            rf'{_PTR_TYPES}\s*\*'
            r'(?:\s*(?:__restrict(?:__)?|const|volatile|restrict)\s*)*'
            r'\s*(\w+)',
            part,
        )
        if pm:
            t, v = pm.group(1), pm.group(2)
            has_restrict = has_restrict or bool(
                re.search(r"\b(?:__restrict(?:__)?|restrict)\b", part)
            )
            if ptype is None:
                ptype = t
            # mixed pointer types are allowed — keep first ptype as default
            pointers.append((t, v))
            qualifier = "const " if re.match(r"\s*const\b", part) else ""
            parameters.append(("pointer", f"{qualifier}{t}*"))
            parameter_order.append(("pointer", v))
            continue

        custom_pm = re.match(
            r'(?:const\s+)?(?:struct\s+)?(\w+)\s*\*'
            r'(?:\s*(?:__restrict(?:__)?|const|volatile|restrict)\s*)*'
            r'\s*(\w+)',
            part,
        )
        if custom_pm and custom_pm.group(1) in struct_fields:
            t, v = custom_pm.group(1), custom_pm.group(2)
            has_restrict = has_restrict or bool(
                re.search(r"\b(?:__restrict(?:__)?|restrict)\b", part)
            )
            if ptype is None:
                ptype = struct_fields[t][0][0]
            pointers.append((t, v))
            qualifier = "const " if re.match(r"\s*const\b", part) else ""
            parameters.append(("pointer", f"{qualifier}{t}*"))
            parameter_order.append(("pointer", v))
            continue

        # Int param (including short, long, unsigned, size_t, int*_t, uint*_t)
        im = re.match(
            r'(?:const\s+)?\b(int|short|long|unsigned|size_t|'
            r'int8_t|int16_t|int32_t|int64_t|'
            r'uint8_t|uint16_t|uint32_t|uint64_t|'
            r'bool|char)\s+(\w+)',
            part,
        )
        if im:
            ints.append(("int", im.group(2)))
            parameters.append(("scalar", im.group(1)))
            parameter_order.append(("int", im.group(2)))
            continue

        # Double / float scalar
        dm = re.match(r'(?:const\s+)?\b(double|float)\s+(\w+)', part)
        if dm:
            doubles.append(("double", dm.group(2)))
            parameters.append(("scalar", dm.group(1)))
            parameter_order.append(("double", dm.group(2)))
            continue

        # Unknown param type (enum class, struct, custom type, etc.)
        # Извлекаем имя переменной (последнее слово) и тип (всё до него)
        unknown_match = re.match(r'.*\b(\w+)\s*$', part)
        if unknown_match:
            var_name = unknown_match.group(1)
            raw_type = part.strip()
            # Тип — это raw_type без имени переменной в конце
            type_name = raw_type[:-(len(var_name))].strip()
            # Для enum class/struct убираем квалификаторы, оставляя только имя типа
            type_name = re.sub(
                r'\b(enum\s+class|enum|struct|class)\s+',
                '',
                type_name,
            ).strip()
            others.append((type_name or raw_type, var_name))
            parameters.append(("other", type_name or raw_type))
            parameter_order.append(("other", var_name))
        continue

    if not pointers:
        return None
    # int не обязателен — если нет, используется fallback-размер DEF_N

    pointer_extent_factors: dict[str, int] = {}
    for _pointer_type, pointer_name in pointers:
        factors = [1]
        for access in re.finditer(
            rf"\b{re.escape(pointer_name)}\s*\[\s*(?:"
            r"(?P<a>\d+)\s*\*\s*[A-Za-z_]\w*|"
            r"[A-Za-z_]\w*\s*\*\s*(?P<b>\d+))\s*\]",
            code,
        ):
            factor = int(access.group("a") or access.group("b"))
            if 1 <= factor <= 1024:
                factors.append(factor)
        pointer_extent_factors[pointer_name] = max(factors)

    return {
        "return_type": return_type,
        "name": name,
        "ptype": ptype or "double",
        "pointers": pointers,
        "ints": ints,
        "doubles": doubles,
        "others": others,
        "parameters": parameters,
        "parameter_order": parameter_order,
        "has_restrict": has_restrict,
        "struct_fields": struct_fields,
        "pointer_extent_factors": pointer_extent_factors,
    }


def _signature_contract(sig: dict[str, object]) -> tuple[object, ...]:
    """Return the public ABI-relevant part of a parsed kernel signature."""
    return (
        sig.get("return_type"),
        sig.get("name"),
        tuple(sig.get("parameters", [])),
    )


def _libclang_diagnostics(code: str) -> list[str]:
    """Parse C++ without compiling or executing it and return fatal diagnostics."""
    try:
        import clang.cindex

        if not clang.cindex.Config.loaded:
            library_file = os.getenv("LIBCLANG_FILE")
            library_path = os.getenv("LIBCLANG_PATH")
            if library_file:
                clang.cindex.Config.set_library_file(library_file)
            elif library_path:
                clang.cindex.Config.set_library_path(library_path)
        index = clang.cindex.Index.create()
        unit = index.parse(
            "candidate.cpp",
            args=["-x", "c++", "-std=c++17", "-Wno-unknown-pragmas"],
            unsaved_files=[("candidate.cpp", code)],
        )
    except Exception as exc:
        raise BenchmarkStageError("infrastructure", f"libclang parse unavailable: {exc}") from exc
    return [
        f"line {item.location.line}: {item.spelling}"
        for item in unit.diagnostics
        if item.severity >= clang.cindex.Diagnostic.Error
    ]


def validate_benchmark_source(
    code: str, *, max_bytes: int = 100_000, checked_alias: bool = False,
) -> dict:
    """Validate a C++ kernel for benchmarking and return its parsed signature.

    Returns a signature dict (see ``_parse_kernel_sig``) on success.
    Raises ``BenchmarkPolicyError`` on validation failure.
    """
    if not code.strip():
        raise BenchmarkPolicyError("C++ source is empty")
    if len(code.encode("utf-8")) > max_bytes:
        raise BenchmarkPolicyError(f"C++ source exceeds {max_bytes} bytes")

    sig = _parse_kernel_sig(code)
    if sig is None or len(sig["pointers"]) < 1:
        descs = "\n".join(s["desc"] for s in _SUPPORTED_SIGNATURES)
        raise BenchmarkPolicyError(
            f"Unsupported function signature. Supported forms:\n{descs}"
        )
    if len(sig["pointers"]) > 6:
        raise BenchmarkPolicyError("Too many pointer parameters (max 6)")

    for line in code.splitlines():
        stripped = line.strip()
        include_match = re.fullmatch(
            r"#\s*include\s*[<\"]([^>\"]+)[>\"]", stripped
        )
        if include_match and include_match.group(1) in _ALLOWED_HEADERS:
            continue
        # Trusted AVX2 lowerers use this exact bounded guard so the same
        # candidate retains a scalar path when compiled without AVX2.  Keep
        # the preprocessor allow-list deliberately narrower than a general
        # macro facility.
        if stripped in {"#if defined(__AVX2__)", "#endif"}:
            continue
        if checked_alias and stripped in {
            "#if defined(__x86_64__) && (defined(__GNUC__) || defined(__clang__)) && defined(__UINTPTR_TYPE__) && defined(__SIZE_TYPE__)",
            "#if defined(__clang__)", "#else", "#pragma clang loop vectorize(enable)",
            "#pragma GCC ivdep",
        }:
            continue
        if stripped.startswith(("#", "%:")) and not re.fullmatch(
            r"#\s*pragma\s+(?:"
            r"omp\s+(?:simd|parallel\s+for|collapse\s*\(\d+\)|"
            r"reduction\s*\((?:[+\-*&|^/]+|\w+)\s*:\s*\w+(?:\s*,\s*\w+)*\s*\)|"
            r"schedule\s*\(\w+(?:,\s*\w+)?\)|num_threads\s*\(\d+\))"
            r"(?:\s+(?:simd|parallel\s+for|collapse\s*\(\d+\)|"
            r"reduction\s*\((?:[+\-*&|^/]+|\w+)\s*:\s*\w+(?:\s*,\s*\w+)*\s*\)|"
            r"schedule\s*\(\w+(?:,\s*\w+)?\)|num_threads\s*\(\d+\)))*"
            r"|GCC\s+ivdep"
            r"|clang\s+loop\s+vectorize\s*\([^)]*\)"
            r"|unroll\s+\d+"
            r"|\w+\s+unroll\s+\d+"
            r")",
            stripped,
        ):
            raise BenchmarkPolicyError(
                "only OpenMP SIMD/parallel, unroll, and Clang vectorization pragmas are allowed"
            )
    for pattern, message in _BANNED_PATTERNS:
        if pattern.search(code):
            raise BenchmarkPolicyError(message)
    return sig


def _extract_allowed_includes(*sources: str) -> tuple[list[str], list[str]]:
    """Move whitelisted intrinsic/SIMD includes outside namespace wrappers."""
    includes: list[str] = []
    cleaned: list[str] = []
    for source in sources:
        body: list[str] = []
        for line in source.splitlines():
            match = re.fullmatch(
                r"\s*#\s*include\s*[<\"]([^>\"]+)[>\"]\s*", line
            )
            if match and match.group(1) in _ALLOWED_HEADERS:
                include = f"#include <{match.group(1)}>"
                if include not in includes:
                    includes.append(include)
                continue
            body.append(line)
        cleaned.append("\n".join(body))
    return includes, cleaned


class BenchmarkEngine:
    """Compile and execute two kernels inside an already isolated runner.

    This class adds process-level limits and drops privileges when configured, but it
    is not a security boundary by itself. The web application uses it only through
    the networkless benchmark-runner container defined in docker-compose.yml.
    """

    def __init__(
        self,
        *,
        sandbox_uid: int | None = None,
        sandbox_gid: int | None = None,
        max_code_bytes: int = 100_000,
        compile_timeout: int = 20,
        run_timeout: int = 20,
        performance_samples: int = DEFAULT_PERFORMANCE_SAMPLES,
        adaptive_max_samples: int = 31,
        adaptive_cv_trigger: float = DEFAULT_MAX_SPEEDUP_CV,
        adaptive_iteration_multiplier: int = 3,
        warmup_samples: int = 3,
        benchmark_iterations: int = 8,
    ):
        self.sandbox_uid = sandbox_uid
        self.sandbox_gid = sandbox_gid
        self.max_code_bytes = max_code_bytes
        self.compile_timeout = compile_timeout
        self.run_timeout = run_timeout
        if performance_samples < 9 or performance_samples > 51:
            raise ValueError("performance_samples must be between 9 and 51")
        if performance_samples % 2 == 0:
            raise ValueError("performance_samples must be odd")
        if adaptive_max_samples < performance_samples or adaptive_max_samples > 51:
            raise ValueError(
                "adaptive_max_samples must be between performance_samples and 51"
            )
        if adaptive_max_samples % 2 == 0:
            raise ValueError("adaptive_max_samples must be odd")
        if not 0.0 < adaptive_cv_trigger <= 1.0:
            raise ValueError("adaptive_cv_trigger must be between zero and one")
        if adaptive_iteration_multiplier < 1 or adaptive_iteration_multiplier > 8:
            raise ValueError(
                "adaptive_iteration_multiplier must be between 1 and 8"
            )
        if warmup_samples < 1 or warmup_samples > 10:
            raise ValueError("warmup_samples must be between 1 and 10")
        if benchmark_iterations < 1 or benchmark_iterations > 100:
            raise ValueError("benchmark_iterations must be between 1 and 100")
        self.performance_samples = performance_samples
        self.adaptive_max_samples = adaptive_max_samples
        self.adaptive_cv_trigger = adaptive_cv_trigger
        self.adaptive_iteration_multiplier = adaptive_iteration_multiplier
        self.warmup_samples = warmup_samples
        self.benchmark_iterations = benchmark_iterations
        self.configs = (
            CompilerConfig(
                "GCC -O3",
                "g++",
                ("-O3", "-march=native", "-std=c++17", "-fopenmp"),
            ),
            CompilerConfig(
                "Clang -O3",
                "clang++",
                (
                    "-O3", "-march=native", "-std=c++17",
                    "-fopenmp=libgomp",
                ),
            ),
        )
        self.sanitizer_flags = (
            (
                "ASan",
                (
                    "-O1", "-g", "-march=native", "-fsanitize=address",
                    "-fno-omit-frame-pointer", "-fno-pie", "-no-pie",
                    "-std=c++17", "-fopenmp",
                ),
            ),
            (
                "UBSan",
                (
                    "-O1", "-g", "-march=native", "-fsanitize=undefined",
                    "-fno-sanitize-recover=all", "-std=c++17", "-fopenmp",
                ),
            ),
        )

    def run(
        self,
        original_code: str,
        optimized_code: str,
        *,
        verification_matrix: VerificationMatrix | None = None,
        checked_plan: object | None = None,
        on_progress=None,
        single_size_parameter: str | None = None,
        tight_size_arrays: bool = False,
        benchmark_size: int = 1024 * 1024,
        measure_performance: bool = True,
    ) -> dict[str, object]:
        progress = on_progress or (lambda stage: None)
        progress("policy_and_parse")
        checked_alias = False
        if checked_plan is not None:
            from .checked_transformations import (
                ALIAS_VERSIONING, PlanRejected, TransformationPlan, apply_checked_plan,
            )
            if not isinstance(checked_plan, TransformationPlan):
                raise BenchmarkPolicyError("checked plan has an invalid type")
            try:
                expected = apply_checked_plan(original_code, checked_plan).code
            except PlanRejected as exc:
                raise BenchmarkPolicyError(f"checked plan rejected: {exc.code}: {exc}") from exc
            if optimized_code != expected:
                raise BenchmarkPolicyError("candidate differs from the checked plan output")
            checked_alias = checked_plan.template_id == ALIAS_VERSIONING
        original_sig = validate_benchmark_source(original_code, max_bytes=self.max_code_bytes)
        optimized_sig = validate_benchmark_source(
            optimized_code, max_bytes=self.max_code_bytes, checked_alias=checked_alias,
        )
        if _signature_contract(original_sig) != _signature_contract(optimized_sig):
            raise BenchmarkPolicyError(
                "Original and optimised kernels have different public signatures"
            )
        if single_size_parameter:
            original_sig["single_size_parameter"] = single_size_parameter
        if tight_size_arrays:
            original_sig["pointer_extent_factors"]={name:1 for _,name in original_sig["pointers"]}
        if not 1 <= benchmark_size <= 10_000_000:
            raise BenchmarkPolicyError("Benchmark size out of range")
        original_sig["benchmark_size"]=benchmark_size

        original_diagnostics = _libclang_diagnostics(original_code)
        if original_diagnostics:
            return {
                "success": False,
                "failure_stage": "parse_original",
                "error": "; ".join(original_diagnostics[:8]),
            }
        candidate_diagnostics = _libclang_diagnostics(optimized_code)
        if candidate_diagnostics:
            return {
                "success": False,
                "failure_stage": "parse_candidate",
                "error": "; ".join(candidate_diagnostics[:8]),
            }

        wrapper = self._generate_wrapper(
            original_code,
            optimized_code,
            original_sig,
            verification_matrix=verification_matrix,
            checked_alias=checked_alias,
        )
        matrix_cases: list[tuple[str, list[str]]] = []
        skipped_matrix_cases: tuple[str, ...] = ()
        if verification_matrix is not None:
            matrix_cases, skipped_matrix_cases = self._verification_cases(
                original_sig, verification_matrix
            )
            boundary_arguments = [args for _case_id, args in matrix_cases]
            boundary_case_ids = [case_id for case_id, _args in matrix_cases]
        else:
            boundary_arguments = self._verification_arguments(original_sig)
            boundary_case_ids = [
                self._default_case_id(original_sig, arguments)
                for arguments in boundary_arguments
            ]
        probe = branch_probe(original_code, original_sig)
        if probe:
            if verification_matrix is not None:
                dimension_count = self._verification_dimension_count(original_sig)
                profiled: list[tuple[str, list[str]]] = []
                for case_id, arguments in matrix_cases:
                    for profile in range(1, 6):
                        updated = list(arguments)
                        updated[dimension_count + 1] = str(profile)
                        profiled.append((f"{case_id}_branch_{profile}", updated))
                boundary_arguments.extend(args for _case_id, args in profiled)
                boundary_case_ids.extend(case_id for case_id, _args in profiled)
            else:
                modes = [0, 1] + ([3, 4, 5] if _supports_first_pointer_alias(original_sig) else [])
                for size in (8, 9, 33, 129):
                    for mode in modes:
                        for profile in range(1, 6):
                            arguments = [str(size), str(mode), str(profile)]
                            boundary_arguments.append(arguments)
                            boundary_case_ids.append(
                                f"{self._default_case_id(original_sig, arguments)}_branch_{profile}"
                            )

        sanitizer_results: list[dict[str, object]] = []
        sanitizer_compiler = shutil.which("g++") or shutil.which("clang++")
        if sanitizer_compiler is None:
            return {
                "success": False,
                "failure_stage": "infrastructure",
                "error": "No supported C++ compiler was found",
            }
        sanitizer_executable = Path(sanitizer_compiler).name
        for sanitizer_name, flags in self.sanitizer_flags:
            progress(sanitizer_name.lower())
            config = CompilerConfig(
                f"{sanitizer_executable} {sanitizer_name}",
                sanitizer_executable,
                flags,
            )
            try:
                sanitizer_result = self._compile_and_run(
                    wrapper,
                    config,
                    sanitizer_compiler,
                    run_arguments=boundary_arguments,
                    run_case_ids=boundary_case_ids or None,
                    measure_performance=False,
                )
            except BenchmarkStageError as exc:
                return {
                    "success": False,
                    "validation_passed": False,
                    "failure_stage": exc.stage,
                    "error": f"{config.name}: {exc}",
                    "execution_failure": exc.details,
                    "sanitizers": sanitizer_results,
                }
            sanitizer_results.append(sanitizer_result)
            if not sanitizer_result["valid"]:
                alias_guard = sanitizer_result.get("alias_guard")
                return {
                    "success": True,
                    "validation_passed": False,
                    "failure_stage": (
                        "alias_guard"
                        if isinstance(alias_guard, dict)
                        and alias_guard.get("required")
                        and not alias_guard.get("both_paths_verified")
                        else "sanitizer_correctness"
                    ),
                    "results": [],
                    "sanitizers": sanitizer_results,
                    "alias_guard": alias_guard,
                    "verification_matrix": self._matrix_coverage(
                        boundary_case_ids,
                        sanitizer_results,
                        skipped_matrix_cases,
                        verification_matrix,
                        compiler_results=(),
                    ),
                }

        results: list[dict[str, object]] = []
        errors: list[tuple[str, str]] = []
        for config in self.configs:
            progress(config.name + ": correctness_and_measurement")
            compiler = shutil.which(config.executable)
            if compiler is None:
                continue
            try:
                result = self._compile_and_run(
                    wrapper,
                    config,
                    compiler,
                    run_arguments=boundary_arguments,
                    run_case_ids=boundary_case_ids or None,
                    measure_performance=measure_performance,
                )
            except BenchmarkStageError as exc:
                errors.append((exc.stage, f"{config.name}: {exc}"))
                continue
            results.append(result)

        if errors or not results:
            detail = "; ".join(message for _, message in errors) or "No supported C++ compiler was found"
            return {
                "success": False,
                "failure_stage": errors[0][0] if errors else "infrastructure",
                "error": detail,
                "sanitizers": sanitizer_results,
                "results": results,
            }

        alias_guard_required = any(
            bool(item.get("alias_guard", {}).get("required"))
            for item in sanitizer_results
            if isinstance(item.get("alias_guard"), dict)
        )
        alias_guard = {
            "required": alias_guard_required,
            "range_proof": alias_guard_required,
            "fast_path_verified": all(
                bool(item.get("alias_guard", {}).get("fast_path_verified"))
                for item in sanitizer_results
                if isinstance(item.get("alias_guard"), dict)
                and item.get("alias_guard", {}).get("required")
            ) if alias_guard_required else False,
            "fallback_path_verified": all(
                bool(item.get("alias_guard", {}).get("fallback_path_verified"))
                for item in sanitizer_results
                if isinstance(item.get("alias_guard"), dict)
                and item.get("alias_guard", {}).get("required")
            ) if alias_guard_required else False,
        }
        alias_guard["both_paths_verified"] = bool(
            alias_guard["fast_path_verified"]
            and alias_guard["fallback_path_verified"]
        )
        matrix_coverage = self._matrix_coverage(
            boundary_case_ids,
            sanitizer_results,
            skipped_matrix_cases,
            verification_matrix,
            compiler_results=results,
        )
        validation_passed = (
            all(bool(item["valid"]) for item in results)
            and matrix_coverage.get("verified", True)
        )
        return {
            "success": True,
            "results": results,
            "sanitizers": sanitizer_results,
            "boundary_cases": [args for args in boundary_arguments],
            "validation_passed": validation_passed,
            "failure_stage": (
                "verification_matrix"
                if not matrix_coverage.get("verified", True)
                else "benchmark"
            ),
            "alias_guard": alias_guard,
            "verification_matrix": matrix_coverage,
            "branch_coverage": {
                "required": probe is not None,
                "verified": bool(probe) and all(
                    item.get('branch_coverage', {}).get('verified', False)
                    for item in [*sanitizer_results, *results]
                ),
            },
        }

    @staticmethod
    def _verification_arguments(sig: dict[str, object]) -> list[list[str]]:
        sizes = (0, 1, 2, 3, 4, 7, 8, 9, 31, 32, 33, 127, 128, 129)
        int_names = {name for _, name in sig.get("ints", [])}
        if {"width", "height", "depth"}.issubset(int_names):
            result = [[str(size), str(size), str(size)] for size in sizes]
            result.extend([["31", "33", "7"], ["127", "129", "3"]])
            result.extend([["33", "35", "3", "1"], ["33", "35", "3", "2"]])
            if _supports_first_pointer_alias(sig):
                result.extend([
                    ["33", "35", "3", "3"],
                    ["33", "35", "3", "4"],
                    ["33", "35", "3", "5"],
                ])
            return result
        if {"width", "height"}.issubset(int_names):
            result = [[str(size), str(size)] for size in sizes]
            result.extend([["31", "33"], ["127", "129"]])
            result.extend([["33", "35", "1"], ["33", "35", "2"]])
            if _supports_first_pointer_alias(sig):
                result.extend([
                    ["33", "35", "3"],
                    ["33", "35", "4"],
                    ["33", "35", "5"],
                ])
            return result
        result = [[str(size)] for size in sizes]
        result.extend([["33", "1"], ["33", "2"]])
        if _supports_first_pointer_alias(sig):
            result.extend([["33", "3"], ["33", "4"], ["33", "5"]])
        return result

    @classmethod
    def _default_case_id(cls, sig: dict[str, object], arguments: list[str]) -> str:
        dimension_count = cls._verification_dimension_count(sig)
        mode = arguments[dimension_count] if len(arguments) > dimension_count else "0"
        mode_name = {
            "0": "separate",
            "1": "misaligned",
            "2": "special_values",
            "3": "alias_exact",
            "4": "alias_forward",
            "5": "alias_backward",
        }.get(mode, f"mode_{mode}")
        return f"size_{'x'.join(arguments[:dimension_count])}_{mode_name}"

    @staticmethod
    def _verification_dimension_count(sig: dict[str, object]) -> int:
        int_names = {name for _, name in sig.get("ints", [])}
        if {"width", "height", "depth"}.issubset(int_names):
            return 3
        if {"width", "height"}.issubset(int_names):
            return 2
        return 1

    @staticmethod
    def _verification_extra_int_names(sig: dict[str, object]) -> tuple[str, ...]:
        if sig.get("single_size_parameter"):
            return ()
        size_names = {
            "width", "height", "depth", "N", "n", "M", "m", "size",
            "K", "k", "len", "length", "count", "rows", "cols", "nx",
            "ny", "nz",
        }
        return tuple(
            name for _dtype, name in sig.get("ints", []) if name not in size_names
        )

    @classmethod
    def _verification_cases(
        cls,
        sig: dict[str, object],
        matrix: VerificationMatrix,
    ) -> tuple[list[tuple[str, list[str]]], tuple[str, ...]]:
        """Преобразовать типизированные профили в аргументы wrapper-а."""
        dimension_count = cls._verification_dimension_count(sig)
        extra_names = cls._verification_extra_int_names(sig)
        supports_alias = _supports_first_pointer_alias(sig)
        leading_names = {"lda", "ldb", "ldc", "ld", "pitch", "leading_dim"}
        stride_names = {"stride", "step"}
        cases: list[tuple[str, list[str]]] = []
        skipped: list[str] = []
        mode_by_overlap = {
            OverlapMode.NONE: 0,
            OverlapMode.EXACT: 3,
            OverlapMode.FORWARD: 4,
            OverlapMode.BACKWARD: 5,
        }
        for item in matrix.inputs:
            if item.overlap is not OverlapMode.NONE and not supports_alias:
                skipped.append(item.case_id)
                continue
            if item.leading_dimension is not None and not any(
                name.lower() in leading_names for name in extra_names
            ) and dimension_count == 1:
                skipped.append(item.case_id)
                continue
            if item.stride != 1 and not any(
                name.lower() in stride_names for name in extra_names
            ):
                skipped.append(item.case_id)
                continue
            mode = mode_by_overlap[item.overlap]
            if item.overlap_distance != 1:
                if not 1 <= item.overlap_distance <= 32:
                    raise ValueError("Unsupported overlap distance")
                if item.overlap is OverlapMode.FORWARD:
                    mode = 200 + item.overlap_distance
                elif item.overlap is OverlapMode.BACKWARD:
                    mode = 300 + item.overlap_distance
            if item.special_values:
                mode = 2
            elif item.alignment_offset:
                mode = 1 if item.alignment_offset == 1 else 100 + item.alignment_offset
            dimensions = [str(item.size)] * dimension_count
            if dimension_count >= 2 and item.leading_dimension is not None:
                dimensions[1] = str(item.leading_dimension)
            extras: list[str] = []
            for name in extra_names:
                lowered = name.lower()
                if lowered in stride_names:
                    extras.append(str(item.stride))
                elif lowered in leading_names:
                    extras.append(str(item.leading_dimension or max(1, item.size)))
                elif lowered in {"kernel_size", "ksize", "radius", "window", "half"}:
                    extras.append("5")
                elif lowered in {"iters", "iterations"}:
                    extras.append("2")
                else:
                    extras.append("128")
            cases.append((
                item.case_id,
                [*dimensions, str(mode), "0", *extras, str(item.data_seed)] if item.data_seed else
                [*dimensions, str(mode), "0", *extras],
            ))
        return cases, tuple(skipped)

    @staticmethod
    def _matrix_coverage(
        required_case_ids: list[str],
        results: list[dict[str, object]],
        skipped_case_ids: tuple[str, ...],
        matrix: VerificationMatrix | None,
        *,
        compiler_results: list[dict[str, object]] | tuple[dict[str, object], ...] = (),
    ) -> dict[str, object]:
        if matrix is None:
            return {"required": False, "verified": True}
        expected_paths = {item.case_id: item.expected_path for item in matrix.inputs}
        covered: set[str] = set(required_case_ids)
        for result in results:
            alias_required = bool(
                isinstance(result.get("alias_guard"), dict)
                and result.get("alias_guard", {}).get("required")
            )
            valid_ids = {
                str(case.get("case_id"))
                for case in result.get("cases", [])
                if isinstance(case, dict)
                and case.get("valid") is True
                and case.get("case_id")
                and (
                    not alias_required
                    or BenchmarkEngine._matrix_path_matches(
                        expected_paths.get(
                            str(case.get("case_id")).split("_branch_", 1)[0],
                            "fast",
                        ),
                        str(case.get("alias_guard_path", "none")),
                    )
                )
            }
            covered &= valid_ids
        if not results:
            covered.clear()
        required = tuple(dict.fromkeys(required_case_ids))
        missing = tuple(case_id for case_id in required if case_id not in covered)
        required_compilers = {item.compiler for item in matrix.compilers}
        covered_compilers = {
            compiler
            for compiler in required_compilers
            if any(
                compiler in str(result.get("config", "")).lower()
                for result in compiler_results
            )
        }
        missing_compilers = required_compilers - covered_compilers
        required_sanitizers = {
            sanitizer
            for config in matrix.compilers
            for sanitizer in config.sanitizers
        }
        sanitizer_markers = {"address": "asan", "undefined": "ubsan"}
        covered_sanitizers = {
            sanitizer
            for sanitizer in required_sanitizers
            if any(
                sanitizer_markers[sanitizer] in str(result.get("config", "")).lower()
                for result in results
            )
        }
        missing_sanitizers = required_sanitizers - covered_sanitizers
        return {
            "required": True,
            "verified": not missing and not missing_compilers and not missing_sanitizers,
            "required_case_ids": list(required),
            "covered_case_ids": [case_id for case_id in required if case_id in covered],
            "missing_case_ids": list(missing),
            "skipped_case_ids": list(skipped_case_ids),
            "coverage": len(covered) / len(required) if required else 1.0,
            "floating_point_policy": matrix.floating_point_policy.value,
            "required_compilers": sorted(required_compilers),
            "covered_compilers": sorted(covered_compilers),
            "missing_compilers": sorted(missing_compilers),
            "required_sanitizers": sorted(required_sanitizers),
            "covered_sanitizers": sorted(covered_sanitizers),
            "missing_sanitizers": sorted(missing_sanitizers),
        }

    @staticmethod
    def _matrix_path_matches(expected: str, actual: str) -> bool:
        if expected == "none":
            return actual == "none"
        if expected == "fallback":
            return actual in {"fallback", "both"}
        return actual in {"fast", "both"}

    def _generate_wrapper(
        self,
        original_code: str,
        optimized_code: str,
        sig: dict,
        *,
        verification_matrix: VerificationMatrix | None = None,
        checked_alias: bool = False,
    ) -> str:
        extra_includes, cleaned = _extract_allowed_includes(original_code, optimized_code)
        original_code, optimized_code = cleaned
        probe = branch_probe(original_code, sig)
        probe_namespace = ''
        if probe:
            probe_namespace = '''namespace baseline_check {
static unsigned long long branch_true = 0, branch_false = 0;
static bool __issavct_probe(bool value) {
    if (value) ++branch_true; else ++branch_false;
    return value;
}
''' + probe.instrument(original_code) + '\n}'
        branch_output = (
            ' << " branch_true=" << baseline_check::branch_true'
            ' << " branch_false=" << baseline_check::branch_false'
            if probe else ''
        )
        optimized_code, alias_guard_required = _instrument_alias_guard(
            optimized_code, checked_alias=checked_alias,
        )
        alias_counter_declarations = (
            "static unsigned long long __issavct_alias_fast_path_hits = 0;\n"
            "static unsigned long long __issavct_alias_fallback_path_hits = 0;\n"
            "/* ISSAVCT_ALIAS_INSTRUMENTATION_V1 */"
            if alias_guard_required else ""
        )
        alias_path_expression = (
            "((candidate::__issavct_alias_fast_path_hits != 0 ? 1U : 0U) | "
            "(candidate::__issavct_alias_fallback_path_hits != 0 ? 2U : 0U))"
            if alias_guard_required else "0U"
        )
        name: str = sig["name"]
        return_type: str = sig.get("return_type", "void")
        ptype: str = sig["ptype"]
        pointers: list[tuple[str, str]] = sig["pointers"]
        ints: list[tuple[str, str]] = sig["ints"]
        doubles: list[tuple[str, str]] = sig["doubles"]
        struct_fields: dict[str, tuple[tuple[str, str], ...]] = sig.get(
            "struct_fields", {}
        )
        pointer_extent_factors: dict[str, int] = sig.get(
            "pointer_extent_factors", {}
        )

        # ---- Detect int-tagged pointer types ----
        _INT_TYPES = frozenset({
            "int", "short", "char", "long", "size_t", "unsigned",
            "int8_t", "int16_t", "int32_t", "int64_t",
            "uint8_t", "uint16_t", "uint32_t", "uint64_t",
        })
        # Per-pointer-type helpers
        def _is_int_ptr(t: str) -> bool: return t in _INT_TYPES
        def _is_float_ptr(t: str) -> bool: return t in ("float", "double")
        def _is_struct_ptr(t: str) -> bool: return t in struct_fields
        def _owned_type(t: str, owner: str) -> str:
            return f"{owner}::{t}" if _is_struct_ptr(t) else t

        others: list[tuple[str, str]] = sig.get("others", [])
        n_ptr = len(pointers)
        int_names = {p[1] for p in ints}

        # ---- Determine sizes (1D / 2D / 3D) ----
        is_3d = "width" in int_names and "height" in int_names and "depth" in int_names
        is_2d = ("width" in int_names and "height" in int_names) and not is_3d
        dimension_count = 3 if is_3d else 2 if is_2d else 1
        verification_mode_arg_index = dimension_count + 1
        branch_profile_arg_index = verification_mode_arg_index + 1
        extra_int_names = self._verification_extra_int_names(sig)
        data_seed_arg_index = branch_profile_arg_index + 1 + len(extra_int_names)
        extra_arg_indices = {
            name: branch_profile_arg_index + 1 + index
            for index, name in enumerate(extra_int_names)
        }

        if is_3d:
            verify_size_code = "static_cast<std::size_t>(C_W) * C_H * C_D"
            bench_size_code = "static_cast<std::size_t>(B_W) * B_H * B_D"
            verify_size_def = (
                "const int C_W = argc > 1 ? std::max(0, std::atoi(argv[1])) : 64; "
                "const int C_H = argc > 2 ? std::max(0, std::atoi(argv[2])) : 64; "
                "const int C_D = argc > 3 ? std::max(0, std::atoi(argv[3])) : 64;"
            )
            bench_size_def = "const int B_W = 128, B_H = 128, B_D = 128;"
        elif is_2d:
            verify_size_code = "static_cast<std::size_t>(C_W) * C_H"
            bench_size_code = "static_cast<std::size_t>(B_W) * B_H"
            verify_size_def = (
                "const int C_W = argc > 1 ? std::max(0, std::atoi(argv[1])) : 128; "
                "const int C_H = argc > 2 ? std::max(0, std::atoi(argv[2])) : 128;"
            )
            bench_size_def = "const int B_W = 1024, B_H = 1024;"
        else:
            verify_size_code = "static_cast<std::size_t>(C_N)"
            bench_size_code = "static_cast<std::size_t>(B_N)"
            verify_size_def = (
                "const int C_N = argc > 1 ? std::max(0, std::atoi(argv[1])) : 1024;"
            )
            bench_size_def = f"const int B_N = {sig.get('benchmark_size',1024 * 1024)};"

        # ---- Build arg lists ----
        first_pointer = pointers[0][1]
        supports_alias_case = _supports_first_pointer_alias(sig)
        def _verification_pointer(owner: str, pointer_name: str, index: int) -> str:
            own = f"{pointer_name}_{owner}.data() + verification_offset"
            if index == 0 or not supports_alias_case or pointers[index][0] != pointers[0][0]:
                return own
            first = f"{first_pointer}_{owner}.data() + verification_offset"
            return (
                f"(verification_alias_exact ? {first} : "
                f"verification_alias_forward ? {first} + verification_distance : "
                f"verification_alias_backward ? {first} - verification_distance : {own})"
            )

        ref_ptrs = [
            _verification_pointer("ref", pn, index)
            for index, (_type, pn) in enumerate(pointers)
        ]
        opt_ptrs = [
            _verification_pointer("opt", pn, index)
            for index, (_type, pn) in enumerate(pointers)
        ]

        def _int_default(pn: str, mode: str) -> str:
            """Вернуть значение int-параметра по имени переменной.
            mode='verify' для проверки, 'bench' для бенчмарка."""
            fast = mode == "verify"
            if pn == sig.get("single_size_parameter"):
                return "C_N" if fast else "B_N"
            # Именованные параметры геометрии
            named = {
                "width": "C_W" if fast else "B_W",
                "height": "C_H" if fast else "B_H",
                "depth": "C_D" if fast else "B_D",
            }
            if pn in named:
                value = named[pn]
            elif pn in ("iters", "iterations"):
                value = "2" if fast else "32"
            # Параметры, которые должны быть существенно меньше size
            # (kernel_size, radius, window — влияют на границы sliding window)
            elif pn in ("kernel_size", "ksize", "radius", "window", "half"):
                value = "5" if fast else "9"
            # Размерность задачи: должна заметно превышать kernel_size
            elif pn in ("N", "n", "M", "m", "K", "k", "size", "len", "length", "count",
                        "rows", "cols", "nx", "ny", "nz"):
                if fast and not is_2d and not is_3d:
                    value = "C_N"
                else:
                    value = "1024" if fast else "10240"
            # Всё остальное
            else:
                value = "128" if fast else "1024"
            if fast and pn in extra_arg_indices:
                index = extra_arg_indices[pn]
                return f"(argc > {index} ? std::atoi(argv[{index}]) : {value})"
            return value

        verify_int_values = [_int_default(pn, "verify") for _, pn in ints]
        verify_double_values = [f'(argc > {data_seed_arg_index + 1 + index} ? std::strtod(argv[{data_seed_arg_index + 1 + index}], nullptr) : {value})'
                                for index, value in enumerate(scalar_values(sig).values())]

        baseline_ptrs = [f"{pn}_baseline.data()" for (t, pn) in pointers]
        candidate_ptrs = [f"{pn}_candidate.data()" for (t, pn) in pointers]
        bench_int_values = [_int_default(pn, "bench") for _, pn in ints]
        bench_double_values = list(scalar_values(sig).values())
        if others:
            others_verify_base = [f"static_cast<baseline::{ti}>(0)" for ti, _ in others]
            others_verify_cand = [f"static_cast<candidate::{ti}>(0)" for ti, _ in others]
            others_bench_base = [f"static_cast<baseline::{ti}>(0)" for ti, _ in others]
            others_bench_cand = [f"static_cast<candidate::{ti}>(0)" for ti, _ in others]
        else:
            others_verify_base = others_verify_cand = []
            others_bench_base = others_bench_cand = []

        def _ordered_arguments(
            pointer_values: list[str],
            int_values: list[str],
            double_values: list[str],
            other_values: list[str],
        ) -> str:
            maps = {
                "pointer": {name: value for (_, name), value in zip(pointers, pointer_values)},
                "int": {name: value for (_, name), value in zip(ints, int_values)},
                "double": {name: value for (_, name), value in zip(doubles, double_values)},
                "other": {name: value for (_, name), value in zip(others, other_values)},
            }
            return ", ".join(
                maps[kind][name] for kind, name in sig.get("parameter_order", [])
            )

        lambda_capture_base = _ordered_arguments(
            baseline_ptrs, bench_int_values, bench_double_values, others_bench_base
        )
        lambda_capture_cand = _ordered_arguments(
            candidate_ptrs, bench_int_values, bench_double_values, others_bench_cand
        )
        ref_call = _ordered_arguments(
            ref_ptrs, verify_int_values, verify_double_values, others_verify_base
        )
        opt_call = _ordered_arguments(
            opt_ptrs, verify_int_values, verify_double_values, others_verify_cand
        )

        # ---- Per-pointer init code ----
        def _init_expr(t: str, pointer_name: str) -> str:
            seed = 17 + next(index for index, (_, name) in enumerate(pointers) if name == pointer_name) * 7919
            if _is_int_ptr(t):
                return f"static_cast<{t}>((_i * 48271LL + {seed}) % 10007)"
            else:
                # Deterministic signed data makes correctness runs exercise
                # both sides of simple element-wise predicates.
                return (
                    f"static_cast<{t}>(static_cast<long long>("
                    f"(_i * 48271ULL + {seed}ULL + data_seed * 104729ULL) % 20011ULL) - 10005LL) / "
                    f"static_cast<{t}>(10007.0)"
                )

        init_lines: list[str] = []
        for ti, pn in pointers:
            extent = max(1, int(pointer_extent_factors.get(pn, 1)))
            storage_bound = (
                "storage_size" if extent == 1 else f"storage_size * {extent}U"
            )
            if _is_struct_ptr(ti):
                assignments = []
                for field_index, (field_type, field_name) in enumerate(struct_fields[ti]):
                    ie = _init_expr(field_type, pn).replace("_i *", f"(_i + {field_index}U) *")
                    assignments.extend((
                        f"        {pn}_ref[_i].{field_name} = {ie};",
                        f"        {pn}_opt[_i].{field_name} = {ie};",
                    ))
                init_lines.append(
                    f"    for (std::size_t _i = 0; _i < {storage_bound}; ++_i) {{\n"
                    + "\n".join(assignments) + "\n    }"
                )
            else:
                ie = _init_expr(ti, pn)
                init_lines.append(
                    f"""    for (std::size_t _i = 0; _i < {storage_bound}; ++_i) {{
        {pn}_ref[_i] = {ie};
        {pn}_opt[_i] = {pn}_ref[_i];
    }}"""
                )
        special_value_lines: list[str] = []
        for pointer_index, (ti, pn) in enumerate(pointers):
            extent = max(1, int(pointer_extent_factors.get(pn, 1)))
            if _is_float_ptr(ti):
                special_value_lines.append(
                    f"""    if (verification_special_values && size >= 6) {{
        const {ti} special[] = {{static_cast<{ti}>(0.0), static_cast<{ti}>(-0.0),
            std::numeric_limits<{ti}>::quiet_NaN(), std::numeric_limits<{ti}>::infinity(),
            -std::numeric_limits<{ti}>::infinity(), std::numeric_limits<{ti}>::denorm_min()}};
        for (std::size_t _j = 0; _j < 6; ++_j) {{
            {pn}_ref[verification_offset + _j * {extent}U] = special[(_j + {pointer_index}U) % 6U];
            {pn}_opt[verification_offset + _j * {extent}U] = {pn}_ref[verification_offset + _j * {extent}U];
        }}
    }}"""
                )
            elif _is_struct_ptr(ti):
                for field_type, field_name in struct_fields[ti]:
                    if not _is_float_ptr(field_type):
                        continue
                    special_value_lines.append(
                        f"""    if (verification_special_values && size >= 6) {{
        {pn}_ref[verification_offset].{field_name} = static_cast<{field_type}>(0.0);
        {pn}_ref[verification_offset + 1].{field_name} = static_cast<{field_type}>(-0.0);
        {pn}_ref[verification_offset + 2].{field_name} = std::numeric_limits<{field_type}>::quiet_NaN();
        {pn}_ref[verification_offset + 3].{field_name} = std::numeric_limits<{field_type}>::infinity();
        {pn}_ref[verification_offset + 4].{field_name} = -std::numeric_limits<{field_type}>::infinity();
        {pn}_ref[verification_offset + 5].{field_name} = std::numeric_limits<{field_type}>::denorm_min();
        for (std::size_t _j = 0; _j < 6; ++_j) {{
            {pn}_opt[verification_offset + _j].{field_name} = {pn}_ref[verification_offset + _j].{field_name};
        }}
    }}"""
                    )
        reset_baseline_lines: list[str] = []
        reset_candidate_lines: list[str] = []
        for ti, pn in pointers:
            extent = max(1, int(pointer_extent_factors.get(pn, 1)))
            bench_bound = "bench_size" if extent == 1 else f"bench_size * {extent}U"
            if _is_struct_ptr(ti):
                baseline_assignments = []
                candidate_assignments = []
                for field_index, (field_type, field_name) in enumerate(struct_fields[ti]):
                    ie = _init_expr(field_type, pn).replace("_i *", f"(_i + {field_index}U) *")
                    baseline_assignments.append(
                        f"                {pn}_baseline[_i].{field_name} = {ie};"
                    )
                    candidate_assignments.append(
                        f"                {pn}_candidate[_i].{field_name} = {ie};"
                    )
                reset_baseline_lines.append(
                    f"            for (std::size_t _i = 0; _i < {bench_bound}; ++_i) {{\n"
                    + "\n".join(baseline_assignments) + "\n            }"
                )
                reset_candidate_lines.append(
                    f"            for (std::size_t _i = 0; _i < {bench_bound}; ++_i) {{\n"
                    + "\n".join(candidate_assignments) + "\n            }"
                )
            else:
                ie = _init_expr(ti, pn)
                reset_baseline_lines.append(
                    f"""            for (std::size_t _i = 0; _i < {bench_bound}; ++_i) {{
                {pn}_baseline[_i] = {ie};
            }}"""
                )
                reset_candidate_lines.append(
                    f"""            for (std::size_t _i = 0; _i < {bench_bound}; ++_i) {{
                {pn}_candidate[_i] = {ie};
            }}"""
                )

        # ---- Per-pointer vector declarations ----
        verify_decls = ";\n    ".join(
            f"std::vector<{_owned_type(ti, 'baseline')}> {pn}_ref(storage_size * {max(1, int(pointer_extent_factors.get(pn, 1)))}U); "
            f"std::vector<{_owned_type(ti, 'candidate')}> {pn}_opt(storage_size * {max(1, int(pointer_extent_factors.get(pn, 1)))}U)"
            for ti, pn in pointers
        )
        bench_decls = ";\n    ".join(
            f"std::vector<{_owned_type(ti, 'baseline')}> {pn}_baseline(bench_size * {max(1, int(pointer_extent_factors.get(pn, 1)))}U); "
            f"std::vector<{_owned_type(ti, 'candidate')}> {pn}_candidate(bench_size * {max(1, int(pointer_extent_factors.get(pn, 1)))}U)"
            for ti, pn in pointers
        )
        def _observation(owner: str) -> str:
            items: list[str] = []
            for ti, pn in pointers:
                suffix = "baseline" if owner == "baseline" else "candidate"
                if _is_struct_ptr(ti):
                    items.extend(
                        f"static_cast<double>({pn}_{suffix}[bench_size / 2].{field_name})"
                        for _field_type, field_name in struct_fields[ti]
                    )
                else:
                    items.append(f"static_cast<double>({pn}_{suffix}[bench_size / 2])")
            return " + ".join(items) or "0.0"
        baseline_observation = _observation("baseline")
        candidate_observation = _observation("candidate")
        if return_type != "void":
            baseline_benchmark_call = (
                f"return static_cast<double>(baseline::{name}({lambda_capture_base}));"
            )
            candidate_benchmark_call = (
                f"return static_cast<double>(candidate::{name}({lambda_capture_cand}));"
            )
        else:
            baseline_benchmark_call = (
                f"baseline::{name}({lambda_capture_base}); "
                f"return {baseline_observation};"
            )
            candidate_benchmark_call = (
                f"candidate::{name}({lambda_capture_cand}); "
                f"return {candidate_observation};"
            )

        # ---- Per-pointer comparison ----
        fp_policy = (
            verification_matrix.floating_point_policy
            if verification_matrix is not None
            else FloatingPointPolicy.RELATIVE
        )
        relative_tolerance = (
            verification_matrix.relative_tolerance
            if verification_matrix is not None
            and verification_matrix.relative_tolerance is not None
            else 1e-8
        )
        max_ulp = (
            verification_matrix.max_ulp
            if verification_matrix is not None
            and verification_matrix.max_ulp is not None
            else 4
        )

        def _floating_failure(t: str, left: str, right: str, diff: str) -> str:
            if fp_policy is FloatingPointPolicy.EXACT:
                return "true"
            if fp_policy is FloatingPointPolicy.ULP:
                return (
                    f"{diff} > std::numeric_limits<{t}>::epsilon() * {max_ulp}.0 * "
                    f"std::max(1.0, std::max(std::abs(static_cast<double>({left})), "
                    f"std::abs(static_cast<double>({right}))))"
                )
            return (
                f"{diff} > {relative_tolerance:.17g} * "
                f"std::max(1.0, std::max(std::abs(static_cast<double>({left})), "
                f"std::abs(static_cast<double>({right}))))"
            )

        def _compare_body(t: str, pn: str) -> str:
            if _is_int_ptr(t):
                return f"""\
        const {t} left = _a_{pn}[_i];
        const {t} right = _b_{pn}[_i];
        if (left != right) {{ record_mismatch("{pn}", _i, left, right); }}
        const double diff_val = static_cast<double>(left > right
            ? static_cast<unsigned long long>(left) - static_cast<unsigned long long>(right)
            : static_cast<unsigned long long>(right) - static_cast<unsigned long long>(left));
        max_abs_diff = std::max(max_abs_diff, diff_val);"""
            else:
                return f"""\
        const {t} left = _a_{pn}[_i];
        const {t} right = _b_{pn}[_i];
        if (left == 0 && right == 0 && std::signbit(left) != std::signbit(right)) {{ record_mismatch("{pn}", _i, left, right); continue; }}
        if (left == right || (std::isnan(left) && std::isnan(right))) {{ continue; }}
        const double diff_val = std::abs(static_cast<double>(left - right));
        // A non-finite disagreement is a correctness failure, not malformed
        // benchmark output. max_abs_diff summarizes finite differences only.
        if (!std::isfinite(diff_val)) {{ record_mismatch("{pn}", _i, left, right); continue; }}
        max_abs_diff = std::max(max_abs_diff, diff_val);
        if ({_floating_failure(t, 'left', 'right', 'diff_val')}) {{ record_mismatch("{pn}", _i, left, right); }}"""

        compare_loops: list[str] = []
        for ti, pn in pointers:
            extent = max(1, int(pointer_extent_factors.get(pn, 1)))
            if _is_struct_ptr(ti):
                field_bodies = []
                for field_type, field_name in struct_fields[ti]:
                    field_bodies.append(
                        "        {\n" + _compare_body(field_type, pn).replace(
                            "[_i]",
                            f"[_i].{field_name}",
                        ) + "\n        }"
                    )
                compare_body = "\n".join(field_bodies)
            else:
                compare_body = _compare_body(ti, pn)
            compare_loops.append(
                f"""    const auto& _a_{pn} = {pn}_ref;
    const auto& _b_{pn} = {pn}_opt;
    for (std::size_t _i = 0; _i < storage_size * {extent}U; ++_i) {{
{compare_body}
    }}"""
            )

        # ---- Non-void return comparison ----
        if return_type != "void":
            # Compare return values
            return_compare_loops = f"""\
    const double base_ret = static_cast<double>(baseline::{name}({ref_call}));
    const double cand_ret = static_cast<double>(candidate::{name}({opt_call}));
    const bool ret_equal = base_ret == cand_ret || (std::isnan(base_ret) && std::isnan(cand_ret));
    const double ret_diff = ret_equal ? 0.0 : std::abs(base_ret - cand_ret);
    if (std::isfinite(ret_diff)) max_abs_diff = std::max(max_abs_diff, ret_diff);
    if ((base_ret == 0 && cand_ret == 0 && std::signbit(base_ret) != std::signbit(cand_ret)) ||
        (!ret_equal && (!std::isfinite(ret_diff) || {_floating_failure('double', 'base_ret', 'cand_ret', 'ret_diff')}))) {{ record_mismatch("return", 0, base_ret, cand_ret); }}"""
            call_baseline = f"    /* return captured above */"
            call_candidate = f"    /* return captured above */"
        else:
            return_compare_loops = ""
            call_baseline = f"    baseline::{name}({ref_call});"
            call_candidate = f"    candidate::{name}({opt_call});"

        if probe:
            call_baseline = call_baseline.replace('baseline::', 'baseline_check::')

        snapshot_helpers, input_snapshot = "", ""
        if sig.get("single_size_parameter"):
            from .input_snapshot import CPP_HELPERS, snapshot_code
            snapshot_helpers = CPP_HELPERS
            parameter_types = {name: dtype for (_, dtype), (_, name) in
                               zip(sig.get("parameters", []), sig.get("parameter_order", []))}
            parameters = {pn: f"static_cast<long double>(static_cast<{parameter_types.get(pn, ti)}>({value}))"
                          for (ti, pn), value in zip(ints + doubles, verify_int_values + verify_double_values)}
            pointer_views = []
            for index, (ti, pn) in enumerate(pointers):
                shared = index > 0 and supports_alias_case and ti == pointers[0][0]
                buffer = f'(verification_alias ? "{first_pointer}" : "{pn}")' if shared else f'"{pn}"'
                offset = "verification_offset + (verification_alias_forward ? verification_distance : 0U) - (verification_alias_backward ? verification_distance : 0U)" if shared else "verification_offset"
                pointer_views.append((pn, buffer, offset))
            code = snapshot_code(parameters, pointer_views,
                [(pn, ti, f"{pn}_ref.data()", f"{pn}_ref.size()") for ti, pn in pointers],
                {"verification_mode": "verification_mode", "branch_profile": "branch_profile", "data_seed": "data_seed"})
            input_snapshot = "if(argc>1) {\n" + code + "\n}"

        return f"""\
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdlib>
#include <iomanip>
#include <iostream>
#include <limits>
#include <utility>
#include <vector>
{chr(10).join(extra_includes)}
{snapshot_helpers}

#ifndef __restrict
#define __restrict __restrict__
#endif

namespace baseline {{
#line 1 "original.cpp"
{original_code}
#line 1 "harness.cpp"
}}
{probe_namespace}

namespace candidate {{
{alias_counter_declarations}
#line 1 "candidate.cpp"
{optimized_code}
#line 1 "harness.cpp"
}}

/* ISSAVCT_FP_POLICY: {fp_policy.value} */
/* ISSAVCT_TIMING_PROTOCOL: paired_equal_repetitions_v2 */

static constexpr int SAMPLES = {self.performance_samples};
static constexpr int MAX_SAMPLES = {self.adaptive_max_samples};
static constexpr double ADAPTIVE_CV_TRIGGER = {self.adaptive_cv_trigger!r};
static constexpr int ADAPTIVE_ITERATION_MULTIPLIER = {self.adaptive_iteration_multiplier};
static constexpr int WARMUP_SAMPLES = {self.warmup_samples};
static constexpr int BENCH_ITERS = {self.benchmark_iterations};
static constexpr int MAX_BENCH_ITERS = 16384;
static constexpr double TARGET_SAMPLE_US = 10000.0;

template <typename Callable, typename Reset>
static double measure_once(
    Callable&& callable,
    Reset&& reset,
    volatile double& guard,
    int iterations
) {{
    reset();
    double local_guard = 0.0;
    const auto start = std::chrono::steady_clock::now();
    for (int iteration = 0; iteration < iterations; ++iteration) {{
        // Both kernels start from the same reset state and run the same number
        // of calls. Stateful inputs may evolve between calls within a sample.
        // A memory clobber prevents GCC/Clang from hoisting a pure reduction
        // out of this timing loop while adding no measured memory operation.
        __asm__ __volatile__("" ::: "memory");
        const double observed = callable();
        __asm__ __volatile__("" : "+m"(local_guard) : "r"(observed) : "memory");
        local_guard += observed;
    }}
    const auto finish = std::chrono::steady_clock::now();
    guard = guard + local_guard;
    return std::chrono::duration<double, std::micro>(finish - start).count()
        / iterations;
}}

static double sample_median(std::vector<double> values) {{
    std::sort(values.begin(), values.end());
    return values[values.size() / 2];
}}

static double preliminary_speedup_cv(
    const std::vector<double>& baseline_samples,
    const std::vector<double>& candidate_samples,
    double& median_speedup
) {{
    std::vector<double> speedups;
    speedups.reserve(baseline_samples.size());
    for (std::size_t index = 0; index < baseline_samples.size(); ++index) {{
        speedups.push_back(baseline_samples[index] / candidate_samples[index]);
    }}
    median_speedup = sample_median(speedups);
    std::vector<double> deviations;
    deviations.reserve(speedups.size());
    for (const double speedup : speedups) {{
        deviations.push_back(std::abs(speedup - median_speedup));
    }}
    const double mad = sample_median(deviations);
    return median_speedup > 0.0 ? 1.4826 * mad / median_speedup : 0.0;
}}

template <typename Baseline, typename ResetBaseline, typename Candidate, typename ResetCandidate>
static std::pair<int, int> measure_paired(
    Baseline&& baseline,
    ResetBaseline&& reset_baseline,
    Candidate&& candidate,
    ResetCandidate&& reset_candidate,
    volatile double& guard,
    std::vector<double>& baseline_samples,
    std::vector<double>& candidate_samples
) {{
    const double calibration_baseline =
        measure_once(baseline, reset_baseline, guard, BENCH_ITERS);
    const double calibration_candidate =
        measure_once(candidate, reset_candidate, guard, BENCH_ITERS);
    const int paired_iterations = std::max(
        BENCH_ITERS,
        std::min(
            MAX_BENCH_ITERS,
            static_cast<int>(std::ceil(
                TARGET_SAMPLE_US / std::max(0.001,
                    std::min(calibration_baseline, calibration_candidate))))
        )
    );
    int measured_iterations = paired_iterations;
    for (int warmup = 0; warmup < WARMUP_SAMPLES; ++warmup) {{
        if (warmup % 2 == 0) {{
            measure_once(baseline, reset_baseline, guard, paired_iterations);
            measure_once(candidate, reset_candidate, guard, paired_iterations);
        }} else {{
            measure_once(candidate, reset_candidate, guard, paired_iterations);
            measure_once(baseline, reset_baseline, guard, paired_iterations);
        }}
    }}
    baseline_samples.reserve(MAX_SAMPLES);
    candidate_samples.reserve(MAX_SAMPLES);
    const auto collect_sample = [&](int sample, int baseline_count, int candidate_count) {{
        double baseline_time = 0.0;
        double candidate_time = 0.0;
        if (sample % 2 == 0) {{
            baseline_time = measure_once(
                baseline, reset_baseline, guard, baseline_count);
            candidate_time = measure_once(
                candidate, reset_candidate, guard, candidate_count);
        }} else {{
            candidate_time = measure_once(
                candidate, reset_candidate, guard, candidate_count);
            baseline_time = measure_once(
                baseline, reset_baseline, guard, baseline_count);
        }}
        baseline_samples.push_back(baseline_time);
        candidate_samples.push_back(candidate_time);
    }};
    for (int sample = 0; sample < SAMPLES; ++sample) {{
        collect_sample(sample, paired_iterations, paired_iterations);
    }}
    double preliminary_speedup = 0.0;
    const double preliminary_cv = preliminary_speedup_cv(
        baseline_samples, candidate_samples, preliminary_speedup);
    if (
        MAX_SAMPLES > SAMPLES
        && preliminary_speedup > 1.0
        && preliminary_cv > ADAPTIVE_CV_TRIGGER
    ) {{
        measured_iterations = std::min(
            MAX_BENCH_ITERS,
            paired_iterations * ADAPTIVE_ITERATION_MULTIPLIER);
        // The pilot and the longer samples represent different stateful input
        // trajectories. Do not mix them in one final confidence interval.
        baseline_samples.clear();
        candidate_samples.clear();
        for (int sample = 0; sample < MAX_SAMPLES; ++sample) {{
            collect_sample(sample, measured_iterations, measured_iterations);
        }}
    }}
    return {{measured_iterations, measured_iterations}};
}}

static void print_samples(const std::vector<double>& samples) {{
    for (const double value : samples) {{
        std::cout << ' ' << value;
    }}
}}

int main(int argc, char** argv) {{
    {verify_size_def}
    {bench_size_def}
    const int verification_mode = argc > {verification_mode_arg_index}
        ? std::atoi(argv[{verification_mode_arg_index}]) : 0;
    const bool verification_alias_exact = verification_mode == 3;
    const bool verification_alias_forward = verification_mode == 4 || (verification_mode >= 201 && verification_mode <= 232);
    const bool verification_alias_backward = verification_mode == 5 || (verification_mode >= 301 && verification_mode <= 332);
    const bool verification_alias = verification_alias_exact || verification_alias_forward || verification_alias_backward;
    const std::size_t verification_distance = verification_mode >= 301 && verification_mode <= 332 ? verification_mode - 300 :
        verification_mode >= 201 && verification_mode <= 232 ? verification_mode - 200 : 1U;
    const std::size_t verification_offset =
        verification_alias_backward ? verification_distance : verification_mode == 1 ? 1U :
        (verification_mode >= 102 && verification_mode <= 107) ? static_cast<std::size_t>(verification_mode - 100) : 0U;
    const std::size_t verification_tail = verification_alias_forward ? verification_distance : 0U;
    const bool verification_special_values = verification_mode == 2;
    const std::size_t size = {verify_size_code};
    const std::size_t storage_size = size + verification_offset + verification_tail;
    const int branch_profile = argc > {branch_profile_arg_index}
        ? std::atoi(argv[{branch_profile_arg_index}]) : 0;
    const unsigned long long data_seed = argc > {data_seed_arg_index} ? std::strtoull(argv[{data_seed_arg_index}], nullptr, 10) : 0ULL;
    const std::size_t bench_size = {bench_size_code};

    {verify_decls}
    ;
    {chr(10).join(init_lines)}
    {chr(10).join(special_value_lines)}
    {probe.inputs() if probe else ''}
    {input_snapshot}

    {call_baseline}
    {call_candidate}
    const unsigned alias_path = {alias_path_expression};

    std::size_t mismatches = 0;
    const char* first_buffer = "none";
    std::size_t first_index = 0;
    long double first_expected = 0, first_actual = 0;
    auto record_mismatch = [&](const char* buffer, std::size_t index, long double expected, long double actual) {{
        if (mismatches == 0) {{ first_buffer = buffer; first_index = index; first_expected = expected; first_actual = actual; }}
        ++mismatches;
    }};
    double max_abs_diff = 0.0;
    {return_compare_loops}
    {chr(10).join(compare_loops)}

    if (argc > 1 || mismatches != 0) {{
        std::cout << std::setprecision(17)
                  << "__HPC_RESULT__ "
                  << (mismatches == 0 ? 1 : 0) << ' '
                  << mismatches << ' '
                  << max_abs_diff << " 0 0 0" {branch_output}
                  << " first_buffer=" << first_buffer << " first_index=" << first_index
                  << " first_expected=" << first_expected << " first_actual=" << first_actual
                  << " alias_path=" << alias_path << '\\n';
        return 0;
    }}

    {bench_decls}
    ;
    volatile double guard = 0.0;

    std::vector<double> baseline_samples;
    std::vector<double> candidate_samples;
    const std::pair<int, int> measurement_iterations = measure_paired(
        [&]() {{ {baseline_benchmark_call} }}, [&]() {{
{chr(10).join(reset_baseline_lines)}
        }},
        [&]() {{ {candidate_benchmark_call} }}, [&]() {{
{chr(10).join(reset_candidate_lines)}
        }},
        guard, baseline_samples, candidate_samples);
    const double baseline_time = sample_median(baseline_samples);
    const double candidate_time = sample_median(candidate_samples);

    std::cout << std::setprecision(17)
              << "__HPC_RESULT__ "
              << (mismatches == 0 ? 1 : 0) << ' '
              << mismatches << ' '
              << max_abs_diff << ' '
              << baseline_time << ' '
              << candidate_time << ' '
              << guard << ' '
              << baseline_samples.size() << ' '
              << measurement_iterations.first << ' '
              << measurement_iterations.second;
    print_samples(baseline_samples);
    print_samples(candidate_samples);
    std::cout {branch_output} << " alias_path=" << alias_path << '\\n';
    return 0;
}}
"""

    def _compile_and_run(
        self,
        code: str,
        config: CompilerConfig,
        compiler: str,
        *,
        run_arguments: list[list[str]] | None = None,
        run_case_ids: list[str] | None = None,
        measure_performance: bool = True,
        translation_units: list[dict] | None = None,
    ) -> dict[str, object]:
        def run_stage_process(command, *, stage, case_id=None, arguments=None, **limits):
            try:
                return self._run_process(command, **limits)
            except BenchmarkStageError:
                raise
            except BenchmarkError as exc:
                details = None
                if stage != "compile":
                    from .verification_feedback import execution_failure
                    details = execution_failure(str(exc), config.name, case_id, arguments)
                raise BenchmarkStageError(stage, str(exc), details=details) from exc

        with tempfile.TemporaryDirectory(prefix="hpc-benchmark-") as directory_name:
            directory = Path(directory_name)
            if self.sandbox_uid is not None and os.name == "posix":
                os.chown(
                    directory,
                    -1,
                    self.sandbox_gid if self.sandbox_gid is not None else -1,
                )
                directory.chmod(0o770)

            source = directory / "benchmark.cpp"
            executable = directory / (
                "benchmark.exe" if os.name == "nt" else "benchmark"
            )
            source.write_text(code, encoding="utf-8")
            if self.sandbox_uid is not None and os.name == "posix":
                os.chown(
                    source,
                    -1,
                    self.sandbox_gid if self.sandbox_gid is not None else -1,
                )
                source.chmod(0o660)

            objects=[]
            if translation_units:
                for index,unit in enumerate([{'code':code,'flags':config.flags},*translation_units]):
                    unit_source=directory/f'unit-{index}.cpp';unit_object=directory/f'unit-{index}.o'
                    unit_source.write_text(unit['code'],encoding='utf8');unit_source.chmod(0o644)
                    compiled = run_stage_process(
                        [compiler, *unit['flags'], '-fno-lto', '-c', str(unit_source),
                         '-o', str(unit_object)],
                        stage="compile", cwd=directory, timeout=self.compile_timeout,
                        memory_limit=1_500*1024*1024, cpu_limit=self.compile_timeout,
                    )
                    if compiled.returncode!=0:
                        raise BenchmarkStageError('compile',f'translation unit {index} failed: '+(compiled.stderr or compiled.stdout)[:3000])
                    objects.append(str(unit_object))
            compile_result = run_stage_process(
                [compiler, *config.flags, *objects, '-o', str(executable)] if objects else
                [compiler, *config.flags, str(source), '-o', str(executable)],
                stage="compile", cwd=directory, timeout=self.compile_timeout,
                memory_limit=1_500*1024*1024, cpu_limit=self.compile_timeout,
            )
            if compile_result.returncode!=0:
                raise BenchmarkStageError('compile','compilation failed: '+(compile_result.stderr or compile_result.stdout)[:3000])

            cases = run_arguments or ([[]] if measure_performance else [])
            case_ids: list[str | None] = list(run_case_ids or ())
            if measure_performance and run_arguments:
                cases = [*run_arguments, []]
                case_ids.append(None)
            if not cases:
                cases = [[]]
            if not case_ids:
                case_ids = [None] * len(cases)
            elif len(case_ids) < len(cases):
                case_ids.extend([None] * (len(cases) - len(case_ids)))

            valid = True
            mismatches = 0
            max_abs_diff = 0.0
            original_time = 0.0
            optimized_time = 0.0
            original_samples: list[float] = []
            optimized_samples: list[float] = []
            baseline_iterations_per_sample = 0
            optimized_iterations_per_sample = 0
            alias_path_mask = 0
            alias_guard_required = "ISSAVCT_ALIAS_INSTRUMENTATION_V1" in code
            case_results: list[dict[str, object]] = []
            for case_id, arguments in zip(case_ids, cases):
                # ASan reserves a huge sparse virtual shadow mapping. RLIMIT_AS
                # makes otherwise valid binaries fail before main(), so rely on
                # the isolated runner container's 2 GiB physical-memory cap.
                run_memory_limit = (
                    None if "ASan" in config.name else 768 * 1024 * 1024
                )
                run_result = run_stage_process(
                    [str(executable), *arguments],
                    stage="sanitizer" if not measure_performance else "execute",
                    case_id=case_id,
                    arguments=arguments,
                    cwd=directory,
                    timeout=self.run_timeout,
                    memory_limit=run_memory_limit,
                    cpu_limit=max(2, self.run_timeout - 1),
                )
                if run_result.returncode != 0:
                    error = (run_result.stderr or run_result.stdout).strip()
                    from .verification_feedback import execution_failure
                    details = execution_failure(error, config.name, case_id, arguments)
                    raise BenchmarkStageError(
                        "sanitizer" if not measure_performance else "execute",
                        f"execution failed for args {arguments}: {details['raw_log'][:2000]}",
                        details=details,
                    )

                from .verification_feedback import parse_replay, locate_difference
                replay = parse_replay(run_result.stderr or "")

                marker = next(
                    (
                        line
                        for line in reversed(run_result.stdout.splitlines())
                        if line.startswith("__HPC_RESULT__ ")
                    ),
                    None,
                )
                if marker is None:
                    raise BenchmarkStageError(
                        "execute", "benchmark output did not contain a result marker"
                    )
                parts = marker.split()
                numeric_metrics={}
                for key in ('numerical_max_rel','numerical_max_scaled','numerical_samples','special_mismatches'):
                    entries=[p for p in parts if p.startswith(key+'=')]
                    if entries:
                        try:value=float(entries[0].split('=',1)[1])
                        except ValueError as exc:raise BenchmarkStageError('execute','Invalid numerical metric') from exc
                        if not math.isfinite(value) or value<0:raise BenchmarkStageError('execute','Invalid numerical metric')
                        numeric_metrics[key]=value;parts.remove(entries[0])
                counterexample = {}
                for key in ("first_buffer", "first_index", "first_expected", "first_actual"):
                    entries = [part for part in parts if part.startswith(key + "=")]
                    if entries:
                        counterexample[key] = entries[0].split("=", 1)[1]
                        parts.remove(entries[0])
                if counterexample.get("first_buffer") == "none":
                    counterexample = {}
                counterexample = locate_difference(counterexample, replay)
                branch_counts = {}
                for key in ('branch_true', 'branch_false'):
                    matches = [p for p in parts if p.startswith(key + '=')]
                    if matches:
                        try:
                            branch_counts[key] = int(matches[0].split('=')[1])
                        except ValueError as exc:
                            raise BenchmarkStageError("execute", "branch marker was not numeric") from exc
                        parts.remove(matches[0])
                case_alias_path = 0
                if parts and parts[-1].startswith("alias_path="):
                    try:
                        case_alias_path = int(parts[-1].split("=", 1)[1])
                    except ValueError as exc:
                        raise BenchmarkStageError(
                            "execute", "alias path marker was not numeric"
                        ) from exc
                    parts = parts[:-1]
                if len(parts) < 7:
                    raise BenchmarkStageError(
                        "execute", "benchmark output had an invalid shape"
                    )

                try:
                    case_valid = parts[1] == "1"
                    case_mismatches = int(parts[2])
                    case_max_diff = float(parts[3])
                    case_original_time = float(parts[4])
                    case_optimized_time = float(parts[5])
                except ValueError as exc:
                    raise BenchmarkStageError(
                        "execute", "benchmark output was not numeric"
                    ) from exc

                case_original_samples: list[float] = []
                case_optimized_samples: list[float] = []
                case_baseline_iterations = 0
                case_optimized_iterations = 0
                if len(parts) > 7:
                    if len(parts) < 10:
                        raise BenchmarkStageError(
                            "execute", "benchmark sample metadata was incomplete"
                        )
                    try:
                        sample_count = int(parts[7])
                        case_baseline_iterations = int(parts[8])
                        case_optimized_iterations = int(parts[9])
                    except ValueError as exc:
                        raise BenchmarkStageError(
                            "execute", "benchmark sample metadata was not numeric"
                        ) from exc
                    if (
                        sample_count < 1
                        or case_baseline_iterations < 1
                        or case_optimized_iterations < 1
                        or len(parts) != 10 + 2 * sample_count
                    ):
                        raise BenchmarkStageError(
                            "execute", "benchmark sample payload had an invalid shape"
                        )
                    try:
                        case_original_samples = [
                            float(value) for value in parts[10:10 + sample_count]
                        ]
                        case_optimized_samples = [
                            float(value) for value in parts[10 + sample_count:]
                        ]
                    except ValueError as exc:
                        raise BenchmarkStageError(
                            "execute", "benchmark samples were not numeric"
                        ) from exc

                if not all(math.isfinite(value) for value in (
                    case_max_diff, case_original_time, case_optimized_time
                )):
                    raise BenchmarkStageError(
                        "execute", "benchmark returned non-finite metrics"
                    )
                if not all(
                    math.isfinite(value) and value > 0
                    for value in case_original_samples + case_optimized_samples
                ):
                    raise BenchmarkStageError(
                        "execute", "benchmark returned invalid timing samples"
                    )
                valid = valid and case_valid
                alias_path_mask |= case_alias_path
                mismatches += case_mismatches
                max_abs_diff = max(max_abs_diff, case_max_diff)
                if not arguments:
                    original_time = case_original_time
                    optimized_time = case_optimized_time
                    original_samples = case_original_samples
                    optimized_samples = case_optimized_samples
                    baseline_iterations_per_sample = case_baseline_iterations
                    optimized_iterations_per_sample = case_optimized_iterations
                case_results.append({
                    **numeric_metrics,
                    **branch_counts,
                    "arguments": arguments,
                    "case_id": case_id,
                    "valid": case_valid,
                    "mismatches": case_mismatches,
                    "max_abs_diff": case_max_diff,
                    "counterexample": counterexample or None,
                    "replay": replay if not case_valid else None,
                    "alias_guard_path": (
                        "both" if case_alias_path == 3
                        else "fallback" if case_alias_path == 2
                        else "fast" if case_alias_path == 1
                        else "none"
                    ),
                })

            fast_path_verified = bool(alias_path_mask & 1)
            fallback_path_verified = bool(alias_path_mask & 2)
            both_paths_verified = fast_path_verified and fallback_path_verified
            branch_coverage = (coverage_summary(case_results)
                               if 'namespace baseline_check' in code else {'required': False})
            if branch_coverage.get('required'):
                valid = valid and branch_coverage['verified']
            if alias_guard_required and run_arguments:
                valid = valid and both_paths_verified
            statistics: dict[str, object] = {}
            if measure_performance and original_samples and optimized_samples:
                statistics = summarize_paired_timings(
                    original_samples, optimized_samples
                )
                speedup = float(statistics["speedup"])
                original_time = float(statistics["original_median_us"])
                optimized_time = float(statistics["optimized_median_us"])
            else:
                speedup = (
                    original_time / max(optimized_time, 0.001)
                    if measure_performance
                    else None
                )
            return {
                "config": config.name,
                "original": round(original_time, 6),
                "optimized": round(optimized_time, 6),
                "speedup": round(speedup, 6) if speedup is not None else None,
                "valid": valid,
                "mismatches": mismatches,
                "max_abs_diff": max_abs_diff,
                "cases": case_results,
                "branch_coverage": branch_coverage,
                "iterations_per_sample": min(
                    baseline_iterations_per_sample,
                    optimized_iterations_per_sample,
                ),
                "baseline_iterations_per_sample": baseline_iterations_per_sample,
                "optimized_iterations_per_sample": optimized_iterations_per_sample,
                "timing_protocol": (
                    "not_measured" if not original_samples else
                    "restored_original_global_arrays_v4" if
                    "ISSAVCT_TIMING_PROTOCOL: restored_original_global_arrays_v4" in code else
                    "paired_equal_repetitions_v2" if
                    "ISSAVCT_TIMING_PROTOCOL: paired_equal_repetitions_v2" in code else "legacy"
                ),
                "adaptive_sampling_used": len(original_samples) > self.performance_samples,
                "initial_sample_count": self.performance_samples,
                "adaptive_max_sample_count": self.adaptive_max_samples,
                "adaptive_cv_trigger": self.adaptive_cv_trigger,
                "adaptive_iteration_multiplier": self.adaptive_iteration_multiplier,
                "alias_guard": {
                    "required": alias_guard_required,
                    "range_proof": alias_guard_required,
                    "fast_path_verified": fast_path_verified,
                    "fallback_path_verified": fallback_path_verified,
                    "both_paths_verified": both_paths_verified,
                },
                **statistics,
            }

    def _run_process(
        self,
        command: list[str],
        *,
        cwd: Path,
        timeout: int,
        memory_limit: int | None,
        cpu_limit: int,
    ) -> subprocess.CompletedProcess[str]:
        environment = {
            "PATH": os.getenv(
                "PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
            ),
            "HOME": str(cwd),
            "TMPDIR": str(cwd),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "ASAN_OPTIONS": "detect_leaks=0:abort_on_error=1",
            "UBSAN_OPTIONS": "print_stacktrace=1:halt_on_error=1",
        }
        preexec: Callable[[], None] | None = None
        if os.name == "posix":
            preexec = self._preexec(memory_limit=memory_limit, cpu_limit=cpu_limit)

        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            preexec_fn=preexec,
            creationflags=(
                subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            ),
        )
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
            stdout, stderr = process.communicate()
            raise BenchmarkError(f"process exceeded the {timeout}s timeout") from exc
        return subprocess.CompletedProcess(
            command, process.returncode, stdout=stdout, stderr=stderr
        )

    def _preexec(
        self, *, memory_limit: int | None, cpu_limit: int
    ) -> Callable[[], None]:
        sandbox_uid = self.sandbox_uid
        sandbox_gid = self.sandbox_gid

        def configure() -> None:
            os.setsid()
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            resource.setrlimit(resource.RLIMIT_FSIZE, (32 * 1024 * 1024,) * 2)
            resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
            resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))
            if memory_limit is not None:
                resource.setrlimit(resource.RLIMIT_AS, (memory_limit, memory_limit))
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_limit, cpu_limit + 1))

            if sandbox_gid is not None:
                os.setgroups([])
                os.setgid(sandbox_gid)
            if sandbox_uid is not None:
                os.setuid(sandbox_uid)

            libc = ctypes.CDLL(None)
            pr_set_no_new_privs = 38
            if libc.prctl(pr_set_no_new_privs, 1, 0, 0, 0) != 0:
                os._exit(126)

        return configure
