"""Loop Interchange — перестановка внешнего и внутреннего циклов.

Для 2D perfect nest: внешний и внутренний циклы меняются местами,
что улучшает локальность, если внутренний индуктор даёт stride>1.
"""

from __future__ import annotations

import re


def apply_interchange(outer_source: str, inner_source: str, body: str) -> str:
    """Применить loop interchange: поменять местами outer и inner циклы.

    Args:
        outer_source: полный текст внешнего цикла (for (...) ...)
        inner_source: полный текст внутреннего цикла (for (...) ...)
        body: тело внутреннего цикла (без охватывающих скобок)

    Returns:
        Текст с переставленными циклами: inner(outer(body))
    """
    inner_header = _extract_for_header(inner_source)
    outer_header = _extract_for_header(outer_source)
    outer_body = _extract_loop_body(outer_source)

    # Собираем результат: внутренний цикл становится внешним
    # and vice versa
    result = inner_header + " {\n" + outer_header + " {\n" + body + "\n}\n}"
    return result


def _extract_for_header(loop_text: str) -> str:
    """Извлечь заголовок for(...) из текста цикла."""
    # Ищем for (...) — может быть многострочным
    m = re.search(r'^\s*(for\s*\([^)]*\))\s*', loop_text, re.DOTALL)
    if not m:
        m = re.search(r'(for\s*\(.*?\))\s*', loop_text, re.DOTALL)
    if m:
        return m.group(1).strip()
    return loop_text.split("{")[0].strip() if "{" in loop_text else loop_text.strip()


def _extract_loop_body(loop_text: str) -> str:
    """Извлечь тело цикла — всё после заголовка for()."""
    hdr_end = _find_header_end(loop_text)
    if hdr_end < 0:
        return loop_text
    rest = loop_text[hdr_end:].strip()
    if rest.startswith("{"):
        # Ищем соответствующую закрывающую скобку
        depth = 0
        for i, ch in enumerate(rest):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return rest[1:i].strip()
        return rest[1:].strip()
    # Без скобок — до конца строки
    return rest.rstrip(";").strip()


def _find_header_end(text: str) -> int:
    """Найти позицию после '(' закрывающего for(...)."""
    m = re.search(r'for\s*\(', text)
    if not m:
        return -1
    start = m.start()
    depth = 0
    in_paren = False
    for i in range(start, len(text)):
        if text[i] == '(':
            depth += 1
        elif text[i] == ')':
            depth -= 1
            if depth == 0:
                return i + 1
    return -1
