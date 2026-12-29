"""Producer-side evaluation of object-like macros at exact source positions.

This is a deliberately small, fail-closed C preprocessor model for loop bounds.
It follows active conditional branches, object-like defines/undefs and explicitly
provided textual headers/command-line definitions.  It is not a C++ expression
evaluator: a positive result still requires one parenthesised decimal integer.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
from typing import Any

_NAME = r"[A-Za-z_]\w*"
_DIRECTIVE = re.compile(rf"^\s*#\s*({_NAME})(?:\s+(.*?))?\s*$")
_DEFINE = re.compile(rf"^({_NAME})(\s*\([^)]*\))?(?:\s+(.*))?$", re.S)
_INCLUDE = re.compile(r'^\s*"([^"]+)"\s*$')
_INTEGER = re.compile(r"[0-9]+")


def context_digest(build_context: dict[str, Any] | None) -> str | None:
    if build_context is None:
        return None
    canonical = json.dumps(build_context, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _without_comments(text: str) -> str:
    pattern = re.compile(
        r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', re.S
    )

    def replace(match: re.Match[str]) -> str:
        token = match.group(0)
        if token.startswith(("//", "/*")):
            return "".join("\n" if char == "\n" else " " for char in token)
        return token

    return pattern.sub(replace, text)


def _strip_outer_parentheses(text: str) -> str:
    value = text.strip()
    while value.startswith("(") and value.endswith(")"):
        depth = 0
        balanced = True
        for index, char in enumerate(value):
            depth += (char == "(") - (char == ")")
            if depth == 0 and index != len(value) - 1:
                balanced = False
                break
        if not balanced:
            break
        value = value[1:-1].strip()
    return value


def _expand(
    text: str,
    macros: dict[str, tuple[str, str]],
    origins: set[str] | None = None,
    stack: tuple[str, ...] = (),
) -> tuple[str, set[str]]:
    origins = set() if origins is None else set(origins)

    def replace(match: re.Match[str]) -> str:
        name = match.group(0)
        if name not in macros or name in stack:
            return name
        replacement, origin = macros[name]
        origins.add(origin)
        expanded, _ = _expand(replacement, macros, origins, (*stack, name))
        return f"({expanded})"

    expanded = re.sub(_NAME, replace, text)
    return expanded, origins


def _condition_value(expression: str, macros: dict[str, tuple[str, str]]) -> int | None:
    def defined(match: re.Match[str]) -> str:
        name = match.group(1) or match.group(2)
        return "1" if name in macros else "0"

    replaced = re.sub(
        rf"\bdefined\s*(?:\(\s*({_NAME})\s*\)|({_NAME}))",
        defined,
        expression,
    )
    expanded, _ = _expand(replaced, macros)
    expanded = expanded.replace("&&", " and ").replace("||", " or ")
    expanded = re.sub(r"!(?!=)", " not ", expanded)
    try:
        tree = ast.parse(expanded.strip(), mode="eval")
    except (SyntaxError, ValueError):
        return None

    def evaluate(node: ast.AST) -> int | None:
        if isinstance(node, ast.Expression):
            return evaluate(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, bool)):
            return int(node.value)
        if isinstance(node, ast.UnaryOp):
            value = evaluate(node.operand)
            if value is None:
                return None
            if isinstance(node.op, ast.Not):
                return int(not value)
            if isinstance(node.op, ast.USub):
                return -value
            if isinstance(node.op, ast.UAdd):
                return value
            if isinstance(node.op, ast.Invert):
                return ~value
        if isinstance(node, ast.BoolOp):
            values = [evaluate(item) for item in node.values]
            if any(value is None for value in values):
                return None
            if isinstance(node.op, ast.And):
                return int(all(values))
            if isinstance(node.op, ast.Or):
                return int(any(values))
        if isinstance(node, ast.BinOp):
            left, right = evaluate(node.left), evaluate(node.right)
            if left is None or right is None:
                return None
            operations = {
                ast.Add: lambda: left + right,
                ast.Sub: lambda: left - right,
                ast.Mult: lambda: left * right,
                ast.FloorDiv: lambda: left // right if right else None,
                ast.Div: lambda: left // right if right else None,
                ast.Mod: lambda: left % right if right else None,
                ast.LShift: lambda: left << right,
                ast.RShift: lambda: left >> right,
                ast.BitAnd: lambda: left & right,
                ast.BitOr: lambda: left | right,
                ast.BitXor: lambda: left ^ right,
            }
            for operation, function in operations.items():
                if isinstance(node.op, operation):
                    try:
                        return function()
                    except (ValueError, OverflowError):
                        return None
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            left, right = evaluate(node.left), evaluate(node.comparators[0])
            if left is None or right is None:
                return None
            comparisons = {
                ast.Eq: left == right,
                ast.NotEq: left != right,
                ast.Lt: left < right,
                ast.LtE: left <= right,
                ast.Gt: left > right,
                ast.GtE: left >= right,
            }
            for operation, result in comparisons.items():
                if isinstance(node.ops[0], operation):
                    return int(result)
        return None

    return evaluate(tree)


def evaluate_object_macro(
    source: str,
    name: str,
    position: int,
    build_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the macro environment active immediately before ``position``."""
    context = build_context or {}
    defines = context.get("defines", {})
    headers = context.get("headers", {})
    if not isinstance(defines, dict) or not isinstance(headers, dict):
        raise TypeError("build_context defines and headers must be dictionaries")
    macros = {
        str(key): (str(value), "command_line") for key, value in defines.items()
    }
    issues: list[str] = []
    if position < 0 or position > len(source):
        issues.append("invalid_loop_position")
        prefix = ""
    else:
        prefix = source[:position]

    def active(frames: list[dict[str, bool]]) -> bool:
        return all(frame["active"] for frame in frames)

    def apply(text: str, origin: str, include_stack: tuple[str, ...]) -> None:
        frames: list[dict[str, bool]] = []
        for raw_line in _without_comments(text).splitlines():
            match = _DIRECTIVE.match(raw_line)
            if match is None:
                continue
            directive, argument = match.group(1), (match.group(2) or "").strip()
            if directive in {"if", "ifdef", "ifndef"}:
                parent = active(frames)
                if directive == "ifdef":
                    condition = int(argument in macros)
                elif directive == "ifndef":
                    condition = int(argument not in macros)
                else:
                    condition = _condition_value(argument, macros)
                if condition is None:
                    if parent:
                        issues.append(f"unsupported_conditional:{argument}")
                    condition = 0
                frames.append(
                    {
                        "parent": parent,
                        "active": parent and bool(condition),
                        "taken": bool(condition),
                    }
                )
                continue
            if directive == "elif":
                if not frames:
                    issues.append("unexpected_elif")
                    continue
                frame = frames[-1]
                condition = _condition_value(argument, macros)
                if condition is None:
                    if frame["parent"]:
                        issues.append(f"unsupported_conditional:{argument}")
                    condition = 0
                frame["active"] = (
                    frame["parent"] and not frame["taken"] and bool(condition)
                )
                frame["taken"] = frame["taken"] or bool(condition)
                continue
            if directive == "else":
                if not frames:
                    issues.append("unexpected_else")
                    continue
                frame = frames[-1]
                frame["active"] = frame["parent"] and not frame["taken"]
                frame["taken"] = True
                continue
            if directive == "endif":
                if frames:
                    frames.pop()
                else:
                    issues.append("unexpected_endif")
                continue
            if not active(frames):
                continue
            if directive == "undef":
                macros.pop(argument, None)
                continue
            if directive == "define":
                definition = _DEFINE.match(argument)
                if definition is None:
                    issues.append(f"unsupported_define:{argument}")
                    continue
                macro_name, parameters, replacement = definition.groups()
                if parameters is not None:
                    macros.pop(macro_name, None)
                else:
                    macros[macro_name] = ((replacement or "").strip(), origin)
                continue
            if directive == "include":
                included = _INCLUDE.match(argument)
                if included is None:
                    # Angle-bracket system headers do not fabricate a known bound.
                    continue
                header = included.group(1)
                if header not in headers:
                    issues.append(f"missing_header:{header}")
                elif header in include_stack:
                    issues.append(f"recursive_include:{header}")
                else:
                    content = headers[header]
                    if not isinstance(content, str):
                        issues.append(f"invalid_header:{header}")
                    else:
                        apply(content, f"header:{header}", (*include_stack, header))
        if frames:
            # A loop can legally reside inside an active conditional; malformed
            # nesting is conservatively rejected only when evaluation is unknown.
            return

    apply(prefix, "source", ())
    if name not in macros:
        return {
            "macro": name,
            "replacement": None,
            "literal_trip_count": None,
            "reliable": False,
            "issues": issues or ["macro_not_defined"],
            "origins": [],
        }
    replacement, origin = macros[name]
    expanded, origins = _expand(replacement, macros, {origin})
    normalized = _strip_outer_parentheses(re.sub(r"\s+", "", expanded))
    literal = int(normalized) if _INTEGER.fullmatch(normalized) else None
    return {
        "macro": name,
        "replacement": normalized,
        "literal_trip_count": literal,
        "reliable": not issues,
        "issues": issues,
        "origins": sorted(origins),
    }
