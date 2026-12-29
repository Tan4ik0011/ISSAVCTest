"""Independent replay for bounded integer-scalar fission decisions.

This module deliberately imports neither the producer nor its fission scanner.
The caller supplies loops found by the independent certificate scanner.  Every
premise and every serialized evidence field is reconstructed from source.
"""

from __future__ import annotations

import re

_NAME = r"[A-Za-z_]\w*"
_INTEGRAL = r"(?:int|long|long long|short|unsigned|unsigned int|unsigned long)"
_HEADER_INTEGRAL = r"(?:int|longlong|short|unsigned|unsignedint|unsignedlong)"
_UPDATE = re.compile(rf"^({_NAME})(\+=|\*=)({_NAME})\[([^\[\]]+)\];$")
_POINTER_LIST = re.compile(
    rf"\b(?:const\s+)?({_INTEGRAL})\s*((?:\*\s*{_NAME}\s*,?\s*)+);",
    re.S,
)


def _flat(value: str) -> str:
    return re.sub(r"\s+", "", value)


def _code(value: str) -> str:
    """Mask comments and literals while retaining positions and code braces."""
    pattern = re.compile(
        r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',
        re.S,
    )

    def replace(match: re.Match) -> str:
        token = match.group(0)
        if token.startswith(("/", '"', "'")) and not token.startswith(("//", "/*")):
            return "".join("\n" if char == "\n" else " " for char in token)
        return "".join("\n" if char == "\n" else " " for char in token)

    return pattern.sub(replace, value)


def _depths(value: str) -> list[int]:
    result = []
    depth = 0
    for char in _code(value):
        result.append(depth)
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
    return result


def _pointer_types(original: str) -> dict[str, str]:
    result = {}
    prefix = original[: original.find("{")]
    for match in re.finditer(rf"\b(?:const\s+)?({_INTEGRAL})\s*\*\s*({_NAME})", prefix):
        result[match[2]] = _flat(match[1])
    for declaration in _POINTER_LIST.finditer(original):
        for name in re.findall(rf"\*\s*({_NAME})", declaration[2]):
            result[name] = _flat(declaration[1])
    return result


def _header(header: str, original: str) -> tuple[str, str] | None:
    match = re.fullmatch(
        rf"for\(({_HEADER_INTEGRAL})({_NAME})=0;\2<({_NAME}|[0-9]+);"
        rf"(?:\+\+\2|\2\+\+|\2\+=1)\)",
        header,
    )
    if match is None:
        return None
    _, induction, bound = match.groups()
    if bound.isdecimal():
        return induction, bound
    if re.search(rf"&\s*{re.escape(bound)}\b", original):
        return None
    if re.search(
        rf"\b{re.escape(bound)}\s*(?:\+=|-=|\*=|/=|%=|&=|\|=|\^=|=|\+\+|--)",
        original,
    ):
        return None
    return induction, bound


def _pure_index(index: str, induction: str) -> bool:
    if "++" in index or "--" in index:
        return False
    integer = r"(?:0|[1-9]\d*)(?:[uU]|[lL]|[uU][lL]|[lL][uU])?"
    if not re.fullmatch(rf"(?:{re.escape(induction)}|{integer}|[()+*\-])+", index):
        return False
    if any(name != induction for name in re.findall(_NAME, re.sub(integer, "", index))):
        return False
    depth = 0
    for char in index:
        depth += (char == "(") - (char == ")")
        if depth < 0:
            return False
    return depth == 0


def _initial(original: str, loop_start: int, scalar: str) -> tuple[str, int] | None:
    body_start = original.find("{")
    if body_start < 0:
        return None
    prefix = original[body_start + 1 : loop_start]
    depths = _depths(original[:loop_start])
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
    value = int(declarations[0][2])
    if not -(2**31) <= value < 2**31:
        return None
    return _flat(declarations[0][1]), value


def _reductions(source) -> list[dict] | None:
    result = []
    for statement in source.statements:
        match = _UPDATE.fullmatch(_flat(statement))
        if match is None:
            return None
        scalar, operator, array, index = match.groups()
        result.append(
            {"scalar": scalar, "operator": operator, "array": array, "index": index}
        )
    return result


def _owners(source, groups) -> dict[int, int]:
    result = {}
    for pass_index, loop in enumerate(groups):
        for statement in loop.statements:
            for index, source_statement in enumerate(source.statements):
                if _flat(statement) == _flat(source_statement):
                    result[index] = pass_index
    return result


