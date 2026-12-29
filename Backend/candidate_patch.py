"""Bound direct model edits to one function; check again inside the runner."""
from __future__ import annotations

import hashlib
import re

import clang.cindex as c

from .analyzer import setup_clang
from .benchmarker import _signature_contract, validate_benchmark_source as _validate_source, BenchmarkPolicyError


class PatchRejected(ValueError):
    pass


def validate_benchmark_source(source):
    try:
        return _validate_source(source)
    except BenchmarkPolicyError as exc:
        raise PatchRejected(str(exc)) from exc


HEADERS = {"immintrin.h", "cstdint", "cstddef", "cstring"}
INTRINSICS = re.compile(
    r"^_mm(?:256)?_(?!(?:setcsr|getcsr)$)"
    r"(?:loadu?|storeu?|maskload|maskstore|(?:mask_)?i(?:32|64)gather|undefined|set|"
    r"add|sub|mul|div|min|max|sqrt|cmp|blend|permute|shuffle|hadd|hsub|extract|insert|"
    r"cast|unpack|and|or|xor|movemask|slli|srli|srai|packs|packus|cvtt?|test|abs|"
    r"sign|broadcast|zero)[A-Za-z0-9_]*$"
)
FP_STATE_CALLS = {'_mm_setcsr', '_mm_getcsr',
                  '__builtin_ia32_ldmxcsr', '__builtin_ia32_stmxcsr'}
# Clang exposes these standard intrinsic macros as their pure SIMD builtins.
# Keep the set explicit: arbitrary compiler builtins and external calls remain forbidden.
MACRO_BUILTINS = {"__builtin_ia32_cmppd256", "__builtin_ia32_cmpps256", "__builtin_ia32_cmppd", "__builtin_ia32_cmpps",
                  "__builtin_ia32_vextractf128_ps256", "__builtin_ia32_vextractf128_pd256",
                  "__builtin_ia32_extract128i256", "__builtin_ia32_vinsertf128_ps256",
                  "__builtin_ia32_vinsertf128_pd256", "__builtin_ia32_insert128i256"}
MACRO_BUILTINS.update('__builtin_ia32_gather'+index+'_'+dtype+width
    for index in ('d','q') for dtype in ('pd','ps','d','q') for width in ('','256'))
# Public AVX/SSE permutations expand to these exact, pure vector operations
# under Clang. This is not a wildcard permission for compiler builtins.
MACRO_BUILTINS.update({
    '__builtin_ia32_vpermilps', '__builtin_ia32_vpermilpd',
    '__builtin_ia32_vpermilps256', '__builtin_ia32_vpermilpd256',
    '__builtin_ia32_vpermilvarps', '__builtin_ia32_vpermilvarpd',
    '__builtin_ia32_vpermilvarps256', '__builtin_ia32_vpermilvarpd256',
    '__builtin_ia32_vperm2f128_ps256', '__builtin_ia32_vperm2f128_pd256',
    '__builtin_ia32_vperm2f128_si256',
    '__builtin_ia32_shufps', '__builtin_ia32_shufpd',
    '__builtin_ia32_shufps256', '__builtin_ia32_shufpd256',
    '__builtin_ia32_pshufd', '__builtin_ia32_pshufd256',
    '__builtin_ia32_pshufhw', '__builtin_ia32_pshufhw256',
    '__builtin_ia32_pshuflw', '__builtin_ia32_pshuflw256',
    '__builtin_ia32_permti256',
})
FMA_INTRINSICS = {
    '_mm' + width + '_' + operation + '_' + dtype
    for width in ('', '256')
    for operation in ('fmadd', 'fmsub', 'fnmadd', 'fnmsub', 'fmaddsub', 'fmsubadd')
    for dtype in ('ps', 'pd')
} | {
    '_mm_' + operation + '_' + dtype
    for operation in ('fmadd', 'fmsub', 'fnmadd', 'fnmsub')
    for dtype in ('ss', 'sd')
}
FMA_MACRO_BUILTINS = {
    '__builtin_ia32_v' + operation + dtype + width
    for operation in ('fmadd', 'fmaddsub')
    for dtype in ('ps', 'pd')
    for width in ('', '256')
} | {'__builtin_ia32_vfmaddss3', '__builtin_ia32_vfmaddsd3'}


