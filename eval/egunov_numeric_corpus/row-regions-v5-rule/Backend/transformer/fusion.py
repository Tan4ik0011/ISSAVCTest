"""Loop Fusion — слияние двух соседних циклов с одинаковыми границами.

Преобразует:
  for (int i = 0; i < N; i++) a[i] = b[i] * 2;
  for (int i = 0; i < N; i++) c[i] = a[i] + d[i];

В:
  for (int i = 0; i < N; i++) {
    a[i] = b[i] * 2;
    c[i] = a[i] + d[i];
  }
"""

from __future__ import annotations

import re
from ..ast.ir import LoopInfo, LoopShape


def find_fusion_candidates(
    loops: list[LoopInfo],
    source_text: str,
) -> list[tuple[LoopInfo, LoopInfo, str, str]]:
    """Найти пары циклов, подходящие для fusion.

    Критерии:
    1. Одинаковый индуктор (i)
    2. Одинаковые нижняя/верхняя границы
    3. Одинаковый шаг
    4. Циклы расположены последовательно (нет кода между ними)
    5. Циклы в одной функции/блоке

    Returns:
        Список (loop1, loop2, body1, body2) — кандидаты на fusion
    """
    # Сортируем циклы по строке
    sorted_loops = sorted(loops, key=lambda l: l.line)
    candidates: list[tuple[LoopInfo, LoopInfo, str, str]] = []

    for i in range(len(sorted_loops) - 1):
        a = sorted_loops[i]
        b = sorted_loops[i + 1]

        # Только 1D циклы без вложенности
        if a.nested or b.nested:
            continue

        # Одинаковый индуктор
        if a.induction_var != b.induction_var:
            continue

        # Одинаковые границы (упрощённо — строковое сравнение)
        a_lower = a.lower.expr if a.lower else "0"
        b_lower = b.lower.expr if b.lower else "0"
        a_upper = a.upper.expr if a.upper else ""
        b_upper = b.upper.expr if b.upper else ""

        if a_lower != b_lower or a_upper != b_upper:
            continue
        if a.step != b.step:
            continue

        # Нет кода между циклами
        a_body_end = _find_loop_end_in_source(a.source_text or "")
        b_start_line = b.line
        # Вычисляем строку, где заканчивается первый цикл
        a_lines = (a.source_text or "").split("\n")
        a_end_line = a.line + len(a_lines) - 1 if a_lines else a.line
        # Между a_end_line и b.line не должно быть кода
        src_lines = source_text.split("\n")
        if 0 <= a_end_line < b_start_line <= len(src_lines):
            between = src_lines[a_end_line:b_start_line - 1]
            between_stripped = [ln.strip() for ln in between]
            if any(ln and not ln.startswith("//") and not ln.startswith("/*")
                   for ln in between_stripped):
                continue

        # Извлекаем тела
        body_a = _extract_body_text(a.source_text or "")
        body_b = _extract_body_text(b.source_text or "")

        if body_a and body_b:
            candidates.append((a, b, body_a, body_b))

    return candidates


def apply_fusion(
    loop1_text: str,
    loop2_text: str,
    body1: str,
    body2: str,
    *,
    induction_var: str = "",
    has_braces: bool = True,
    indent: str = "",
) -> str:
    """Слить два цикла в один с объединённым телом.

    Args:
        loop1_text: полный текст первого цикла
        loop2_text: полный текст второго цикла
        body1: тело первого цикла
        body2: тело второго цикла
        induction_var: имя индуктора
        has_braces: тело в скобках
        indent: отступ

    Returns:
        Текст с fused циклом
    """
    header = _extract_header(loop1_text)
    # Объединяем тела
    if has_braces:
        fused_body = f"{body1}\n{body2}"
        result = f"{indent}{header} {{\n{fused_body}\n{indent}}}"
    else:
        result = f"{indent}{header}\n{body1}\n{body2}"

    return result


def _extract_header(loop_text: str) -> str:
    """Извлечь for(...) заголовок."""
    end = _find_for_end(loop_text)
    if end >= 0:
        return loop_text[:end].strip()
    return loop_text.split("{")[0].strip() if "{" in loop_text else loop_text.strip()


def _extract_body_text(loop_text: str) -> str:
    """Извлечь тело цикла."""
    brace_start = loop_text.find("{")
    if brace_start < 0:
        hdr_end = _find_for_end(loop_text)
        if hdr_end >= 0:
            return loop_text[hdr_end:].strip().rstrip(";").strip()
        return ""
    depth = 0
    for i in range(brace_start, len(loop_text)):
        if loop_text[i] == "{":
            depth += 1
        elif loop_text[i] == "}":
            depth -= 1
            if depth == 0:
                return loop_text[brace_start + 1:i].strip()
    return loop_text[brace_start + 1:].strip()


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


def _find_loop_end_in_source(loop_text: str) -> int:
    """Найти номер последней строки в тексте цикла."""
    return loop_text.count("\n")
