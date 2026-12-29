from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import clang.cindex


_BINARY_OPERATORS = (
    "<<=",
    ">>=",
    "==",
    "!=",
    "<=",
    ">=",
    "+=",
    "-=",
    "*=",
    "/=",
    "%=",
    "&=",
    "|=",
    "^=",
    "&&",
    "||",
    "<<",
    ">>",
    "=",
    "+",
    "-",
    "*",
    "/",
    "%",
    "<",
    ">",
    "&",
    "|",
    "^",
)


def _clean_expression(value: str) -> str:
    return " ".join(value.strip().split())


@dataclass(frozen=True, slots=True)
class AffineExpression:
    coefficient: str
    offset: str
    valid: bool
    raw: str


class SourceContext:
    """Byte-accurate access to the source ranges reported by libclang."""

    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        self.data = self.path.read_bytes()
        # Normalise \r\n → \n so that string matching (e.g. result.replace()
        # in OptimizerEngine) works consistently on Windows, where the file
        # may have CRLF line endings written by Path.write_text().
        self.text = self.data.decode("utf-8").replace("\r\n", "\n")
        self.lines = self.text.splitlines()

    def code(self, node: clang.cindex.Cursor) -> str:
        try:
            return self.data[
                node.extent.start.offset : node.extent.end.offset
            ].decode("utf-8", errors="replace").replace("\r\n", "\n")
        except (AttributeError, TypeError, ValueError):
            return ""

    def between(
        self, left: clang.cindex.Cursor, right: clang.cindex.Cursor
    ) -> str:
        try:
            return self.data[
                left.extent.end.offset : right.extent.start.offset
            ].decode("utf-8", errors="replace").replace("\r\n", "\n")
        except (AttributeError, TypeError, ValueError):
            return ""

    def binary_operator(self, node: clang.cindex.Cursor) -> str | None:
        children = list(node.get_children())
        if len(children) < 2:
            return None
        separator = self.between(children[0], children[1]).strip()
        for operator in _BINARY_OPERATORS:
            if operator in separator:
                return operator
        return None

    def loop_variable(self, node: clang.cindex.Cursor) -> str:
        children = list(node.get_children())
        for child in children[:-1]:
            if child.kind == clang.cindex.CursorKind.VAR_DECL and child.spelling:
                return child.spelling

        header = self.code(node).split(")", 1)[0]
        match = re.search(
            r"for\s*\(\s*(?:[\w:<>]+\s+)?([A-Za-z_]\w*)\s*=", header
        )
        return match.group(1) if match else ""

    def has_vectorization_pragma(self, line_number: int) -> bool:
        index = line_number - 2
        inspected = 0
        while index >= 0 and inspected < 4:
            line = self.lines[index].strip()
            index -= 1
            if not line or line.startswith("//"):
                continue
            inspected += 1
            if re.match(
                r"#\s*pragma\s+(?:"
                r"omp\s+simd"
                r"|omp\s+parallel\s+for"
                r"|clang\s+loop\s+vectorize"
                r"|GCC\s+ivdep"
                r")", line
            ):
                return True
            if not line.startswith("#pragma"):
                break
        return False

    def indentation(self, line_number: int) -> str:
        if 1 <= line_number <= len(self.lines):
            return re.match(r"\s*", self.lines[line_number - 1]).group(0)
        return ""


def _is_zero(value: str) -> bool:
    return value in {"0", "+0", "-0"}


def _is_one(value: str) -> bool:
    return value in {"1", "+1"}


def _integer(value: str) -> int | None:
    try:
        return int(value, 0)
    except ValueError:
        return None


def _is_simple_atom(value: str) -> bool:
    """True for identifiers (width, i, lda) and bare integers — no parens needed."""
    s = value.strip()
    if not s:
        return False
    if re.fullmatch(r'-?[A-Za-z_]\w*', s):
        return True
    if re.fullmatch(r'-?\d+', s):
        return True
    # Already parenthesized as a unit
    if s.startswith('(') and s.endswith(')'):
        return True
    return False


def _is_negative_expr(value: str) -> bool:
    """Check if value looks like -expr."""
    s = value.strip()
    if not s:
        return False
    if s.startswith('-') and s != '-':
        return True
    return False


def _add(left: str, right: str) -> str:
    if _is_zero(left):
        return right
    if _is_zero(right):
        return left
    left_int, right_int = _integer(left), _integer(right)
    if left_int is not None and right_int is not None:
        return str(left_int + right_int)
    l = left.strip()
    r = right.strip()
    # Convert `+ (-X)` → `- X` and `(-X) + ...` → `... - X`
    if _is_negative_expr(r):
        r_body = r[1:].strip()
        if r_body:
            if _is_simple_atom(l):
                return f"{l} - {r_body}"
            return f"({l}) - {r_body}"
    if _is_negative_expr(l):
        l_body = l[1:].strip()
        if l_body:
            if _is_simple_atom(r):
                return f"{r} - {l_body}"
            return f"({r}) - {l_body}"
    # Only add parens when at least one operand needs them
    if _is_simple_atom(l) and _is_simple_atom(r):
        return f"{l} + {r}"
    if _is_simple_atom(l):
        return f"{l} + ({r})"
    if _is_simple_atom(r):
        return f"({l}) + {r}"
    return f"({l}) + ({r})"