def function_contract(source):
    """Parse only source-file declarations; SDK declarations are not user code."""
    setup_clang()
    filename = "generation.cpp"
    tu = c.Index.create().parse(filename, args=["-x", "c++", "-std=c++17", "-mavx2"],
                               unsaved_files=[(filename, source)])
    definitions = [n for n in tu.cursor.get_children()
                   if n.location.file and n.location.file.name == filename]
    functions = [n for n in definitions if n.kind == c.CursorKind.FUNCTION_DECL and n.is_definition()]
    from .tsvc_context import split_context
    context = split_context(source)
    if context:
        boundary = source.index('// ISAC_TSVC_KERNEL_BEGIN\n') + len('// ISAC_TSVC_KERNEL_BEGIN\n')
        kernel_definitions = [n for n in definitions if n.extent.start.offset >= len(source[:boundary].encode())]
        functions = [n for n in kernel_definitions if n.kind == c.CursorKind.FUNCTION_DECL and n.is_definition()]
        if len(functions) != 1 or len(kernel_definitions) != 1:
            raise PatchRejected("В неизменной среде TSVC нужна ровно одна вычислительная функция.")
    elif len(functions) != 1 or len(definitions) != 1:
        raise PatchRejected("Нужна одна самостоятельная функция без глобального состояния и дополнительных объявлений.")
    fn = functions[0]
    signature = (fn.spelling, fn.result_type.get_canonical().spelling,
                 tuple((p.spelling, p.type.get_canonical().spelling) for p in fn.get_arguments()))
    return tu, fn, signature


def harness_contract(source):
    from .tsvc_context import contract
    contextual = contract(source)
    if contextual:
        return contextual
    sig = validate_benchmark_source(source)
    _, _, signature = function_contract(source)
    if len(sig["ints"]) != 1 or not 1 <= len(sig["pointers"]) <= 6 or sig.get("others"):
        from .generated_matrix import matrix_contract
        contract = matrix_contract(source, sig, signature)
        if contract is not None:
            return contract
        raise PatchRejected("Обвязка поддерживает один размер и 1–6 массивов либо распознанное dot/update-ядро плоской матрицы с rows/lda/start/n. Для этой функции нужна отдельная обвязка.")
    if any(t not in {"double", "float", "int"} for t, _ in sig["pointers"]):
        raise PatchRejected("Обвязка поддерживает массивы double/float/int.")
    return {"version": "generated-v3-input-snapshot", "signature": signature, "size_parameter": sig["ints"][0][1],
            "pointers": sig["pointers"], "scalars": sig["doubles"],
            "scope": "existing bounded numerical harness; qualification on its recorded inputs",
            "input_recipe": "Per-pointer seed 17 + 7919*index; integer LCG mod 10007, signed FP LCG mod 20011 / 10007; rotated special values and branch profiles.",
            "counterexample_index_unit": "index in the complete backing buffer, including alignment/alias padding",
            "size_domain": "non-negative sizes; test dimensions recorded in verification_matrix/boundary_cases",
            "floating_point_policy": "exact numeric equality; signed zero distinguished; NaNs compared as NaNs"}


def validate_candidate(original, candidate, numerical_contract=None):
    from .numerical_contract import contract as numeric_contract
    from .numerical_contract import validate
    try:
        numeric = validate(
            numeric_contract('strict') if numerical_contract is None else numerical_contract
        )
    except ValueError as exc:
        raise PatchRejected(str(exc)) from exc
    fma_calls = (
        FMA_INTRINSICS | FMA_MACRO_BUILTINS if numeric['mode'] == 'tolerance' else set()
    )
    if len(candidate.encode()) > 100_000:
        raise PatchRejected("Кандидат превышает предел размера.")
    from .tsvc_context import source_case, split_context
    contextual = source_case(original)
    if contextual:
        if not split_context(candidate):
            raise PatchRejected("Удалена неизменная среда TSVC.")
        if split_context(candidate)[0] != split_context(original)[0]:
            raise PatchRejected("Среда и типы аргументов кандидата должны совпадать с исходником.")
    else:
        original_sig = validate_benchmark_source(original)
        candidate_sig = validate_benchmark_source(candidate)
        if _signature_contract(original_sig) != _signature_contract(candidate_sig):
            raise PatchRejected("Модель изменила публичную сигнатуру.")
    _, _, original_contract = function_contract(original)
    tu, fn, candidate_contract = function_contract(candidate)
    if original_contract != candidate_contract:
        raise PatchRejected("Имена/типы параметров и сигнатура должны сохраняться.")
    checked_body = split_context(candidate)[1] if contextual else candidate
    clean = re.sub(r"//[^\n]*|/\*.*?\*/", "", checked_body, flags=re.S)
    if any(re.search(r'\b' + re.escape(name) + r'\b', clean) for name in FP_STATE_CALLS):
        raise PatchRejected('Изменение или чтение состояния FP запрещено.')
    forbidden = (
        r"\b(?:new|delete|static|thread_local|volatile|throw|try|catch|asm|__asm__?|"
        r"__attribute__|alignas|__builtin_assume_aligned|__builtin_assume|"
        r"__builtin_unreachable)\b"
    )
    if re.search(forbidden, clean) or (not contextual and re.search(r'\bgoto\b',clean)):
        raise PatchRejected("Кандидат содержит неподдержанную операцию, состояние или обещание компилятору.")
    if re.search(r"\b(?:restrict|__restrict(?:__)?)\b", candidate) and len(re.findall(r"\b(?:restrict|__restrict(?:__)?)\b", candidate)) > len(re.findall(r"\b(?:restrict|__restrict(?:__)?)\b", original)):
        raise PatchRejected("Нельзя усиливать обещания restrict.")
    for line in checked_body.splitlines():
        if line.strip().startswith(("#", "%:")) and not re.fullmatch(r"\s*#\s*include\s*<(?:(?:immintrin\.h)|cstdint|cstddef|cstring)>\s*", line):
            raise PatchRejected("В модели разрешены только согласованные include; macros и pragma запрещены.")
    nodes = [fn]
    while nodes:
        node = nodes.pop()
        nodes.extend(node.get_children())
        if node.spelling in FP_STATE_CALLS:
            raise PatchRejected('Изменение или чтение состояния FP запрещено.')
        if node.kind.name in {'ASM_STMT', 'GCC_ASM_STMT', 'MS_ASM_STMT'}:
            raise PatchRejected('Ассемблерная вставка запрещена.')
        if contextual and node.kind == c.CursorKind.VAR_DECL and node.spelling == 'tsvc_observed_scalar':
            raise PatchRejected('Локальная переменная не должна скрывать наблюдаемый глобальный результат tsvc_observed_scalar.')
        if node.kind == c.CursorKind.VAR_DECL and node.type.kind == c.TypeKind.VARIABLEARRAY:
            raise PatchRejected('Нельзя добавлять динамически выделяемые временные массивы или расширение C++ с массивом переменной длины.')
        if node.kind == c.CursorKind.CALL_EXPR:
            callee = node.referenced
            if callee is None or callee.kind != c.CursorKind.FUNCTION_DECL:
                raise PatchRejected('Косвенный или неизвестный вызов запрещён.')
            name = node.spelling
            trusted_calls = {"test", "f", "s471s", "s151s", "s152s", "tsvc_exit", "fabsf", "sinf", "cosf"} if contextual else set()
            allowed = (
                {"memcpy", "memmove", "memset"}
                | MACRO_BUILTINS | trusted_calls | fma_calls
            )
            if name not in allowed and not INTRINSICS.fullmatch(name):
                raise PatchRejected(f"Вызов {name or '(неизвестный)'} не разрешён в первой версии.")
    # Compilation diagnostics belong to the attempt feedback, not a claim of equivalence.
    return [str(d) for d in tu.diagnostics if d.severity >= c.Diagnostic.Error]


