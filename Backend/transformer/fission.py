"""Loop Fission — разделение тела цикла на два цикла.

Преобразует:
  for (int i = 0; i < N; i++) {
    a[i] = b[i] * 2;
    c[i] = a[i] + d[i];
  }

В:
  for (int i = 0; i < N; i++) a[i] = b[i] * 2;
  for (int i = 0; i < N; i++) c[i] = a[i] + d[i];
"""

from __future__ import annotations

import re


def apply_fission(
    source_text: str,
    induction_var: str,
    lower: str,
    upper: str,
    step: int,
    body: str,
    *,
    split_at_line: int = 0,
    has_braces: bool = True,
    indent: str = "",
) -> str:
    """Разделить цикл на два по номеру строки в теле.

    Args:
        source_text: полный текст исходного цикла
        induction_var: имя индуктора
        lower: нижняя граница
        upper: верхняя граница
        step: шаг цикла
        body: тело цикла (многострочное)
        split_at_line: номер строки (0-based) в body, после которой разделить
        has_braces: тело в скобках
        indent: отступ

    Returns:
        Текст с двумя циклами
    """
    body_lines = body.split("\n")
    if split_at_line <= 0:
        # По умолчанию: делим посередине
        split_at_line = len(body_lines) // 2
    elif split_at_line >= len(body_lines):
        split_at_line = len(body_lines) - 1

    part1 = "\n".join(body_lines[:split_at_line])
    part2 = "\n".join(body_lines[split_at_line:])

    header_text = _extract_header_text(source_text)
    if not header_text:
        return source_text

    indent = _extract_indent(source_text)

    if has_braces:
        result = (
            f"{indent}{header_text} {{\n{part1}\n{indent}}}\n"
            f"{indent}{header_text} {{\n{part2}\n{indent}}}"
        )
    else:
        result = (
            f"{indent}{header_text}\n{part1}\n"
            f"{indent}{header_text}\n{part2}"
        )

    return result


def apply_fission_at_statement(
    source_text: str,
    induction_var: str,
    lower: str,
    upper: str,
    step: int,
    body: str,
    *,
    target_var: str = "",
    has_braces: bool = True,
    indent: str = "",
) -> str:
    """Разделить цикл на два: до обращений к target_var и после.

    Полезно для выделения stencil-ядра из пролога/эпилога.
    """
    body_lines = body.split("\n")
    split_idx = 0

    for idx, line in enumerate(body_lines):
        if target_var and target_var in line:
            split_idx = idx
            break
    else:
        split_idx = len(body_lines) // 2

    if split_idx == 0:
        split_idx = len(body_lines) // 2

    return apply_fission(
        source_text, induction_var, lower, upper, step, body,
        split_at_line=split_idx, has_braces=has_braces, indent=indent,
    )


def _extract_header_text(loop_text: str) -> str:
    """Извлечь for(...) заголовок."""
    m = re.search(r'for\s*\([^)]*\)', loop_text)
    if m:
        return m.group(0)
    return loop_text.split("{")[0].strip() if "{" in loop_text else loop_text.strip()


def _extract_indent(loop_text: str) -> str:
    """Извлечь отступ."""
    m = re.match(r'^(\s*)', loop_text)
    return m.group(1) if m else ""