def _negate(value: str) -> str:
    if _is_zero(value):
        return "0"
    parsed = _integer(value)
    if parsed is not None:
        return str(-parsed)
    s = value.strip()
    if _is_simple_atom(s):
        return f"-{s}"
    if s.startswith('-'):
        return s[1:].strip()
    # Product expression: wrap in parens
    if ' * ' in s and not (s.startswith('(') and s.endswith(')')):
        return f"-({s})"
    return f"-{s}"  # don't add parens for simple compound like "i + j"


def _multiply(left: str, right: str) -> str:
    if _is_zero(left) or _is_zero(right):
        return "0"
    if _is_one(left):
        return right
    if _is_one(right):
        return left
    left_int, right_int = _integer(left), _integer(right)
    if left_int is not None and right_int is not None:
        return str(left_int * right_int)
    l = left.strip()
    r = right.strip()
    # -1 * X → -X,  X * -1 → -X
    if l == '-1':
        return _negate(r) if r else r
    if r == '-1':
        return _negate(l) if l else l
    # Only add parens when at least one operand needs them
    if _is_simple_atom(l) and _is_simple_atom(r):
        return f"{l} * {r}"
    if _is_simple_atom(l):
        return f"{l} * ({r})"
    if _is_simple_atom(r):
        return f"({l}) * {r}"
    return f"({l}) * ({r})"


def analyze_affine_expression(
    node: clang.cindex.Cursor, loop_variable: str, context: SourceContext
) -> AffineExpression:
    raw = _clean_expression(context.code(node))
    kind = node.kind

    if kind == clang.cindex.CursorKind.INTEGER_LITERAL:
        return AffineExpression("0", raw or "0", True, raw)

    if kind == clang.cindex.CursorKind.DECL_REF_EXPR:
        if node.spelling == loop_variable:
            return AffineExpression("1", "0", True, raw)
        return AffineExpression("0", node.spelling or raw, True, raw)

    children = list(node.get_children())

    if kind in {
        clang.cindex.CursorKind.PAREN_EXPR,
        clang.cindex.CursorKind.UNEXPOSED_EXPR,
        clang.cindex.CursorKind.CSTYLE_CAST_EXPR,
        clang.cindex.CursorKind.CXX_STATIC_CAST_EXPR,
    } and len(children) == 1:
        return analyze_affine_expression(children[0], loop_variable, context)

    if kind == clang.cindex.CursorKind.UNARY_OPERATOR and len(children) == 1:
        child = analyze_affine_expression(children[0], loop_variable, context)
        if not child.valid:
            return AffineExpression("0", "0", False, raw)
        operator_text = context.code(node).lstrip()
        if operator_text.startswith("-"):
            return AffineExpression(
                _negate(child.coefficient), _negate(child.offset), True, raw
            )
        if operator_text.startswith("+"):
            return AffineExpression(child.coefficient, child.offset, True, raw)

    if kind == clang.cindex.CursorKind.BINARY_OPERATOR and len(children) == 2:
        left = analyze_affine_expression(children[0], loop_variable, context)
        right = analyze_affine_expression(children[1], loop_variable, context)
        operator = context.binary_operator(node)
        if not left.valid or not right.valid or operator not in {"+", "-", "*"}:
            return AffineExpression("0", "0", False, raw)

        if operator == "+":
            return AffineExpression(
                _add(left.coefficient, right.coefficient),
                _add(left.offset, right.offset),
                True,
                raw,
            )
        if operator == "-":
            return AffineExpression(
                _add(left.coefficient, _negate(right.coefficient)),
                _add(left.offset, _negate(right.offset)),
                True,
                raw,
            )

        left_depends = not _is_zero(left.coefficient)
        right_depends = not _is_zero(right.coefficient)
        if left_depends and right_depends:
            return AffineExpression("0", "0", False, raw)
        if left_depends:
            return AffineExpression(
                _multiply(left.coefficient, right.offset),
                _multiply(left.offset, right.offset),
                True,
                raw,
            )
        if right_depends:
            return AffineExpression(
                _multiply(right.coefficient, left.offset),
                _multiply(right.offset, left.offset),
                True,
                raw,
            )
        return AffineExpression("0", _multiply(left.offset, right.offset), True, raw)

    return AffineExpression("0", "0", False, raw)
