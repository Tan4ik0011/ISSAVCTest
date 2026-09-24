"""VL Strip-Mining — vector-length-aware разбивка циклов.

Автоматически определяет оптимальный размер блока (VL = vector length)
на основе типа данных и целевой SIMD-ширины:

  Тип    | AVX2 (256-bit) | AVX-512 (512-bit) | SSE (128-bit)
  double |  4             |  8                |  2
  float  |  8             | 16                |  4
  int    |  8             | 16                |  4
  short  | 16             | 32                |  8
  char   | 32             | 64                | 16

Использует apply_strip_mine из strip_mine.py с автоматическим factor.
"""

from __future__ import annotations

from .strip_mine import apply_strip_mine


# SIMD-ширина по умолчанию (256-bit AVX2)
_DEFAULT_SIMD_BITS = 256

# Тип → размер элемента в байтах
_DTYPE_ELEMENT_SIZE = {
    "double": 8,
    "float": 4,
    "int": 4,
    "int32_t": 4,
    "long": 8,
    "int64_t": 8,
    "short": 2,
    "int16_t": 2,
    "char": 1,
    "int8_t": 1,
    "uint8_t": 1,
}

# Архитектура → SIMD-ширина
_ARCH_SIMD_BITS = {
    "sse": 128,
    "avx2": 256,
    "avx2": 256,
    "avx512": 512,
    "avx-512": 512,
    "neon128": 128,
    "neon": 128,
    "sve": 256,  # минимальная SVE
    "default": 256,
}


def detect_vector_length(
    dtypes: list[str],
    simd_bits: int = _DEFAULT_SIMD_BITS,
) -> int:
    """Определить VL для списка типов данных.

    Берём максимальный размер элемента (наиболее консервативный VL).
    """
    max_size = 0
    for dt in dtypes:
        sz = _DTYPE_ELEMENT_SIZE.get(dt, 8)
        if sz > max_size:
            max_size = sz
    if max_size == 0:
        max_size = 8

    return simd_bits // (max_size * 8) if max_size > 0 else simd_bits // 64


def apply_vl_strip_mine(
    source_text: str,
    induction_var: str,
    lower: str,
    upper: str,
    step: int,
    body: str,
    dtypes: list[str],
    *,
    simd_bits: int = _DEFAULT_SIMD_BITS,
    has_braces: bool = True,
    outer_var: str | None = None,
) -> str:
    """Применить VL strip-mining с автоопределением размера блока.

    Args:
        source_text: полный текст цикла
        induction_var: имя индуктора
        lower: нижняя граница
        upper: верхняя граница
        step: шаг
        body: тело цикла
        dtypes: типы данных в цикле (например ["double", "double"])
        simd_bits: SIMD-ширина в битах (128/256/512)
        has_braces: тело в скобках
        outer_var: имя внешнего индуктора

    Returns:
        Текст с VL strip-mined циклом
    """
    vl = detect_vector_length(dtypes, simd_bits)
    return apply_strip_mine(
        source_text, induction_var, lower, upper, step, body,
        factor=vl,
        outer_var=outer_var or induction_var * 2,
        has_braces=has_braces,
    )


def simd_bits_from_arch(arch: str) -> int:
    """Получить SIMD-ширину из имени архитектуры."""
    return _ARCH_SIMD_BITS.get(arch.lower(), _DEFAULT_SIMD_BITS)