def _visible_return(original: str, loop_end: int, scalar: str) -> bool:
    return bool(
        re.fullmatch(
            rf"\s*return\s+{re.escape(scalar)}\s*;\s*\}}\s*",
            original[loop_end:],
        )
    )


def _negative_witness(reductions: list[dict], bound: str, scalar: str) -> dict:
    a = [1, 2]
    b = [2, 3]
    original_value = 0
    for a_value, b_value in zip(a, b, strict=True):
        original_value += a_value
        original_value *= b_value
    candidate_value = 0
    for a_value in a:
        candidate_value += a_value
    for b_value in b:
        candidate_value *= b_value
    return {
        "kind": "shared_integer_scalar_noncommutative_fission",
        "scalar": scalar,
        "input": {
            bound: 2,
            "initial_scalar": 0,
            reductions[0]["array"]: a,
            reductions[1]["array"]: b,
            "arrays": "two readable disjoint int arrays; no aliases required",
        },
        "observed_difference": {
            "original": original_value,
            "candidate": candidate_value,
            "original_schedule": "((0+a[0])*b[0]+a[1])*b[1]",
            "candidate_schedule": "(0+a[0]+a[1])*b[0]*b[1]",
        },
    }


def replay_integer_scalar_reduction(
    certificate: dict, source, groups: list, original: str
) -> str:
    """Return the independently established decision, or ``unknown``."""
    schedule = certificate.get("source_schedule", {})
    reason = certificate.get("reason")
    if (
        schedule.get("status") != certificate.get("status")
        or schedule.get("reason") != reason
    ):
        return "unknown"
    reductions = _reductions(source)
    if reductions is None or len(reductions) < 2 or "volatile" in original:
        return "unknown"
    header = _header(source.header, original)
    if header is None:
        return "unknown"
    induction, bound = header
    if any(not _pure_index(item["index"], induction) for item in reductions):
        return "unknown"
    arrays = _pointer_types(original)
    scalars = {item["scalar"] for item in reductions}
    if any(item["array"] not in arrays or item["array"] in scalars for item in reductions):
        return "unknown"
    owners = _owners(source, groups)
    scalar_sequence = [item["scalar"] for item in reductions]

    if induction in scalar_sequence:
        return "unknown"

    if reason == "shared_scalar_noncommutative_updates_separated":
        if (
            len(reductions) != 2
            or scalar_sequence[0] != scalar_sequence[1]
            or [item["operator"] for item in reductions] != ["+=", "*="]
            or owners != {0: 0, 1: 1}
            or any(item["index"] != induction for item in reductions)
            or any(arrays[item["array"]] != "int" for item in reductions)
            or len({item["array"] for item in reductions}) != 2
        ):
            return "unknown"
        scalar = scalar_sequence[0]
        if (
            _initial(original, source.start, scalar) != ("int", 0)
            or re.search(rf"&\s*{re.escape(scalar)}\b", original)
            or re.search(
                r"\b(?:return|throw|goto|break|continue)\b", original[: source.start]
            )
            or not _visible_return(original, source.end, scalar)
        ):
            return "unknown"
        witness = _negative_witness(reductions, bound, scalar)
        if witness["observed_difference"]["original"] != 12:
            return "unknown"
        if witness["observed_difference"]["candidate"] != 18:
            return "unknown"
        return "rejected" if schedule.get("counterexample") == witness else "unknown"

    if reason != "independent_integer_scalar_reduction_fission_preserves_order":
        return "unknown"
    if len(set(scalar_sequence)) != len(scalar_sequence) or any(
        item["operator"] != "+=" for item in reductions
    ):
        return "unknown"
    initialized = {}
    for item in reductions:
        scalar = item["scalar"]
        initial = _initial(original, source.start, scalar)
        if initial is None or initial[0] != arrays[item["array"]]:
            return "unknown"
        if re.search(rf"&\s*{re.escape(scalar)}\b", original):
            return "unknown"
        initialized[scalar] = initial[1]
    expected = {
        "kind": "independent_integer_scalar_reduction_fission",
        "induction": induction,
        "bound": bound,
        "reductions": [
            {**item, "type": arrays[item["array"]], "initial": initialized[item["scalar"]]}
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
    return "verified" if schedule.get("contract") == expected else "unknown"