def apply_response(source, function, headers, *, validate=True):
    if any(h not in HEADERS for h in headers):
        raise PatchRejected("Недопустимый заголовок.")
    tu, fn, _ = function_contract(source)
    raw = source.encode()
    replacement = function.strip()
    # Accept a redundant allowed include prelude without changing the generated body.
    # The exact response stays in history; headers are moved to the TU prefix.
    lines = replacement.splitlines()
    headers = list(headers)
    while lines:
        if not lines[0].strip():
            lines.pop(0)
            continue
        match = re.fullmatch(r"\s*#\s*include\s*<([^>]+)>\s*", lines[0])
        if not match:
            break
        if match[1] not in HEADERS:
            raise PatchRejected("Недопустимый заголовок в ответе модели.")
        headers.append(match[1])
        lines.pop(0)
    replacement = "\n".join(lines)
    if re.search(r"(?m)^\s*#", replacement):
        raise PatchRejected("Include должны быть переданы отдельно от функции.")
    result = (raw[:fn.extent.start.offset] + replacement.encode() + raw[fn.extent.end.offset:]).decode()
    result = "".join(f"#include <{h}>\n" for h in dict.fromkeys(headers)) + result
    if validate:
        validate_candidate(source, result)
    return result


def digest(code):
    return hashlib.sha256(code.encode()).hexdigest()


def function_digest(source):
    """Identity of the function tokens, preserving literals and public names.

    This detects formatting/comment/include-only repeats, not semantic
    equivalence. No transformations or assumptions about loop shapes are used.
    """
    import json
    _, fn, _ = function_contract(source)
    tokens = [token.spelling for token in fn.get_tokens() if token.kind != c.TokenKind.COMMENT]
    return digest(json.dumps(tokens, ensure_ascii=False, separators=(",", ":")))


def duplicate_candidate(original, candidate, attempts):
    identity = function_digest(candidate)
    if identity == function_digest(original):
        return {"identity": "function_tokens_v1", "reason": "same_as_source", "function_sha256": identity}
    headers = lambda text: re.findall(r"(?m)^\s*#\s*include\s*<([^>]+)>", text)
    for attempt in reversed(attempts):
        for revision in reversed(attempt.get("revisions", [])):
            try:
                previous_identity = revision.get("function_sha256") or function_digest(revision["code"])
            except ValueError:
                continue
            if previous_identity != identity:
                continue
            feedback = attempt.get("confirmation") or attempt.get("feedback") or {}
            if (attempt.get("checked_revision") == revision["number"] and feedback.get("failure_stage") == "compile"
                    and headers(candidate) != headers(revision["code"])):
                # Adding a missing declaration can repair compilation without
                # changing function tokens. This still requires fresh checks.
                continue
            return {"identity": "function_tokens_v1", "reason": "previous_function",
                    "function_sha256": identity, "attempt": attempt["number"], "revision": revision["number"]}
    return None
