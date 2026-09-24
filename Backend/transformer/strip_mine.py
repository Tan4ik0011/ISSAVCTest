"""Strip-mining — разбиение цикла на блоки (outer + inner).

Преобразует:
  for (int i = 0; i < N; i++) body;
В:
  for (int ii = 0; ii < N; ii += S)
    for (int i = ii; i < min(N, ii+S); i++) body;
"""

from __future__ import annotations

import re


def apply_strip_mine(
    source_text: str,
    induction_var: str,
    lower: str,
    upper: str,
    step: int,
    body: str,
    *,
    factor: int = 64,
    outer_var: str | None = None,
    has_braces: bool = True,
) -> str:
    """Применить strip-mining к циклу.

    Args:
        source_text: полный текст исходного цикла
        induction_var: имя индуктора (i)
        lower: нижняя граница (0)
        upper: верхняя граница (N)
        step: шаг цикла (1)
        body: тело цикла
        factor: размер блока
        outer_var: имя внешнего индуктора (auto: ii)
        has_braces: тело в скобках

    Returns:
        Текст с strip-mined циклом
    """
    outer = outer_var or induction_var * 2  # i → ii

    if step == 1:
        inner_init = f"{outer} = 0; {outer} < {upper}; {outer} += {factor}"
        outer_init = f"int {outer} = 0; {outer} < {upper}; {outer} += {factor}"
        inner_upper = f"({outer} + {factor} < {upper} ? {outer} + {factor} : {upper})"
        inner_header = f"for (int {induction_var} = {outer}; {induction_var} < {inner_upper}; {induction_var}++)"
    else:
        # Составной шаг — сохраняем исходный step, блоки по factor*step
        actual_step = step if step > 0 else 1
        block_size = factor * actual_step
        inner_init = f"{outer} = {lower}; {outer} < {upper}; {outer} += {block_size}"
        outer_init = f"int {outer} = {lower}; {outer} < {upper}; {outer} += {block_size}"
        inner_upper = f"({outer} + {block_size} < {upper} ? {outer} + {block_size} : {upper})"
        inner_header = f"for (int {induction_var} = {outer}; {induction_var} < {inner_upper}; {induction_var} += {actual_step})"

    if has_braces:
        result = f"{outer_init} {{\n{inner_header} {{\n{body}\n}}\n}}"
    else:
        result = f"{outer_init}\n{inner_header}\n{body}"

    return result
