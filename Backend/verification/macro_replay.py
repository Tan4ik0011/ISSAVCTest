"""Independent preprocessor replay for the reduction-fission loop bound.

This module is used only by ``certificate_verifier`` and deliberately shares no
implementation with the certificate producer.  It accepts explicitly supplied
command-line definitions and quoted-header bytes; absent evidence fails closed.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re

_NAME = r"[A-Za-z_]\w*"
_LINE = re.compile(rf"^[ \t]*#[ \t]*({_NAME})(?:[ \t]+(.*?))?[ \t]*$")
_DEFINE = re.compile(rf"^({_NAME})([ \t]*\([^)]*\))?(?:[ \t]+(.*))?$", re.S)
_QUOTED_INCLUDE = re.compile(r'^"([^"\n]+)"$')


def context_digest(context: dict | None) -> str | None:
    if context is None:
        return None
    encoded = json.dumps(context, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _blank_comments(text: str) -> str:
    token = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', re.S)

    def replace(match: re.Match[str]) -> str:
        value = match.group(0)
        if value.startswith(("//", "/*")):
            return "".join("\n" if char == "\n" else " " for char in value)
        return value

    return token.sub(replace, text)


def _expand(text: str, macros: dict[str, tuple[str, str]], seen=()) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(0)
        if name not in macros or name in seen:
            return name
        value, _ = macros[name]
        return "(" + _expand(value, macros, (*seen, name)) + ")"

    return re.sub(_NAME, replace, text)


def _integer_condition(expression: str, macros: dict[str, tuple[str, str]]) -> int | None:
    def defined(match: re.Match[str]) -> str:
        return str(int((match.group(1) or match.group(2)) in macros))

    value = re.sub(
        rf"\bdefined[ \t]*(?:\([ \t]*({_NAME})[ \t]*\)|({_NAME}))",
        defined,
        expression,
    )
    value = _expand(value, macros)
    value = value.replace("&&", " and ").replace("||", " or ")
    value = re.sub(r"!(?!=)", " not ", value)
    value = re.sub(r"(?<=\d)[uUlL]+\b", "", value)
    value = value.replace("/", "//")
    try:
        tree = ast.parse(value, mode="eval")
    except (SyntaxError, ValueError):
        return None

    def visit(node: ast.AST) -> int | None:
        if isinstance(node, ast.Expression):
            return visit(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in {int, bool}:
            return int(node.value)
        if isinstance(node, ast.UnaryOp):
            operand = visit(node.operand)
            if operand is None:
                return None
            if isinstance(node.op, ast.Not):
                return int(not operand)
            if isinstance(node.op, ast.USub):
                return -operand
            if isinstance(node.op, ast.UAdd):
                return operand
            if isinstance(node.op, ast.Invert):
                return ~operand
            return None
        if isinstance(node, ast.BoolOp):
            operands = [visit(item) for item in node.values]
            if any(item is None for item in operands):
                return None
            if isinstance(node.op, ast.And):
                return int(all(operands))
            if isinstance(node.op, ast.Or):
                return int(any(operands))
            return None
        if isinstance(node, ast.BinOp):
            left, right = visit(node.left), visit(node.right)
            if left is None or right is None:
                return None
            try:
                if isinstance(node.op, ast.Add):
                    return left + right
                if isinstance(node.op, ast.Sub):
                    return left - right
                if isinstance(node.op, ast.Mult):
                    return left * right
                if isinstance(node.op, ast.FloorDiv):
                    return left // right if right else None
                if isinstance(node.op, ast.Mod):
                    return left % right if right else None
                if isinstance(node.op, ast.LShift):
                    return left << right
                if isinstance(node.op, ast.RShift):
                    return left >> right
                if isinstance(node.op, ast.BitAnd):
                    return left & right
                if isinstance(node.op, ast.BitOr):
                    return left | right
                if isinstance(node.op, ast.BitXor):
                    return left ^ right
            except (ArithmeticError, ValueError):
                return None
            return None
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            left, right = visit(node.left), visit(node.comparators[0])
            if left is None or right is None:
                return None
            operation = node.ops[0]
            if isinstance(operation, ast.Eq):
                return int(left == right)
            if isinstance(operation, ast.NotEq):
                return int(left != right)
            if isinstance(operation, ast.Lt):
                return int(left < right)
            if isinstance(operation, ast.LtE):
                return int(left <= right)
            if isinstance(operation, ast.Gt):
                return int(left > right)
            if isinstance(operation, ast.GtE):
                return int(left >= right)
        return None

    return visit(tree)


def _integer_literal(replacement: str) -> int | None:
    compact = re.sub(r"\s+", "", replacement)
    while compact.startswith("(") and compact.endswith(")"):
        depth = 0
        outer = True
        for index, char in enumerate(compact):
            depth += (char == "(") - (char == ")")
            if depth == 0 and index != len(compact) - 1:
                outer = False
                break
        if not outer:
            break
        compact = compact[1:-1]
    return int(compact) if re.fullmatch(r"[0-9]+", compact) else None


def evaluate_at(
    source: str,
    name: str,
    position: int,
    context: dict | None,
) -> dict:
    """Evaluate one object-like macro in the active environment at ``position``."""
    context = context or {}
    defines = context.get("defines", {})
    headers = context.get("headers", {})
    if not isinstance(defines, dict) or not isinstance(headers, dict):
        return {
            "replacement": None,
            "literal": None,
            "reliable": False,
            "issues": ["invalid_replay_context"],
        }
    macros = {str(key): (str(value), "command_line") for key, value in defines.items()}
    issues = []

    def scan(text: str, origin: str, include_chain=()):
        frames = []

        def active() -> bool:
            return all(frame["active"] for frame in frames)

        for line in _blank_comments(text).splitlines():
            parsed = _LINE.match(line)
            if parsed is None:
                continue
            directive, argument = parsed.group(1), (parsed.group(2) or "").strip()
            if directive in {"if", "ifdef", "ifndef"}:
                parent = active()
                if directive == "ifdef":
                    condition = int(argument in macros)
                elif directive == "ifndef":
                    condition = int(argument not in macros)
                else:
                    condition = _integer_condition(argument, macros)
                if condition is None:
                    if parent:
                        issues.append("unsupported_conditional:" + argument)
                    condition = 0
                frames.append(
                    {
                        "parent": parent,
                        "active": parent and bool(condition),
                        "taken": bool(condition),
                    }
                )
            elif directive == "elif":
                if not frames:
                    issues.append("unexpected_elif")
                    continue
                frame = frames[-1]
                condition = _integer_condition(argument, macros)
                if condition is None:
                    if frame["parent"]:
                        issues.append("unsupported_conditional:" + argument)
                    condition = 0
                frame["active"] = frame["parent"] and not frame["taken"] and bool(condition)
                frame["taken"] = frame["taken"] or bool(condition)
            elif directive == "else":
                if not frames:
                    issues.append("unexpected_else")
                    continue
                frame = frames[-1]
                frame["active"] = frame["parent"] and not frame["taken"]
                frame["taken"] = True
            elif directive == "endif":
                if frames:
                    frames.pop()
                else:
                    issues.append("unexpected_endif")
            elif not active():
                continue
            elif directive == "undef":
                macros.pop(argument, None)
            elif directive == "define":
                parsed_define = _DEFINE.match(argument)
                if parsed_define is None:
                    issues.append("unsupported_define:" + argument)
                    continue
                key, parameters, replacement = parsed_define.groups()
                if parameters is not None:
                    macros.pop(key, None)
                else:
                    macros[key] = ((replacement or "").strip(), origin)
            elif directive == "include":
                included = _QUOTED_INCLUDE.fullmatch(argument)
                if included is None:
                    continue
                header = included.group(1)
                if header not in headers:
                    issues.append("missing_header:" + header)
                elif header in include_chain:
                    issues.append("recursive_include:" + header)
                elif not isinstance(headers[header], str):
                    issues.append("invalid_header:" + header)
                else:
                    scan(headers[header], "header:" + header, (*include_chain, header))

    if not 0 <= position <= len(source):
        return {
            "replacement": None,
            "literal": None,
            "reliable": False,
            "issues": ["invalid_loop_position"],
        }
    scan(source[:position], "source")
    if name not in macros:
        return {
            "replacement": None,
            "literal": None,
            "reliable": False,
            "issues": issues or ["macro_not_defined"],
        }
    replacement, _ = macros[name]
    expanded = re.sub(r"\s+", "", _expand(replacement, macros))
    return {
        "replacement": expanded,
        "literal": _integer_literal(expanded),
        "reliable": not issues,
        "issues": issues,
    }


def replay_reduction_bound(
    original: str,
    candidate: str,
    original_position: int,
    candidate_positions: list[int],
    name: str,
    build_context: dict | None,
) -> dict:
    """Independently require the same reliable literal at every pass."""
    evaluations = [
        evaluate_at(original, name, original_position, build_context),
        *[
            evaluate_at(candidate, name, position, build_context)
            for position in candidate_positions
        ],
    ]
    literals = [item["literal"] for item in evaluations]
    identical = (
        evaluations[0]["replacement"] is not None
        and all(
            item["replacement"] == evaluations[0]["replacement"]
            for item in evaluations[1:]
        )
    )
    proved = (
        identical
        and literals[0] is not None
        and all(item["literal"] == literals[0] for item in evaluations)
        and all(item["reliable"] for item in evaluations)
    )
    issues = [issue for item in evaluations for issue in item["issues"]]
    context_reason = any(
        issue.startswith(("missing_header:", "invalid_header:", "invalid_replay_context"))
        for issue in issues
    )
    required = False
    if build_context is not None:
        plain = [
            evaluate_at(original, name, original_position, None),
            *[
                evaluate_at(candidate, name, position, None)
                for position in candidate_positions
            ],
        ]
        required = any(
            (actual["replacement"], actual["literal"], actual["reliable"])
            != (item["replacement"], item["literal"], item["reliable"])
            for actual, item in zip(evaluations, plain, strict=True)
        )
    elif any(
        issue in {"macro_not_defined", "invalid_loop_position"}
        for issue in issues
    ):
        # The caller can refine this using the producer's declaration that a
        # command-line context was required.  The value itself is never trusted.
        context_reason = False
    return {
        "literal_trip_count": literals[0] if proved else None,
        "proved": proved,
        "reason": (
            "effective_loop_bound_literal_proven"
            if proved
            else "effective_loop_bound_context_unavailable"
            if context_reason
            else "effective_loop_bound_not_proven"
        ),
        "evaluations": evaluations,
        "build_context_required": required,
        "build_context_sha256": context_digest(build_context),
    }
