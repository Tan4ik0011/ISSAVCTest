"""Bounded fission rules for independent integer scalar reductions.

The positive lemma keeps every individual reduction in its original iteration
order.  Input arrays are read-only inside the loop, so even read-only aliases do
not change the result.  The negative rule constructs a concrete two-iteration
witness when non-commuting updates of one shared scalar are separated.

Only ordinary, nonvolatile, locally initialized scalar reductions with a known
integral element type are considered.  Every other shape fails closed.
"""

from __future__ import annotations

import re

_NAME = r"[A-Za-z_]\w*"
_INTEGRAL = r"(?:int|long|long long|short|unsigned|unsigned int|unsigned long)"
_UPDATE = re.compile(rf"^({_NAME})(\+=|\*=)({_NAME})\[([^\[\]]+)\];$")
_POINTER_LIST = re.compile(
    rf"\b(?:const\s+)?({_INTEGRAL})\s*"
    rf"((?:\*\s*{_NAME}\s*,?\s*)+);",
    re.S,
)


def _flat(value: str) -> str:
    return re.sub(r"\s+", "", value)


def _pure_index(index: str, induction: str) -> bool:
    compact = _flat(index)
    if "++" in compact or "--" in compact:
        return False
    integer = r"(?:0|[1-9]\d*)(?:[uU]|[lL]|[uU][lL]|[lL][uU])?"
    if not re.fullmatch(rf"(?:{re.escape(induction)}|{integer}|[()+*\-])+", compact):
        return False
    if any(name != induction for name in re.findall(_NAME, re.sub(integer, "", compact))):
        return False
    depth = 0
    for char in compact:
        depth += (char == "(") - (char == ")")
        if depth < 0:
            return False
    return depth == 0


def _header(header: str, function_source: str) -> tuple[str, str] | None:
    match = re.fullmatch(
        rf"for\s*\(\s*{_INTEGRAL}\s+({_NAME})\s*=\s*0\s*;"
        rf"\s*\1\s*<\s*({_NAME}|[0-9]+)\s*;"
        rf"\s*(?:\+\+\s*\1|\1\s*\+\+|\1\s*\+=\s*1)\s*\)",
        header,
    )
    if match is None:
        return None
    induction, bound = match.groups()
    if bound.isdecimal():
        return induction, bound
    if re.search(rf"&\s*{re.escape(bound)}\b", function_source):
        return None
    if re.search(
        rf"\b{re.escape(bound)}\s*(?:\+=|-=|\*=|/=|%=|&=|\|=|\^=|=|\+\+|--)",
        function_source,
    ):
        return None
    return induction, bound


def _pointer_types(source_context: str, parameter_types: dict[str, str]) -> dict[str, str]:
    result = {
        name: _flat(type_name)
        for name, type_name in parameter_types.items()
        if re.fullmatch(_INTEGRAL, type_name)
    }
    for declaration in _POINTER_LIST.finditer(source_context):
        type_name = _flat(declaration[1])
        for name in re.findall(rf"\*\s*({_NAME})", declaration[2]):
            result[name] = type_name
    return result


def _code_depths(value: str) -> list[int]:
    """Track C++ brace depth without counting comments or literals."""
    pattern = re.compile(
        r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',
        re.S,
    )
    masked = pattern.sub(
        lambda match: "".join("\n" if char == "\n" else " " for char in match.group(0)),
        value,
    )
    result = []
    depth = 0
    for char in masked:
        result.append(depth)
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
    return result


def _local_integer_initial(
    function_source: str, loop_start: int, scalar: str
) -> tuple[str, int] | None:
    body_start = function_source.find("{")
    if body_start < 0 or loop_start < body_start:
        return None
    prefix = function_source[body_start + 1 : loop_start]
    depths = _code_depths(function_source[:loop_start])
    offset = body_start + 1
    declarations = [
        match
        for match in re.finditer(
            rf"\b({_INTEGRAL})\s+{re.escape(scalar)}\s*=\s*([+-]?\d+)\s*;",
            prefix,
        )
        if depths[offset + match.start()] == 1
    ]
    if len(declarations) != 1:
        return None
    writes = list(
        re.finditer(
            rf"(?:\b{_INTEGRAL}\s+)?\b{re.escape(scalar)}\s*"
            rf"(?:\+=|-=|\*=|/=|%=|&=|\|=|\^=|=|\+\+|--)",
            prefix,
        )
    )
    if len(writes) != 1 or writes[0].start() != declarations[0].start():
        return None
    type_name = _flat(declarations[0][1])
    value = int(declarations[0][2])
    if not -(2**31) <= value < 2**31:
        return None
    return type_name, value


def _visible_return(function_source: str, loop_end: int, scalar: str) -> bool:
    suffix = function_source[loop_end:]
    return bool(
        re.fullmatch(
            rf"\s*return\s+{re.escape(scalar)}\s*;\s*\}}\s*",
            suffix,
        )
    )


def _parsed_reductions(
    statements: list[str], parameter_types: dict[str, str], source_context: str
) -> tuple[list[dict], dict[str, str]] | None:
    parsed = []
    for statement in statements:
        match = _UPDATE.fullmatch(_flat(statement))
        if match is None:
            return None
        scalar, operator, array, index = match.groups()
        parsed.append(
            {
                "scalar": scalar,
                "operator": operator,
                "array": array,
                "index": index,
            }
        )
    return parsed, _pointer_types(source_context, parameter_types)


