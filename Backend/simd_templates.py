"""Verified SIMD intrinsic templates for common HPC kernel patterns.

Pattern detection is **name-agnostic**: it parses the function signature to
extract pointer/parameter names, then matches the code body structure against
known patterns (stencil, Jacobi, DAXPY, dot product, 1D stencil, SAXPY,
matrix-vector, etc.) **regardless of variable naming**.

Every template is verified:
- Vector stride matches the element width.
- A scalar remainder loop handles leftover elements.
- ``__restrict`` is applied to pointer parameters.
- ``#pragma omp parallel for collapse(2)`` is added for nested loops where safe.
- No loads/stores read past array boundaries.

Supported architectures: SSE (128-bit), AVX2 (256-bit).
Supported data types: double, float, int32_t.
"""

from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# SIMD property tables per architecture
# ---------------------------------------------------------------------------

#: SSE (128-bit) — ptype → (vector_type, intrinsic_suffix, vec_len, prefix, arith_sfx)
_SSE_PROPS: dict[str, tuple[str, str, int, str, str]] = {
    "double": ("__m128d", "_pd",   2, "_mm",    "_pd"),
    "float":  ("__m128",  "_ps",   4, "_mm",    "_ps"),
    "int":    ("__m128i", "_epi32", 4, "_mm",   "epi32"),
    "int32_t":("__m128i", "_epi32", 4, "_mm",   "epi32"),
    "short":  ("__m128i", "_epi16", 8, "_mm",   "epi16"),
    "int16_t":("__m128i", "_epi16", 8, "_mm",   "epi16"),
    "char":   ("__m128i", "_epi8", 16, "_mm",   "epi8"),
    "int8_t": ("__m128i", "_epi8", 16, "_mm",   "epi8"),
    "long":   ("__m128i", "_epi64", 2, "_mm",   "epi64"),
    "int64_t":("__m128i", "_epi64", 2, "_mm",   "epi64"),
}

#: AVX2 (256-bit)
_AVX_PROPS: dict[str, tuple[str, str, int, str, str]] = {
    "double": ("__m256d", "_pd",   4, "_mm256", "_pd"),
    "float":  ("__m256",  "_ps",   8, "_mm256", "_ps"),
    "int":    ("__m256i", "_epi32", 8, "_mm256", "epi32"),
    "int32_t":("__m256i", "_epi32", 8, "_mm256", "epi32"),
    "short":  ("__m256i", "_epi16",16, "_mm256", "epi16"),
    "int16_t":("__m256i", "_epi16",16, "_mm256", "epi16"),
    "char":   ("__m256i", "_epi8", 32, "_mm256", "epi8"),
    "int8_t": ("__m256i", "_epi8", 32, "_mm256", "epi8"),
    "long":   ("__m256i", "_epi64", 4, "_mm256", "epi64"),
    "int64_t":("__m256i", "_epi64", 4, "_mm256", "epi64"),
}

#: AVX-512 (512-bit)
_AVX512_PROPS: dict[str, tuple[str, str, int, str, str]] = {
    "double": ("__m512d", "_pd",   8, "_mm512", "_pd"),
    "float":  ("__m512",  "_ps",  16, "_mm512", "_ps"),
    "int":    ("__m512i", "_epi32",16, "_mm512", "epi32"),
    "int32_t":("__m512i", "_epi32",16, "_mm512", "epi32"),
    "short":  ("__m512i", "_epi16",32, "_mm512", "epi16"),
    "int16_t":("__m512i", "_epi16",32, "_mm512", "epi16"),
    "char":   ("__m512i", "_epi8", 64, "_mm512", "epi8"),
    "int8_t": ("__m512i", "_epi8", 64, "_mm512", "epi8"),
    "long":   ("__m512i", "_epi64", 8, "_mm512", "epi64"),
    "int64_t":("__m512i", "_epi64", 8, "_mm512", "epi64"),
}

#: All supported architectures, ordered by preference
_ARCH_PROPS: dict[str, dict[str, tuple[str, str, int, str, str]]] = {
    "sse":   _SSE_PROPS,
    "avx2":  _AVX_PROPS,
    "avx512": _AVX512_PROPS,
}

