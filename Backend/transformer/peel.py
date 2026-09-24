"""Peeling — отщипнуть первые N итераций цикла.

Преобразует:
  for (int i = 0; i < N; i++) body;
В:
  for (int i = 0; i < P; i++) body;
  for (int i = P; i < N; i++) body;
"""

from __future__ import annotations

import re


def apply_peel(
    source_text: str,
    induction_var: str,
    lower: str,
    upper: str,
    step: int,
    body: str,
    *,
    peel_count: int = 4,
    has_braces: bool = True,
) -> str:
    """Применить peeling к циклу.

    Args:
        source_text: полный текст исходного цикла
        induction_var: имя индуктора
        lower: нижняя граница
        upper: верхняя граница
        step: шаг цикла
        body: тело цикла
        peel_count: сколько итераций отщипнуть
        has_braces: тело в скобках

    Returns:
        Текст с peeled циклом
    """
    if not peel_count or peel_count < 1:
        return source_text

    # Парсим исходный заголовок
    header = _extract_header(source_text)
    indent = _extract_indent(source_text)

    # Проверяем: может peel_count ≥ общее число итераций
    try:
        upper_int = int(upper)
        if step > 0 and peel_count >= (upper_int // step):
            return source_text  # peel бессмысленнен
    except (ValueError, TypeError):
        pass

    # Peel-цикл: нижняя граница = lower, верхняя = lower + peel_count*step
    if not lower or lower == "0":
        peel_lower = "0"
        main_lower = str(peel_count)
    else:
        # Для нестандартных нижних границ
        peel_lower = lower
        main_lower = f"{lower} + {peel_count}"

    # Определяем новый верхний предел
    new_upper = f"{peel_lower} + {peel_count}"

    peel_header = f"for (int {induction_var} = {peel_lower}; {induction_var} < {new_upper}; {induction_var}++)"
    main_header = f"for (int {induction_var} = {main_lower}; {induction_var} < {upper}; {induction_var}++)"

    if has_braces:
        result = f"{peel_header} {{\n{body}\n}}\n{indent}{main_header} {{\n{body}\n}}"
    else:
        result = f"{peel_header}\n{body}\n{indent}{main_header}\n{body}"

    return result


def _extract_header(loop_text: str) -> str:
    """Извлечь for(...) заголовок."""
    for_end = _find_for_end(loop_text)
    if for_end >= 0:
        return loop_text[:for_end].strip()
    return loop_text.split("{")[0].strip() if "{" in loop_text else loop_text.strip()


def _extract_indent(loop_text: str) -> str:
    """Извлечь отступ цикла."""
    m = re.match(r'^(\s*)', loop_text)
    return m.group(1) if m else ""


def _find_for_end(text: str) -> int:
    """Найти позицию после ')' закрывающего for(...)."""
    m = re.search(r'for\s*\(', text)
    if not m:
        return -1
    depth = 0
    for i in range(m.start(), len(text)):
        if text[i] == '(':
            depth += 1
        elif text[i] == ')':
            depth -= 1
            if depth == 0:
                return i + 1
    return -1
