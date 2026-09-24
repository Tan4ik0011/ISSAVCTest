"""Tiling 2D — разбиение итерационного пространства на блоки (tiles).

Преобразует 2D perfect nest:
  for (int i = 0; i < N; i++)
    for (int j = 0; j < M; j++)
      body;
В 4-цикловую структуру:
  for (int ii = 0; ii < N; ii += TS)
    for (int jj = 0; jj < M; jj += TS)
      for (int i = ii; i < min(N, ii+TS); i++)
        for (int j = jj; j < min(M, jj+TS); j++)
          body;
"""

from __future__ import annotations

import re


def apply_tile_2d(
    outer_iv: str,
    outer_lower: str,
    outer_upper: str,
    outer_step: int,
    inner_iv: str,
    inner_lower: str,
    inner_upper: str,
    inner_step: int,
    body: str,
    *,
    tile_size: int = 32,
    indent: str = "",
) -> str:
    """Применить 2D tiling.

    Args:
        outer_iv: внешний индуктор (i)
        outer_lower: нижняя граница внешнего
        outer_upper: верхняя граница внешнего (N)
        outer_step: шаг внешнего
        inner_iv: внутренний индуктор (j)
        inner_lower: нижняя граница внутреннего
        inner_upper: верхняя граница внутреннего (M)
        inner_step: шаг внутреннего
        body: тело самого внутреннего цикла
        tile_size: размер тайла
        indent: отступ

    Returns:
        Текст с 4-цикловой tiled структурой
    """
    ts = tile_size
    outer_tile = outer_iv * 2 or f"{outer_iv}i"  # i → ii
    inner_tile = inner_iv * 2 or f"{inner_iv}j"  # j → jj

    # Внешние тайловые циклы
    t_outer = f"for (int {outer_tile} = {outer_lower}; {outer_tile} < {outer_upper}; {outer_tile} += {ts})"
    t_inner = f"for (int {inner_tile} = {inner_lower}; {inner_tile} < {inner_upper}; {inner_tile} += {ts})"

    # Внутренние циклы (по тайлу)
    # Проверка границ: min(original_upper, tile + ts)
    if outer_upper and outer_upper != "0":
        outer_limit = f"({outer_tile} + {ts} < {outer_upper} ? {outer_tile} + {ts} : {outer_upper})"
    else:
        outer_limit = f"{outer_tile} + {ts}"

    inner_outer_header = f"for (int {outer_iv} = {outer_tile}; {outer_iv} < {outer_limit}; {outer_iv}++)"

    if inner_upper and inner_upper != "0":
        inner_limit = f"({inner_tile} + {ts} < {inner_upper} ? {inner_tile} + {ts} : {inner_upper})"
    else:
        inner_limit = f"{inner_tile} + {ts}"

    inner_inner_header = f"for (int {inner_iv} = {inner_tile}; {inner_iv} < {inner_limit}; {inner_iv}++)"

    # Собираем 4-уровневую вложенность
    result = (
        f"{indent}{t_outer} {{\n"
        f"{indent}  {t_inner} {{\n"
        f"{indent}    {inner_outer_header} {{\n"
        f"{indent}      {inner_inner_header} {{\n"
        f"{indent}{body}\n"
        f"{indent}      }}\n"
        f"{indent}    }}\n"
        f"{indent}  }}\n"
        f"{indent}}}"
    )

    return result