def analyze_integer_scalar_fission(
    *,
    statements: list[str],
    groups: list[list[int]],
    loop_header: str,
    function_source: str,
    source_context: str,
    loop_start: int,
    loop_end: int,
    parameter_types: dict[str, str],
) -> dict | None:
    """Return a constructive decision, a specific abstention, or ``None``."""
    parsed_result = _parsed_reductions(statements, parameter_types, source_context)
    if parsed_result is None or len(statements) < 2:
        return None
    reductions, arrays = parsed_result
    unknown = {
        "status": "unknown",
        "reason": "integer_scalar_reduction_premises_not_proven",
        "checks": [
            "Each reduction needs a distinct local nonescaping integral accumulator.",
            "Only += over a directly read integral array is accepted for verification.",
            "The loop bound must be stable and every array index must be "
            "pure IV arithmetic.",
            "Nonvolatile ordinary memory and defined C++17 arithmetic are required.",
        ],
    }
    if "volatile" in function_source or "volatile" in source_context:
        return unknown
    header = _header(loop_header, function_source)
    if header is None:
        return unknown
    induction, bound = header
    if any(not _pure_index(item["index"], induction) for item in reductions):
        return unknown
    if any(
        item["array"] not in arrays
        or item["array"] in {entry["scalar"] for entry in reductions}
        for item in reductions
    ):
        return unknown

    scalars = [item["scalar"] for item in reductions]
    if induction in scalars:
        return unknown
    owners = {
        statement: pass_index
        for pass_index, group in enumerate(groups)
        for statement in group
    }
    if (
        len(statements) == 2
        and scalars[0] == scalars[1]
        and [item["operator"] for item in reductions] == ["+=", "*="]
        and owners == {0: 0, 1: 1}
    ):
        scalar = scalars[0]
        initial = _local_integer_initial(function_source, loop_start, scalar)
        arrays_used = {item["array"] for item in reductions}
        if (
            initial == ("int", 0)
            and all(arrays[item["array"]] == "int" for item in reductions)
            and all(item["index"] == induction for item in reductions)
            and len(arrays_used) == 2
            and not re.search(rf"&\s*{re.escape(scalar)}\b", function_source)
            and not re.search(
                r"\b(?:return|throw|goto|break|continue)\b", function_source[:loop_start]
            )
            and _visible_return(function_source, loop_end, scalar)
        ):
            # x=0, a=[1,2], b=[2,3], n=2:
            # original ((0+a0)*b0+a1)*b1 = 12;
            # candidate (0+a0+a1)*b0*b1 = 18.
            return {
                "status": "rejected",
                "reason": "shared_scalar_noncommutative_updates_separated",
                "counterexample": {
                    "kind": "shared_integer_scalar_noncommutative_fission",
                    "scalar": scalar,
                    "input": {
                        bound: 2,
                        "initial_scalar": 0,
                        reductions[0]["array"]: [1, 2],
                        reductions[1]["array"]: [2, 3],
                        "arrays": "two readable disjoint int arrays; no aliases required",
                    },
                    "observed_difference": {
                        "original": 12,
                        "candidate": 18,
                        "original_schedule": "((0+a[0])*b[0]+a[1])*b[1]",
                        "candidate_schedule": "(0+a[0]+a[1])*b[0]*b[1]",
                    },
                },
            }
        return unknown

    if len(set(scalars)) != len(scalars) or any(
        item["operator"] != "+=" for item in reductions
    ):
        return unknown
    initialized = {}
    for item in reductions:
        scalar = item["scalar"]
        initial = _local_integer_initial(function_source, loop_start, scalar)
        if initial is None or initial[0] != arrays[item["array"]]:
            return unknown
        if re.search(rf"&\s*{re.escape(scalar)}\b", function_source):
            return unknown
        initialized[scalar] = initial[1]
    contract = {
        "kind": "independent_integer_scalar_reduction_fission",
        "induction": induction,
        "bound": bound,
        "reductions": [
            {
                **item,
                "type": arrays[item["array"]],
                "initial": initialized[item["scalar"]],
            }
            for item in reductions
        ],
        "precondition": (
            "Defined C++17 executions with readable nonvolatile arrays and "
            "no signed-overflow UB; "
            "arrays may alias because the loop only reads them"
        ),
        "order": (
            "Each scalar performs the same += operations in increasing iteration order"
        ),
    }
    return {
        "status": "verified",
        "reason": "independent_integer_scalar_reduction_fission_preserves_order",
        "contract": contract,
        "checks": [
            "Complete fission and identical normalized iteration domains were "
            "already established.",
            "Every statement is += into a distinct local integral scalar with one "
            "constant initializer.",
            "No accumulator address escapes and no input array is written by the loop.",
            "Each array has a known matching integral element type and a pure affine "
            "IV index.",
            "The nonvolatile loop bound is unchanged; read-only array aliases are "
            "permitted.",
            "Every individual reduction retains its original increasing-iteration "
            "operation order.",
        ],
    }
