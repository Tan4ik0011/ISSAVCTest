"""Hoisting инвариантных вычислений — вынос y*width и аналогичных выражений.

Преобразует:
  for (int j = 0; j < M; j++)
    b[y * width + j] = ...;
В:
  double* row_b = b + y * width;
  for (int j = 0; j < M; j++)
    row_b[j] = ...;
"""

from __future__ import annotations

import re


def apply_hoist_pointer(
    source_text: str,
    induction_var: str,
    array_name: str,
    invariant_expr: str,
    body: str,
    dtype: str = "double",
    *,
    indent: str = "",
) -> str:
    """Вынести инвариантную часть составного индекса в указатель.

    Args:
        source_text: полный текст цикла (for ... body)
        induction_var: индуктор (j)
        array_name: имя массива (b)
        invariant_expr: инвариантная часть (y * width)
        body: тело цикла (с обращением к array[invariant + induction_var])
        dtype: тип элементов (double)
        indent: отступ

    Returns:
        Текст с вынесенным указателем
    """
    ptr_name = f"row_{array_name}"
    # Генерируем: double* row_b = b + y * width;
    ptr_decl = f"{indent}{dtype}* {ptr_name} = {array_name} + ({invariant_expr});"

    # Заменяем array_name[invariant_expr + iv] или array_name[iv + invariant_expr]
    # на ptr_name[iv]
    expr_a = re.escape(f"{invariant_expr} + {induction_var}")
    expr_b = re.escape(f"{induction_var} + {invariant_expr}")
    expr_c = re.escape(f"{invariant_expr}+{induction_var}")
    expr_d = re.escape(f"{induction_var}+{invariant_expr}")

    # Шаблон для array[invariant + iv]
    pattern = rf'\b{re.escape(array_name)}\s*\[\s*(?:{expr_a}|{expr_b}|{expr_c}|{expr_d})\s*\]'
    replacement = f'{ptr_name}[{induction_var}]'

    new_body = re.sub(pattern, replacement, body)
    # Также заменяем array_name[iv + invariant] если там пробелы по-другому
    pattern2 = rf'\b{re.escape(array_name)}\s*\[\s*{re.escape(induction_var)}\s*\+\s*{re.escape(invariant_expr)}\s*\]'
    new_body = re.sub(pattern2, replacement, new_body)

    # Извлекаем заголовок цикла
    header = _extract_loop_header(source_text)

    result = f"{ptr_decl}\n{indent}{header}\n{new_body}"
    return result


def _extract_loop_header(loop_text: str) -> str:
    """Извлечь for(...) заголовок."""
    m = re.search(r'for\s*\([^)]*\)', loop_text)
    return m.group(0) if m else loop_text.strip()