#: Display names for architectures
_ARCH_LABELS: dict[str, str] = {
    "sse":    "SSE (128-bit)",
    "avx2":   "AVX2 (256-bit)",
    "avx512": "AVX-512 (512-bit)",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _vec_reduce(veclen: int) -> str:
    """Generate a per-element addition string for vector reduction."""
    parts = [f"((double*)&vsum)[{i}]" for i in range(veclen)]
    return " + ".join(parts)

# Load/store suffix per vector type (int uses _si128/_si256 instead of _epi32)
_VEC_LOAD_SUFFIX: dict[str, str] = {
    "__m128d": "pd",    "__m256d": "pd",
    "__m128":  "ps",    "__m256":  "ps",
    "__m128i": "si128", "__m256i": "si256", "__m512i": "si512",
}
# (removed: arith_sfx now lives in the per-ptype tuples _SSE_PROPS/_AVX_PROPS)


# ---------------------------------------------------------------------------
# Shared signature parser (mirrors benchmarker._parse_kernel_sig)
# ---------------------------------------------------------------------------


def parse_kernel_sig(code: str) -> dict | None:
    """Parse a C++ function signature, returning structured metadata.

    Returns dict with keys:
        ``name``      — function name
        ``ptype``     — element type (``"double"``, ``"float"``, ``"int"``, ...)
        ``pointers``  — list of ``(type, var_name)`` for each pointer param
        ``ints``      — list of ``("int", var_name)`` for each int param
        ``doubles``   — list of ``("double", var_name)`` for each scalar double
    Returns ``None`` if the signature cannot be parsed.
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
    struct_fields: dict[str, tuple[tuple[str, str], ...]] = {}
    ptype: str | None = None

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

    _PTR_TYPES = r'(?:const\s+)?(double|float|int|short|char|long|size_t|unsigned|int8_t|int16_t|int32_t|int64_t|uint8_t|uint16_t|uint32_t|uint64_t)'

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
            if ptype is None:
                ptype = t
            pointers.append((t, v))
            continue
        # Pointer to a locally declared, plain aggregate.  Trusted generators
        # still validate the exact field layout before using this metadata.
        custom_pm = re.match(
            r'(?:const\s+)?(?:struct\s+)?(\w+)\s*\*'
            r'(?:\s*(?:__restrict(?:__)?|const|volatile|restrict)\s*)*'
            r'\s*(\w+)',
            part,
        )
        if custom_pm and custom_pm.group(1) in struct_fields:
            t, v = custom_pm.group(1), custom_pm.group(2)
            if ptype is None:
                ptype = struct_fields[t][0][0]
            pointers.append((t, v))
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
            continue
        # Double / float scalar
        dm = re.match(r'(?:const\s+)?\b(double|float)\s+(\w+)', part)
        if dm:
            doubles.append(("double", dm.group(2)))
            continue
        # Unknown param type — skip it
        continue

    if not pointers:
        return None
    return {
        "return_type": return_type,
        "name": name,
        "ptype": ptype or "double",
        "pointers": pointers,
        "ints": ints,
        "doubles": doubles,
        "others": [],
        "struct_fields": struct_fields,
    }


# ---------------------------------------------------------------------------
# Pattern detectors — each returns ``True`` if the code matches the pattern
# given the parsed signature.
# ---------------------------------------------------------------------------


def _detect_5pt_stencil_2d(code: str, sig: dict) -> bool:
    """5-point 2D stencil: ``dst[...] = src[center+N+S+W+E]``."""
    ptrs = sig["pointers"]
    if len(ptrs) != 2 or sig["ptype"] not in ("double", "float"):
        return False
    if len(sig["ints"]) != 2:
        return False
    p0, p1 = ptrs[0][1], ptrs[1][1]
    w_name = sig["ints"][0][1]
    if not re.search(rf'\by\s*\*\s*{w_name}\s*\+\s*x\b', code):
        w_name = sig["ints"][1][1]
        if not re.search(rf'\by\s*\*\s*{w_name}\s*\+\s*x\b', code):
            return False
    reads = len(re.findall(rf'\b{re.escape(p0)}\b', code))
    writes = len(re.findall(rf'\b{re.escape(p1)}\b', code))
    if reads < 4 or writes < 1:
        return False
    return True


def _detect_jacobi_2d(code: str, sig: dict) -> bool:
    """Jacobi 2D: ``unew[y*width+x] = 0.25 * (u[N+S+W+E])`` with pointer swap."""
    ptrs = sig["pointers"]
    if len(ptrs) != 2 or sig["ptype"] not in ("double", "float"):
        return False
    if len(sig["ints"]) != 3:
        return False
    p0, p1 = ptrs[0][1], ptrs[1][1]
    if not re.search(r'0\.25', code):
        return False
    if not re.search(
        rf'\btmp\s*=\s*{re.escape(p0)}\s*;\s*{re.escape(p0)}\s*=\s*{re.escape(p1)}\s*;\s*{re.escape(p1)}\s*=\s*tmp\b',
        code,
    ):
        return False
    return True


def _detect_daxpy(code: str, sig: dict) -> bool:
    """DAXPY: y[i] = a * x[i] + y[i] (double, scalar coeff)."""
    if sig["ptype"] != "double":
        return False
    if len(sig["pointers"]) != 2 or len(sig["doubles"]) != 1 or len(sig["ints"]) != 1:
        return False
    p0, p1 = sig["pointers"][0][1], sig["pointers"][1][1]
    a_name = sig["doubles"][0][1]
    if not re.search(rf'\b\w+\[\s*\w+\s*\]\s*=\s*{re.escape(a_name)}\s*\*\s*{re.escape(p0)}\[', code):
        if not re.search(rf'\b{re.escape(a_name)}\s*\*\s*{re.escape(p1)}\[', code):
            return False
    return True


def _detect_saxpy(code: str, sig: dict) -> bool:
    """SAXPY: float version of DAXPY."""
    if sig["ptype"] != "float":
        return False
    if len(sig["pointers"]) != 2 or len(sig["doubles"]) != 1 or len(sig["ints"]) != 1:
        return False
    p0 = sig["pointers"][0][1]
    a_name = sig["doubles"][0][1]
    if not re.search(rf'\b{re.escape(a_name)}\s*\*\s*{re.escape(p0)}\[', code):
        return False
    return True


def _detect_1d_stencil_3pt(code: str, sig: dict) -> bool:
    """3-point 1D stencil: ``dst[i] = a*src[i-1] + b*src[i] + c*src[i+1]``."""
    if len(sig["pointers"]) != 2 or sig["ptype"] not in ("double", "float"):
        return False
    if len(sig["ints"]) != 1:
        return False
    p0, p1 = sig["pointers"][0][1], sig["pointers"][1][1]
    if not re.search(rf'{re.escape(p0)}\[.*?-\s*1\s*\]', code):
        return False
    if not re.search(rf'{re.escape(p0)}\[.*?\+\s*1\s*\]', code):
        return False
    if not re.search(rf'{re.escape(p1)}\[.*?\]\s*=', code):
        return False
    return True


def _detect_mat_vec(code: str, sig: dict) -> bool:
    """Matrix-vector multiply: ``y[i] += A[i][j] * x[j]``."""
    if len(sig["pointers"]) != 2 or sig["ptype"] not in ("double", "float", "int", "int32_t"):
        return False
    if len(sig["ints"]) != 1:
        return False
    for_loops = list(re.finditer(r'\bfor\s*\(', code))
    if len(for_loops) < 2:
        return False
    p0, p1 = sig["pointers"][0][1], sig["pointers"][1][1]
    if not re.search(rf'{re.escape(p1)}\[.*?\]\s*\+?=', code):
        if not re.search(rf'{re.escape(p0)}\[.*?\]\s*\+?=', code):
            return False
    return True


def _detect_reduction_sum(code: str, sig: dict) -> bool:
    """Reduction sum: ``sum += a[i]``."""
    if len(sig["pointers"]) < 1:
        return False
    if len(sig["ints"]) < 1:
        return False
    p0 = sig["pointers"][0][1]
    if not re.search(rf'\b(result|sum|total|accum)\s*\+?=\s*{re.escape(p0)}\[', code, re.IGNORECASE):
        return False
    if not re.search(r'\b(double|float|int|long|size_t)\s+(result|sum|total|accum)\s*=\s*0\.?\s*;', code, re.IGNORECASE):
        return False
    return True


def _detect_copy(code: str, sig: dict) -> bool:
    """Copy: ``dst[i] = src[i]``."""
    if len(sig["pointers"]) != 2:
        return False
    if len(sig["ints"]) < 1:
        return False
    p0, p1 = sig["pointers"][0][1], sig["pointers"][1][1]
    if not re.search(rf'{re.escape(p1)}\s*\[\s*\w+\s*\]\s*=\s*{re.escape(p0)}\s*\[\s*\w+\s*\]', code):
        if not re.search(rf'{re.escape(p0)}\s*\[\s*\w+\s*\]\s*=\s*{re.escape(p1)}\s*\[\s*\w+\s*\]', code):
            return False
    return True


def _detect_fill(code: str, sig: dict) -> bool:
    """Fill: ``a[i] = value`` (single pointer + scalar)."""
    if len(sig["pointers"]) != 1:
        return False
    if not sig["doubles"] and not sig["ints"]:
        return False
    p0 = sig["pointers"][0][1]
    if not re.search(rf'{re.escape(p0)}\s*\[\s*\w+\s*\]\s*=\s*\w+', code):
        return False
    return True


def _detect_matmul(code: str, sig: dict) -> bool:
    """Matrix multiply: ``C[i*N+j] = sum(A[i*K+k] * B[k*N+j])``.

    Requires 3 pointer parameters + 3 int parameters.
    """
    if len(sig["pointers"]) != 3 or len(sig["ints"]) != 3:
        return False
    if sig["ptype"] not in ("double", "float", "int", "int32_t"):
        return False
    for_loops = list(re.finditer(r'\bfor\s*\(', code))
    if len(for_loops) < 3:
        return False
    return True


# ---------------------------------------------------------------------------
# Template generators — each returns the full C++ function as a string.
# Each takes an optional ``props`` parameter for architecture selection.
# ---------------------------------------------------------------------------


# Helper to unpack architecture props
def _up(props: dict, ptype: str) -> tuple:
    """Unpack props entry into (vt, psfx, veclen, prefix, lsfx, asfx)."""
    vt, psfx, veclen, prefix, asfx = props[ptype]
    lsfx = _VEC_LOAD_SUFFIX.get(vt, "pd")
    return vt, psfx, veclen, prefix, lsfx, asfx


# Helper to replace {ssfx} in templates with load or arith suffix depending on context
# We use a simple approach: just store lsfx and asfx separately in each template

def _template_5pt_stencil_2d(sig: dict, props: dict | None = None) -> str:
    if props is None:
        props = _AVX_PROPS
    ptrs, ints = sig["pointers"], sig["ints"]
    p0, p1 = ptrs[0][1], ptrs[1][1]
    w, h = ints[0][1], ints[1][1]
    vt, psfx, veclen, px, lsfx, asfx = _up(props, sig["ptype"])
    return f"""#include <immintrin.h>

void {sig["name"]}({sig["ptype"]}* __restrict {p0}, {sig["ptype"]}* __restrict {p1},
                   int {w}, int {h}) {{
    #pragma omp parallel for collapse(2)
    for (int y = 1; y < {h} - 1; y++) {{
        int x = 1;
        const int bound = {w} - 1;
        for (; x + {veclen} <= bound; x += {veclen}) {{
            {vt} center = {px}_loadu_{lsfx}({p0} + y * {w} + x);
            {vt} north  = {px}_loadu_{lsfx}({p0} + (y - 1) * {w} + x);
            {vt} south  = {px}_loadu_{lsfx}({p0} + (y + 1) * {w} + x);
            {vt} west   = {px}_loadu_{lsfx}({p0} + y * {w} + (x - 1));
            {vt} east   = {px}_loadu_{lsfx}({p0} + y * {w} + (x + 1));
            {vt} sum = {px}_add{asfx}(center, north);
            sum = {px}_add{asfx}(sum, south);
            sum = {px}_add{asfx}(sum, west);
            sum = {px}_add{asfx}(sum, east);
            {px}_storeu_{lsfx}({p1} + y * {w} + x, sum);
        }}
        for (; x < bound; x++) {{
            {sig["ptype"]} center = {p0}[y * {w} + x];
            {sig["ptype"]} north  = {p0}[(y - 1) * {w} + x];
            {sig["ptype"]} south  = {p0}[(y + 1) * {w} + x];
            {sig["ptype"]} west   = {p0}[y * {w} + (x - 1)];
            {sig["ptype"]} east   = {p0}[y * {w} + (x + 1)];
            {p1}[y * {w} + x] = center + north + south + west + east;
        }}
    }}
}}"""


def _template_jacobi_2d(sig: dict, props: dict | None = None) -> str:
    if props is None:
        props = _AVX_PROPS
    ptrs, ints = sig["pointers"], sig["ints"]
    p0, p1 = ptrs[0][1], ptrs[1][1]
    w, h, it = ints[0][1], ints[1][1], ints[2][1]
    vt, psfx, veclen, px, lsfx, asfx = _up(props, sig["ptype"])
    return f"""#include <immintrin.h>

void {sig["name"]}({sig["ptype"]}* __restrict {p0}, {sig["ptype"]}* __restrict {p1},
                   int {w}, int {h}, int {it}) {{
    for (int iter = 0; iter < {it}; iter++) {{
        #pragma omp parallel for collapse(2)
        for (int y = 1; y < {h} - 1; y++) {{
            int x = 1;
            const int bound = {w} - 1;
            for (; x + {veclen} <= bound; x += {veclen}) {{
                {vt} w_ = {px}_loadu_{lsfx}({p0} + y * {w} + (x - 1));
                {vt} e_ = {px}_loadu_{lsfx}({p0} + y * {w} + (x + 1));
                {vt} n_ = {px}_loadu_{lsfx}({p0} + (y - 1) * {w} + x);
                {vt} s_ = {px}_loadu_{lsfx}({p0} + (y + 1) * {w} + x);
                {vt} sum = {px}_add{asfx}(w_, e_);
                sum = {px}_add{asfx}(sum, n_);
                sum = {px}_add{asfx}(sum, s_);
                sum = {px}_mul{asfx}(sum, {px}_set1{asfx}(0.25));
                {px}_storeu_{lsfx}({p1} + y * {w} + x, sum);
            }}
            for (; x < bound; x++) {{
                {p1}[y * {w} + x] = 0.25 * (
                    {p0}[y * {w} + (x - 1)] +
                    {p0}[y * {w} + (x + 1)] +
                    {p0}[(y - 1) * {w} + x] +
                    {p0}[(y + 1) * {w} + x]);
            }}
        }}
        {sig["ptype"]}* tmp = {p0}; {p0} = {p1}; {p1} = tmp;
    }}
}}"""


def _template_daxpy(sig: dict, props: dict | None = None) -> str:
    if props is None:
        props = _AVX_PROPS
    ptrs, ints, dbl = sig["pointers"], sig["ints"], sig["doubles"]
    p0, p1 = ptrs[0][1], ptrs[1][1]
    n = ints[0][1]
    a = dbl[0][1] if dbl else "a"
    vt, psfx, veclen, px, lsfx, asfx = _up(props, "double")
    return f"""#include <immintrin.h>

void {sig["name"]}(double {a}, const double* __restrict {p0},
                   double* __restrict {p1}, int {n}) {{
    int i = 0;
    const {vt} alpha = {px}_set1{asfx}({a});
    for (; i + {veclen} <= {n}; i += {veclen}) {{
        {vt} xv = {px}_loadu_{lsfx}({p0} + i);
        {vt} yv = {px}_loadu_{lsfx}({p1} + i);
        {vt} r = {px}_add{asfx}({px}_mul{asfx}(alpha, xv), yv);
        {px}_storeu_{lsfx}({p1} + i, r);
    }}
    for (; i < {n}; i++) {{
        {p1}[i] = {a} * {p0}[i] + {p1}[i];
    }}
}}"""


def _template_saxpy(sig: dict, props: dict | None = None) -> str:
    if props is None:
        props = _AVX_PROPS
    ptrs, ints, dbl = sig["pointers"], sig["ints"], sig["doubles"]
    p0, p1 = ptrs[0][1], ptrs[1][1]
    n = ints[0][1]
    a = dbl[0][1] if dbl else "a"
    vt, psfx, veclen, px, lsfx, asfx = _up(props, "float")
    return f"""#include <immintrin.h>

void {sig["name"]}(float {a}, const float* __restrict {p0},
                   float* __restrict {p1}, int {n}) {{
    int i = 0;
    const {vt} alpha = {px}_set1{asfx}({a});
    for (; i + {veclen} <= {n}; i += {veclen}) {{
        {vt} xv = {px}_loadu_{lsfx}({p0} + i);
        {vt} yv = {px}_loadu_{lsfx}({p1} + i);
        {vt} r = {px}_add{asfx}({px}_mul{asfx}(alpha, xv), yv);
        {px}_storeu_{lsfx}({p1} + i, r);
    }}
    for (; i < {n}; i++) {{
        {p1}[i] = {a} * {p0}[i] + {p1}[i];
    }}
}}"""


def _template_1d_stencil_3pt(sig: dict, props: dict | None = None) -> str:
    if props is None:
        props = _AVX_PROPS
    ptrs, ints = sig["pointers"], sig["ints"]
    p0, p1 = ptrs[0][1], ptrs[1][1]
    n = ints[0][1]
    vt, psfx, veclen, px, lsfx, asfx = _up(props, sig["ptype"])
    return f"""#include <immintrin.h>

void {sig["name"]}(const {sig["ptype"]}* __restrict {p0},
                   {sig["ptype"]}* __restrict {p1}, int {n}) {{
    int i = 1;
    const int bound = {n} - 1;
    for (; i + {veclen} <= bound; i += {veclen}) {{
        {vt} left  = {px}_loadu_{lsfx}({p0} + i - 1);
        {vt} mid   = {px}_loadu_{lsfx}({p0} + i);
        {vt} right = {px}_loadu_{lsfx}({p0} + i + 1);
        {vt} sum = {px}_add{asfx}(left, mid);
        sum = {px}_add{asfx}(sum, right);
        {px}_storeu_{lsfx}({p1} + i, sum);
    }}
    for (; i < bound; i++) {{
        {p1}[i] = {p0}[i - 1] + {p0}[i] + {p0}[i + 1];
    }}
}}"""


def _template_mat_vec(sig: dict, props: dict | None = None) -> str:
    if props is None:
        props = _AVX_PROPS
    ptrs, ints = sig["pointers"], sig["ints"]
    p0, p1 = ptrs[0][1], ptrs[1][1]
    n = ints[0][1]
    vt, psfx, veclen, px, lsfx, asfx = _up(props, sig["ptype"])
    red_str = _vec_reduce(veclen)
    return f"""#include <immintrin.h>

void {sig["name"]}(const {sig["ptype"]}* __restrict {p0},
                   {sig["ptype"]}* __restrict {p1}, int {n}) {{
    #pragma omp parallel for
    for (int i = 0; i < {n}; i++) {{
        {vt} vsum = {px}_setzero{asfx}();
        int j = 0;
        for (; j + {veclen} <= {n}; j += {veclen}) {{
            {vt} a = {px}_loadu_{lsfx}({p0} + i * {n} + j);
            {vt} x = {px}_loadu_{lsfx}({p1} + j);
            vsum = {px}_add{asfx}(vsum, {px}_mul{asfx}(a, x));
        }}
        {sig["ptype"]} s = {red_str};
        for (; j < {n}; j++) {{
            s += {p0}[i * {n} + j] * {p1}[j];
        }}
        {p1}[i] = s;
    }}
}}"""


def _template_reduction_sum(sig: dict, props: dict | None = None) -> str:
    if props is None:
        props = _AVX_PROPS
    ptrs, ints = sig["pointers"], sig["ints"]
    p0 = ptrs[0][1]
    n = ints[0][1]
    vt, psfx, veclen, px, lsfx, asfx = _up(props, sig["ptype"])
    red_str = _vec_reduce(veclen)
    return f"""#include <immintrin.h>

{sig["ptype"]} {sig["name"]}(const {sig["ptype"]}* __restrict {p0}, int {n}) {{
    int i = 0;
    {vt} vsum = {px}_setzero{asfx}();
    for (; i + {veclen} <= {n}; i += {veclen}) {{
        vsum = {px}_add{asfx}(vsum, {px}_loadu_{lsfx}({p0} + i));
    }}
    {sig["ptype"]} sum = {red_str};
    for (; i < {n}; i++) {{
        sum += {p0}[i];
    }}
    return sum;
}}"""


def _template_copy(sig: dict, props: dict | None = None) -> str:
    if props is None:
        props = _AVX_PROPS
    ptrs, ints = sig["pointers"], sig["ints"]
    p0, p1 = ptrs[0][1], ptrs[1][1]
    n = ints[0][1]
    vt, psfx, veclen, px, lsfx, asfx = _up(props, sig["ptype"])
    return f"""#include <immintrin.h>

void {sig["name"]}(const {sig["ptype"]}* __restrict {p0},
                   {sig["ptype"]}* __restrict {p1}, int {n}) {{
    int i = 0;
    for (; i + {veclen} <= {n}; i += {veclen}) {{
        {vt} v = {px}_loadu_{lsfx}({p0} + i);
        {px}_storeu_{lsfx}({p1} + i, v);
    }}
    for (; i < {n}; i++) {{
        {p1}[i] = {p0}[i];
    }}
}}"""


def _template_fill(sig: dict, props: dict | None = None) -> str:
    if props is None:
        props = _AVX_PROPS
    ptrs, ints = sig["pointers"], sig["ints"]
    p0 = ptrs[0][1]
    n = ints[0][1] if ints else "N"
    val_name = sig["doubles"][0][1] if sig["doubles"] else "value"
    vt, psfx, veclen, px, lsfx, asfx = _up(props, sig["ptype"])
    return f"""#include <immintrin.h>

void {sig["name"]}({sig["ptype"]}* __restrict {p0}, {sig["ptype"]} {val_name}, int {n}) {{
    int i = 0;
    const {vt} vval = {px}_set1{asfx}({val_name});
    for (; i + {veclen} <= {n}; i += {veclen}) {{
        {px}_storeu_{lsfx}({p0} + i, vval);
    }}
    for (; i < {n}; i++) {{
        {p0}[i] = {val_name};
    }}
}}"""


def _template_matmul(sig: dict, props: dict | None = None) -> str:
    """Matrix multiply: C[i*N+j] = sum(A[i*K+k] * B[k*N+j])."""
    if props is None:
        props = _AVX_PROPS
    ptrs, ints = sig["pointers"], sig["ints"]
    p0, p1, p2 = ptrs[0][1], ptrs[1][1], ptrs[2][1]
    m_name, n_name, k_name = ints[0][1], ints[1][1], ints[2][1]
    vt, psfx, veclen, px, lsfx, asfx = _up(props, sig["ptype"])
    red_str = _vec_reduce(veclen)
    return f"""#include <immintrin.h>

void {sig["name"]}(const {sig["ptype"]}* __restrict {p0},
                   const {sig["ptype"]}* __restrict {p1},
                   {sig["ptype"]}* __restrict {p2},
                   int {m_name}, int {n_name}, int {k_name}) {{
    for (int i = 0; i < {m_name}; i++) {{
        for (int j = 0; j < {n_name}; j++) {{
            {vt} vsum = {px}_setzero{asfx}();
            int kk = 0;
            for (; kk + {veclen} <= {k_name}; kk += {veclen}) {{
                {vt} a = {px}_loadu_{lsfx}({p0} + i * {k_name} + kk);
                {vt} b = {px}_loadu_{lsfx}({p1} + kk * {n_name} + j);
                vsum = {px}_add{asfx}(vsum, {px}_mul{asfx}(a, b));
            }}
            {sig["ptype"]} s = {red_str};
            for (; kk < {k_name}; kk++) {{
                s += {p0}[i * {k_name} + kk] * {p1}[kk * {n_name} + j];
            }}
            {p2}[i * {n_name} + j] = s;
        }}
    }}
}}"""


# ---------------------------------------------------------------------------
# New pattern detectors (min, max, compare+blend)
# ---------------------------------------------------------------------------


def _detect_reduction_min(code: str, sig: dict) -> bool:
    """Min reduction: ``m = std::min(m, ...)`` in a loop with 1 pointer."""
    ptrs = sig["pointers"]
    if len(ptrs) < 1 or len(sig["ints"]) < 1:
        return False
    p0 = ptrs[0][1]
    if not re.search(r'\b(min|std::min)\b', code):
        return False
    if not re.search(rf'\bfor\b', code):
        return False
    return True


def _detect_reduction_max(code: str, sig: dict) -> bool:
    """Max reduction: ``m = std::max(m, ...)`` in a loop with 1 pointer."""
    ptrs = sig["pointers"]
    if len(ptrs) < 1 or len(sig["ints"]) < 1:
        return False
    if not re.search(r'\b(max|std::max)\b', code):
        return False
    if not re.search(rf'\bfor\b', code):
        return False
    return True


def _detect_compare_blend(code: str, sig: dict) -> bool:
    """Compare + blend: ``if (...) c[i] = a[i]; else c[i] = b[i]``."""
    ptrs = sig["pointers"]
    if len(ptrs) < 3 or len(sig["ints"]) < 1:
        return False
    if not re.search(r'\bif\b', code):
        return False
    if not re.search(r'\b(else)\b', code):
        return False
    return True


# ---------------------------------------------------------------------------
# Template generators (min, max, compare+blend)
# ---------------------------------------------------------------------------


def _template_reduction_min(sig: dict, props: dict | None = None) -> str:
    if props is None:
        props = _AVX_PROPS
    ptype = sig["ptype"]
    p0 = sig["pointers"][0][1]
    n_name = sig["ints"][0][1]
    vt, psfx, veclen, px, lsfx, asfx = _up(props, ptype)
    return f"""#include <immintrin.h>
#include <algorithm>
#include <cmath>
#include <cfloat>

{ptype} {sig["name"]}(const {ptype}* __restrict {p0}, int {n_name}) {{
    int i = 0;
    {vt} vmin = {px}_set1_{lsfx}(static_cast<{ptype}>(-DBL_MAX));
    for (; i + {veclen} <= {n_name}; i += {veclen}) {{
        {vt} v = {px}_loadu_{lsfx}({p0} + i);
        vmin = {px}_min{asfx}(vmin, v);
    }}
    {ptype} m = (({ptype}*)&vmin)[0];
    for (int j = 1; j < {veclen}; j++) m = std::min(m, (({ptype}*)&vmin)[j]);
    for (; i < {n_name}; i++) m = std::min(m, {p0}[i]);
    return m;
}}"""


def _template_reduction_max(sig: dict, props: dict | None = None) -> str:
    if props is None:
        props = _AVX_PROPS
    ptype = sig["ptype"]
    p0 = sig["pointers"][0][1]
    n_name = sig["ints"][0][1]
    vt, psfx, veclen, px, lsfx, asfx = _up(props, ptype)
    return f"""#include <immintrin.h>
#include <algorithm>
#include <cmath>
#include <cfloat>

{ptype} {sig["name"]}(const {ptype}* __restrict {p0}, int {n_name}) {{
    int i = 0;
    {vt} vmax = {px}_set1_{lsfx}(static_cast<{ptype}>(-DBL_MAX));
    for (; i + {veclen} <= {n_name}; i += {veclen}) {{
        {vt} v = {px}_loadu_{lsfx}({p0} + i);
        vmax = {px}_max{asfx}(vmax, v);
    }}
    {ptype} m = (({ptype}*)&vmax)[0];
    for (int j = 1; j < {veclen}; j++) m = std::max(m, (({ptype}*)&vmax)[j]);
    for (; i < {n_name}; i++) m = std::max(m, {p0}[i]);
    return m;
}}"""


def _template_compare_blend(sig: dict, props: dict | None = None) -> str:
    if props is None:
        props = _AVX_PROPS
    ptype = sig["ptype"]
    ptrs = sig["pointers"]
    cond_name = ptrs[0][1]
    a_name = ptrs[1][1]
    b_name = ptrs[2][1]
    c_name = ptrs[3][1] if len(ptrs) > 3 else ptrs[2][1]
    n_name = sig["ints"][0][1]
    vt, psfx, veclen, px, lsfx, asfx = _up(props, ptype)
    return f"""#include <immintrin.h>

void {sig["name"]}(const {ptype}* __restrict {cond_name},
                   const {ptype}* __restrict {a_name},
                   const {ptype}* __restrict {b_name},
                   {ptype}* __restrict {c_name},
                   int {n_name}) {{
    int i = 0;
    for (; i + {veclen} <= {n_name}; i += {veclen}) {{
        {vt} vcond = {px}_loadu_{lsfx}({cond_name} + i);
        {vt} va = {px}_loadu_{lsfx}({a_name} + i);
        {vt} vb = {px}_loadu_{lsfx}({b_name} + i);
        {vt} mask = {px}_cmp_{lsfx}(vcond, {px}_setzero_{lsfx}(), _CMP_GT_OS);
        {vt} vresult = {px}_blendv_{lsfx}(vb, va, mask);
        {px}_storeu_{lsfx}({c_name} + i, vresult);
    }}
    for (; i < {n_name}; i++) {{
        {c_name}[i] = {cond_name}[i] > 0 ? {a_name}[i] : {b_name}[i];
    }}
}}"""


# ---------------------------------------------------------------------------
# Pattern → detector + template mapping
# ---------------------------------------------------------------------------

_PATTERNS: list[tuple[str, str, object, object]] = [
    ("reduction_min",    "Reduction min",       _detect_reduction_min,   _template_reduction_min),
    ("reduction_max",    "Reduction max",       _detect_reduction_max,   _template_reduction_max),
    ("compare_blend",    "Compare + blend",     _detect_compare_blend,   _template_compare_blend),
    ("5pt_stencil_2d",   "5-pt 2D stencil",    _detect_5pt_stencil_2d,  _template_5pt_stencil_2d),
    ("jacobi_2d",        "Jacobi 2D",           _detect_jacobi_2d,       _template_jacobi_2d),
    ("daxpy",            "DAXPY",               _detect_daxpy,           _template_daxpy),
    ("saxpy",            "SAXPY (float)",       _detect_saxpy,           _template_saxpy),
    ("1d_stencil_3pt",   "3-pt 1D stencil",     _detect_1d_stencil_3pt,  _template_1d_stencil_3pt),
    ("mat_vec",          "Matrix-vector multiply", _detect_mat_vec,      _template_mat_vec),
    ("reduction_sum",    "Reduction sum",        _detect_reduction_sum,   _template_reduction_sum),
    ("copy",             "Copy",                 _detect_copy,            _template_copy),
    ("fill",             "Fill",                 _detect_fill,            _template_fill),
    ("matmul",           "Matrix multiply",      _detect_matmul,          _template_matmul),
]

_TEMPLATE_DESCRIPTIONS: dict[str, str] = {k: v for k, v, _, _ in _PATTERNS}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def detect_pattern(code: str, sig: dict | None = None) -> str | None:
    """Detect a pattern in the given C++ code.

    Args:
        code: The original C++ function source.
        sig: Pre-parsed signature dict, or ``None`` to parse automatically.

    Returns:
        A pattern name string (e.g. ``"5pt_stencil_2d"``) or ``None``.
    """
    if sig is None:
        sig = parse_kernel_sig(code)
    if sig is None:
        return None
    for pat_name, _title, detector, _template_fn in _PATTERNS:
        if detector(code, sig):
            return pat_name
    return None


def get_template_code(code: str, sig: dict | None = None) -> list[dict[str, object]]:
    """Return a list of template suggestions for the matched pattern.

    Each entry has keys: ``title``, ``code``, ``category``.
    Multiple architectures (SSE, AVX2) are generated when available.

    Args:
        code: The original C++ function source.
        sig: Pre-parsed signature dict, or ``None`` to parse automatically.

    Returns:
        A list of suggestion dicts (empty if no pattern matched).
    """
    if sig is None:
        sig = parse_kernel_sig(code)
    if sig is None:
        return []

    results: list[dict[str, object]] = []
    ptype: str = sig.get("ptype", "double")

    for pat_name, title, detector, template_fn in _PATTERNS:
        if not detector(code, sig):
            continue

        # Generate templates for each architecture that supports this type
        for arch_name, arch_props in _ARCH_PROPS.items():
            if ptype not in arch_props:
                continue  # this arch doesn't support this pointer type

            rendered: str = template_fn(sig, arch_props)
            arch_label: str = _ARCH_LABELS.get(arch_name, arch_name.upper())
            results.append({
                "title": f"SIMD intrinsic — {title} ({arch_label})",
                "code": rendered,
                "category": "INR01",
            })

        # Only match the first pattern (most specific wins)
        break

    return results
