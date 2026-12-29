"""Bounded proofs for exact mechanical statement-loop fission.

This recognizer compares complete function text around a loop and requires every
non-setup statement to occur exactly once in the candidate passes.  It proves
only two narrow semantic facts without approximating C++ expressions:

* distributing pure zero stores preserves the final state, even under aliasing;
* moving a same-cell read across a permitted aliasing write, or separating a
  loop-carried scalar index update, gives a concrete source-level counterexample.

Every other recognized transformation remains ``unknown``.  The analysis is
source evidence, not a general C++ equivalence proof or a performance model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..ast.ir import FunctionIR, LoopInfo
from .integer_reduction import analyze_integer_scalar_fission
from .macro_context import context_digest, evaluate_object_macro

_NAME = r"[A-Za-z_]\w*"
_ACCESS = re.compile(rf"\b({_NAME})\s*\[([^\[\]]+)\]")
_SCALAR_UPDATE = re.compile(rf"^\s*({_NAME})\s*(\+=|-=|\*=|/=|=)\s*(.+?)\s*;\s*$", re.S)
_POINTER_DECL = re.compile(
    rf"\b(?:const\s+)?(?:auto|{_NAME}(?:::{_NAME})*)\s*\*\s*"
    rf"({_NAME})\s*=\s*([^;]+);",
    re.S,
)
_ZERO = re.compile(r"(?:0(?:\.0*)?|\.0+)[fFlL]?")
_NUMBER = re.compile(r"[+-]?(?:(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)[fFlL]?")
_INTEGER = re.compile(r"[+-]?\d+")
_INTEGRAL_TYPE = r"(?:int|long|long long|short|unsigned|unsigned int|unsigned long)"
_PRAGMA_OMP = re.compile(r"^[ \t]*#[ \t]*pragma[ \t]+omp[^\n]*(?:\n|$)", re.M)
_TOKEN = re.compile(
    r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\''
    r"|[A-Za-z_]\w*"
    r"|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[A-Za-z]*"
    r"|>>=|<<=|->\*|\.\*|->|\+\+|--|<<|>>|<=|>=|==|!=|&&|\|\|"
    r"|\+=|-=|\*=|/=|%=|&=|\|=|\^=|::|[^\s]"
)


@dataclass(frozen=True, slots=True)
class _LoopBlock:
    loop_id: str
    start: int
    end: int
    header: str
    statements: tuple[str, ...]
    unconditional: bool


@dataclass(frozen=True, slots=True)
class _Access:
    root: str
    index: str


@dataclass(frozen=True, slots=True)
class _Event:
    statement: int
    ordinal: int
    kind: str
    access: _Access
    text: str


@dataclass(frozen=True, slots=True)
class _StatementEffect:
    reads: tuple[_Access, ...]
    write: _Access | None
    scalar_reads: frozenset[str]
    scalar_writes: frozenset[str]
    write_rhs: str


def _strip_comments(text: str) -> str:
    output = []
    index = 0
    state = "code"
    while index < len(text):
        char = text[index]
        following = text[index + 1] if index + 1 < len(text) else ""
        if state == "line_comment":
            if char == "\n":
                state = "code"
                output.append(char)
        elif state == "block_comment":
            if char == "*" and following == "/":
                state = "code"
                index += 1
            elif char == "\n":
                output.append(char)
        elif state in {"string", "character"}:
            output.append(char)
            delimiter = '"' if state == "string" else "'"
            if char == "\\" and following:
                output.append(following)
                index += 1
            elif char == delimiter:
                state = "code"
        elif char == "/" and following == "/":
            state = "line_comment"
            index += 1
        elif char == "/" and following == "*":
            state = "block_comment"
            index += 1
        else:
            output.append(char)
            if char == '"':
                state = "string"
            elif char == "'":
                state = "character"
        index += 1
    return "".join(output)


def _normalize(text: str) -> str:
    without_directives = _PRAGMA_OMP.sub("", text)
    tokens = _TOKEN.findall(_strip_comments(without_directives))
    return " ".join(tokens)


def _normalize_pass_gap(text: str) -> str:
    code = "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("#")
    )
    return _normalize(code)


def _matching_brace(text: str, opening: int) -> int:
    depth = 0
    index = opening
    state = "code"
    while index < len(text):
        char = text[index]
        following = text[index + 1] if index + 1 < len(text) else ""
        if state == "line_comment":
            if char == "\n":
                state = "code"
        elif state == "block_comment":
            if char == "*" and following == "/":
                state = "code"
                index += 1
        elif state in {"string", "character"}:
            delimiter = '"' if state == "string" else "'"
            if char == "\\":
                index += 1
            elif char == delimiter:
                state = "code"
        elif char == "/" and following == "/":
            state = "line_comment"
            index += 1
        elif char == "/" and following == "*":
            state = "block_comment"
            index += 1
        elif char == '"':
            state = "string"
        elif char == "'":
            state = "character"
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    raise ValueError("Unclosed loop body")


def _split_statements(body: str) -> tuple[str, ...] | None:
    statements = []
    start = 0
    depths = [0, 0, 0]
    state = "code"
    index = 0
    while index < len(body):
        char = body[index]
        following = body[index + 1] if index + 1 < len(body) else ""
        if state == "line_comment":
            if char == "\n":
                state = "code"
        elif state == "block_comment":
            if char == "*" and following == "/":
                state = "code"
                index += 1
        elif state in {"string", "character"}:
            delimiter = '"' if state == "string" else "'"
            if char == "\\":
                index += 1
            elif char == delimiter:
                state = "code"
        elif char == "/" and following == "/":
            state = "line_comment"
            index += 1
        elif char == "/" and following == "*":
            state = "block_comment"
            index += 1
        elif char == '"':
            state = "string"
        elif char == "'":
            state = "character"
        elif char == "(":
            depths[0] += 1
        elif char == ")":
            depths[0] -= 1
        elif char == "[":
            depths[1] += 1
        elif char == "]":
            depths[1] -= 1
        elif char == "{":
            depths[2] += 1
        elif char == "}":
            depths[2] -= 1
        elif char == ";" and not any(depths):
            statements.append(body[start : index + 1])
            start = index + 1
        if min(depths) < 0:
            return None
        index += 1
    if _normalize(body[start:]):
        return None
    return tuple(statements)


def _loop_parts(source: str) -> tuple[str, tuple[str, ...]] | None:
    opening = source.find("{")
    if opening < 0:
        return None
    try:
        closing = _matching_brace(source, opening)
    except ValueError:
        return None
    if _normalize(source[closing + 1 :]):
        return None
    statements = _split_statements(source[opening + 1 : closing])
    if statements is None:
        return None
    return _normalize(source[:opening]), statements


def _all_loops(loops: list[LoopInfo]):
    for loop in loops:
        yield loop
        yield from _all_loops(loop.nested)


def _unconditional_loop_context(text: str, start: int) -> bool:
    """Accept only a standalone loop statement directly in the function body."""
    prefix = _strip_comments(
        "\n".join(
            line
            for line in text[:start].splitlines()
            if not line.lstrip().startswith("#")
        )
    )
    depth = 0
    state = "code"
    for index, char in enumerate(prefix):
        prefix[index + 1] if index + 1 < len(prefix) else ""
        if state in {"string", "character"}:
            delimiter = '"' if state == "string" else "'"
            if char == "\\":
                continue
            if char == delimiter:
                state = "code"
            continue
        if char == '"':
            state = "string"
        elif char == "'":
            state = "character"
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
    previous = next((char for char in reversed(prefix) if not char.isspace()), "")
    return depth == 1 and previous in {"", "{", "}", ";"}


def _blocks(function: FunctionIR) -> list[_LoopBlock] | None:
    text = function.source_text
    blocks = []
    for loop in _all_loops(function.loops):
        source = loop.source_text
        if text.count(source) != 1:
            return None
        parts = _loop_parts(source)
        if parts is None:
            # An unsupported outer nest must not hide a supported inner loop.
            continue
        start = text.index(source)
        header, statements = parts
        blocks.append(
            _LoopBlock(
                loop.id,
                start,
                start + len(source),
                header,
                statements,
                _unconditional_loop_context(text, start),
            )
        )
    return sorted(blocks, key=lambda item: item.start)


def _common_prefix(groups: list[list[str]]) -> int:
    if not groups:
        return 0
    limit = min(len(group) for group in groups)
    for index in range(limit):
        value = _normalize(groups[0][index])
        if any(_normalize(group[index]) != value for group in groups[1:]):
            return index
    return limit


def _match_fission(
    original: FunctionIR, candidate: FunctionIR
) -> tuple[dict, list[str], list[list[str]]] | None:
    original_text = original.source_text
    candidate_text = candidate.source_text
    original_blocks = _blocks(original)
    candidate_blocks = _blocks(candidate)
    if original_blocks is None or candidate_blocks is None:
        return None
    matches = []
    for source in original_blocks:
        if not source.unconditional:
            continue
        source_statements = [_normalize(item) for item in source.statements]
        if len(source_statements) != len(set(source_statements)):
            continue
        for offset in range(len(candidate_blocks) - 1):
            for count in range(2, len(candidate_blocks) - offset + 1):
                targets = candidate_blocks[offset : offset + count]
                if any(not target.unconditional for target in targets):
                    continue
                if any(target.header != source.header for target in targets):
                    continue
                if any(
                    left.end > right.start
                    for left, right in zip(targets, targets[1:], strict=False)
                ):
                    continue
                if _normalize(original_text[: source.start]) != _normalize(
                    candidate_text[: targets[0].start]
                ):
                    continue
                if _normalize(original_text[source.end :]) != _normalize(
                    candidate_text[targets[-1].end :]
                ):
                    continue
                if any(
                    _normalize_pass_gap(candidate_text[left.end : right.start])
                    for left, right in zip(targets, targets[1:], strict=False)
                ):
                    continue
                target_groups = [list(target.statements) for target in targets]
                prefix_count = _common_prefix(target_groups)
                if prefix_count:
                    prefix = [_normalize(item) for item in source.statements[:prefix_count]]
                    if prefix != [
                        _normalize(item) for item in target_groups[0][:prefix_count]
                    ]:
                        continue
                groups = []
                used = set()
                valid = True
                for target_group in target_groups:
                    group = []
                    for statement in target_group[prefix_count:]:
                        normalized = _normalize(statement)
                        try:
                            index = source_statements.index(normalized)
                        except ValueError:
                            valid = False
                            break
                        if index < prefix_count or index in used:
                            valid = False
                            break
                        used.add(index)
                        group.append(index)
                    if not group:
                        valid = False
                    if not valid:
                        break
                    groups.append(group)
                if not valid or used != set(range(prefix_count, len(source_statements))):
                    continue
                matches.append((source, targets, prefix_count, groups))
    if len(matches) != 1:
        return None
    source, targets, prefix_count, groups = matches[0]
    record = {
        "original_loop_id": source.loop_id,
        "original_loop_start": source.start,
        "original_loop_end": source.end,
        "candidate_loop_starts": [target.start for target in targets],
        "candidate_loop_ids": [target.loop_id for target in targets],
        "groups": groups,
        "cloned_prefix_statements": list(range(prefix_count)),
        "loop_header": targets[0].header,
    }
    return record, list(source.statements), [list(item.statements) for item in targets]


def _normalize_index(text: str) -> str:
    value = re.sub(r"\s+", "", text)
    value = re.sub(r"\b0\s*\*\s*" + _NAME, "0", value)
    value = re.sub(r"\b1\s*\*\s*(" + _NAME + r")", r"\1", value)
    return value


def _pointer_map(source: str) -> dict[str, tuple[str, str]]:
    pointers = {}
    for match in _POINTER_DECL.finditer(source):
        name, initializer = match.groups()
        rooted = re.match(
            rf"\s*&?\s*({_NAME})(?:\.{_NAME})?\s*"
            rf"(?:\[([^\]]+)\])?(?:\s*\+\s*(.+))?\s*$",
            initializer,
            re.S,
        )
        if rooted:
            root, offset, added = rooted.groups()
            pointers[name] = (root, _normalize_index(added or offset or "0"))
    return pointers


def _access(name: str, index: str, pointers: dict[str, tuple[str, str]]) -> _Access:
    root, offset = pointers.get(name, (name, "0"))
    subscript = _normalize_index(index)
    if offset == "0":
        combined = subscript
    elif subscript == "0":
        combined = offset
    else:
        combined = f"{offset}+{subscript}"
    return _Access(root, combined)


def _assignment(statement: str) -> tuple[str, str, str] | None:
    match = re.match(r"^(.+?)(\+=|-=|\*=|/=|=)(.+);\s*$", statement.strip(), re.S)
    if not match:
        return None
    left, operator, right = match.groups()
    if operator == "=" and re.search(r"(?:==|!=|<=|>=)$", left.strip()):
        return None
    return left.strip(), operator, right.strip()


def _effect(statement: str, pointers: dict[str, tuple[str, str]]) -> _StatementEffect:
    assignment = _assignment(statement)
    rhs = assignment[2] if assignment else statement
    reads = tuple(_access(name, index, pointers) for name, index in _ACCESS.findall(rhs))
    write = None
    scalar_writes = set()
    scalar_read_text = [rhs]
    write_rhs = ""
    if assignment:
        left, operator, _ = assignment
        access = list(_ACCESS.finditer(left))
        if access and access[-1].end() == len(left):
            match = access[-1]
            write = _access(match[1], match[2], pointers)
            scalar_read_text.append(match[2])
            write_rhs = rhs
        else:
            name = re.search(rf"({_NAME})\s*$", left)
            if name:
                scalar_writes.add(name[1])
                if operator != "=":
                    scalar_read_text.append(name[1])
    scalar_reads = set(re.findall(_NAME, "\n".join(scalar_read_text)))
    return _StatementEffect(
        reads,
        write,
        frozenset(scalar_reads),
        frozenset(scalar_writes),
        write_rhs,
    )


def _events(
    statements: list[str],
    groups: list[list[int]],
    prefix_count: int,
    pointers: dict[str, tuple[str, str]],
) -> tuple[list[_Event], list[_StatementEffect]]:
    effects = [_effect(statement, pointers) for statement in statements]
    order = list(range(len(statements)))
    if groups:
        order = []
        for group in groups:
            order.extend(range(prefix_count))
            order.extend(group)
    events = []
    ordinal = 0
    for statement_index in order:
        effect = effects[statement_index]
        for access in effect.reads:
            events.append(
                _Event(
                    statement_index,
                    ordinal,
                    "read",
                    access,
                    statements[statement_index],
                )
            )
            ordinal += 1
        if effect.write is not None:
            events.append(
                _Event(
                    statement_index,
                    ordinal,
                    "write",
                    effect.write,
                    statements[statement_index],
                )
            )
            ordinal += 1
    return events, effects


def _parameters(source: str) -> set[str]:
    prefix = source[: source.find("{")]
    return set(re.findall(_NAME, prefix))


def _restricted_roots(source: str) -> set[str]:
    restricted = set()
    for parameter in source[: source.find("{")].split(","):
        if re.search(r"\b(?:__restrict__|__restrict|restrict)\b", parameter):
            names = re.findall(_NAME, parameter)
            if names:
                restricted.add(names[-1])
    return restricted


def _may_alias(
    left: _Access,
    right: _Access,
    parameters: set[str],
    restricted: set[str],
) -> bool:
    if left.index != right.index:
        return False
    if left.root == right.root:
        return True
    if left.root in restricted or right.root in restricted:
        return False
    return left.root in parameters and right.root in parameters


def _visible_array_read(statement: str, access: _Access) -> bool:
    """Accept only a direct copy or translation, never a masked read."""
    assignment = _assignment(statement)
    if assignment is None or assignment[1] != "=":
        return False
    rhs = _normalize_index(assignment[2])
    cell = _normalize_index(f"{access.root}[{access.index}]")
    return bool(
        re.fullmatch(
            rf"(?:{re.escape(cell)}|{re.escape(cell)}\+{_NUMBER.pattern}"
            rf"|{_NUMBER.pattern}\+{re.escape(cell)})",
            rhs,
        )
    )


def _constant_array_write(statement: str) -> bool:
    assignment = _assignment(statement)
    return bool(
        assignment
        and assignment[1] == "="
        and _NUMBER.fullmatch(_normalize_index(assignment[2]))
    )


def _alias_counterexample(
    original_events: list[_Event],
    candidate_events: list[_Event],
    original_effects: list[_StatementEffect],
    parameters: set[str],
    restricted: set[str],
    source: str,
) -> dict | None:
    # With additional statements a later pass could overwrite the observed cell.
    prefix = source[: source.find("for")]
    if re.search(r"\b(?:return|throw|goto)\b", prefix):
        return None
    if len(original_effects) != 2:
        return None
    for original_read in original_events:
        if original_read.kind != "read":
            continue
        for original_write in original_events:
            if original_write.kind != "write":
                continue
            if not _may_alias(
                original_read.access, original_write.access, parameters, restricted
            ):
                continue
            effect = original_effects[original_write.statement]
            if original_read.statement == original_write.statement:
                continue
            if not _visible_array_read(original_read.text, original_read.access):
                continue
            if not _constant_array_write(original_write.text):
                continue
            if re.search(rf"\b{re.escape(original_write.access.root)}\b", effect.write_rhs):
                continue
            for candidate_read in candidate_events:
                if (
                    candidate_read.kind != "read"
                    or candidate_read.statement != original_read.statement
                    or candidate_read.access != original_read.access
                ):
                    continue
                for candidate_write in candidate_events:
                    if (
                        candidate_write.kind != "write"
                        or candidate_write.statement != original_write.statement
                        or candidate_write.access != original_write.access
                    ):
                        continue
                    before = original_read.ordinal < original_write.ordinal
                    after = candidate_read.ordinal < candidate_write.ordinal
                    if before != after:
                        witness = _alias_witness(
                            original_read.text,
                            original_write.text,
                            original_read.access,
                            original_write.access,
                        )
                        if witness is None:
                            continue
                        return {
                            "kind": "unrestricted_same_cell_read_write_reordering",
                            "read_statement": original_read.statement,
                            "write_statement": original_write.statement,
                            "read_root": original_read.access.root,
                            "write_root": original_write.access.root,
                            "index": original_read.access.index,
                            "original_read_before_write": before,
                            "candidate_read_before_write": after,
                            **witness,
                        }
    return None


def _alias_witness(
    read_statement: str,
    write_statement: str,
    read_access: _Access,
    write_access: _Access,
) -> dict | None:
    """Construct a one-iteration input and prove an unmasked output difference."""
    read_assignment = _assignment(read_statement)
    write_assignment = _assignment(write_statement)
    if not read_assignment or not write_assignment:
        return None
    destination = list(_ACCESS.finditer(read_assignment[0]))
    if len(destination) != 1 or destination[0].end() != len(read_assignment[0]):
        return None
    destination_root = destination[0][1]
    written = float(_normalize_index(write_assignment[2]))
    rhs = _normalize_index(read_assignment[2])
    cell = _normalize_index(f"{read_access.root}[{read_access.index}]")
    offset = 0.0
    if rhs != cell:
        translated = re.fullmatch(
            rf"(?:{re.escape(cell)}\+({_NUMBER.pattern})|({_NUMBER.pattern})\+{re.escape(cell)})",
            rhs,
        )
        if translated is None:
            return None
        offset = float(translated[1] or translated[2])
    initial = 7.0 if written == 5.0 else 5.0
    if destination_root in {read_access.root, write_access.root}:
        original_value = written + offset
        candidate_value = written
    else:
        original_value = written + offset
        candidate_value = initial + offset
    if original_value == candidate_value:
        return None
    return {
        "input": {
            "n": 1,
            "alias": f"{read_access.root} == {write_access.root}",
            "initial_aliased_cell": initial,
            "other_arrays": "disjoint and zero-initialized",
        },
        "observed_difference": {
            "root": destination_root,
            "index": read_access.index,
            "original": original_value,
            "candidate": candidate_value,
        },
    }


def _integer_update_result(source: str, name: str, operator: str, rhs: str) -> int | None:
    """Evaluate one defined 32-bit int update, or decline the counterexample."""
    initial = _initial_integer(source, name)
    if initial is None or not _INTEGER.fullmatch(rhs.strip()):
        return None
    operand = int(rhs)
    if not -(2**31) <= initial < 2**31 or not -(2**31) <= operand < 2**31:
        return None
    if operator == "+=":
        result = initial + operand
    elif operator == "-=":
        result = initial - operand
    elif operator == "*=":
        result = initial * operand
    elif operator == "/=":
        if operand == 0 or (initial == -(2**31) and operand == -1):
            return None
        quotient = abs(initial) // abs(operand)
        result = quotient if (initial >= 0) == (operand >= 0) else -quotient
    else:
        return None
    if not -(2**31) <= result < 2**31:
        return None
    return result


def _initial_integer(source: str, name: str) -> int | None:
    """Use the last unconditional constant initialization before the first loop."""
    prefix = source[: source.find("for")]
    declarations = re.findall(rf"\bint\s+{re.escape(name)}\s*=\s*([+-]?\d+)\s*;", prefix)
    if len(declarations) != 1:
        return None
    assignments = re.findall(
        rf"(?:\bint\s+)?\b{re.escape(name)}\s*=\s*([+-]?\d+)\s*;",
        prefix,
    )
    # Any non-constant write after initialization makes the entry value unknown.
    writes = list(
        re.finditer(
            rf"(?:\bint\s+)?\b{re.escape(name)}\s*(?:\+=|-=|\*=|/=|=)",
            prefix,
        )
    )
    if not assignments or len(writes) != len(assignments):
        return None
    value = int(assignments[-1])
    return value if -(2**31) <= value < 2**31 else None


def _two_iterations_reachable(source: str, header: str) -> bool:
    """Fail closed when a two-iteration witness may not reach the loop."""
    match = re.fullmatch(
        rf"for\s*\(\s*{_INTEGRAL_TYPE}\s+{_NAME}\s*=\s*0\s*;"
        rf"\s*{_NAME}\s*<\s*({_NAME})\s*;"
        rf"\s*(?:\+\+\s*{_NAME}|{_NAME}\s*\+\+|{_NAME}\s*\+=\s*1)\s*\)",
        header,
    )
    if match is None:
        return False
    bound = match[1]
    prefix = source[: source.find("for")]
    if re.search(r"\b(?:return|throw|goto|break|continue)\b", prefix):
        return False
    if re.search(rf"\b{re.escape(bound)}\s*(?:\+=|-=|\*=|/=|=)", prefix):
        return False
    return not re.search(rf"&\s*{re.escape(bound)}\b", prefix)


def _visible_scalar_reader(effect: _StatementEffect, name: str) -> bool:
    if effect.write is None:
        return False
    if effect.write.index == name or any(read.index == name for read in effect.reads):
        return True
    return _normalize(effect.write_rhs) == name


def _scalar_counterexample(
    statements: list[str],
    groups: list[list[int]],
    effects: list[_StatementEffect],
    source: str,
) -> dict | None:
    # Two statements exclude a later store that could mask the observed value.
    if len(statements) != 2:
        return None
    owners = {
        statement: group
        for group, statements_in_group in enumerate(groups)
        for statement in statements_in_group
    }
    for update, effect in enumerate(effects):
        match = _SCALAR_UPDATE.match(statements[update])
        if not match or len(effect.scalar_writes) != 1:
            continue
        name, operator, rhs = match.groups()
        initial = _initial_integer(source, name)
        if operator == "=" or initial is None:
            continue
        if _INTEGER.fullmatch(rhs.strip()) is None:
            continue
        updated = _integer_update_result(source, name, operator, rhs)
        if updated is None or updated == initial:
            continue
        # The concrete witness uses two iterations; hidden early exits are not assumed away.
        loop_start = source.find("for")
        loop_open = source.find("{", loop_start)
        if loop_start < 0 or loop_open < 0:
            continue
        loop_header = _normalize(source[loop_start:loop_open])
        bound_match = re.search(r"<\s*([A-Za-z_]\w*)", loop_header)
        if bound_match is None or not _two_iterations_reachable(source, loop_header):
            continue
        bound = bound_match[1]
        write_occurrences = sum(name in item.scalar_writes for item in effects)
        if write_occurrences != 1:
            continue
        for reader, reader_effect in enumerate(effects):
            if reader >= update or name not in reader_effect.scalar_reads:
                continue
            if not _visible_scalar_reader(reader_effect, name):
                continue
            if owners.get(reader) != owners.get(update):
                return {
                    "kind": "loop_carried_scalar_update_separated",
                    "scalar": name,
                    "reader_statement": reader,
                    "update_statement": update,
                    "reader_pass": owners.get(reader),
                    "update_pass": owners.get(update),
                    "input": {
                        bound: 2,
                        "arrays": (
                            "disjoint; source cells contain distinct sentinels 11 and 22"
                        ),
                    },
                    "observed_difference": {
                        "original": (
                            f"iteration 1 reads scalar/value {updated}; "
                            "the candidate reads the initial scalar/value twice"
                        ),
                        "reader_statement": reader,
                        "initial_scalar": initial,
                        "updated_scalar": updated,
                        "sentinels": [11, 22],
                    },
                }
    return None


def _arithmetic_types(source: str) -> set[str]:
    types = {
        "bool",
        "char",
        "double",
        "float",
        "int",
        "long",
        "long double",
        "long long",
        "short",
        "signed",
        "unsigned",
    }
    for name, target in re.findall(rf"\busing\s+({_NAME})\s*=\s*([^;]+);", source):
        normalized = _normalize(target)
        if normalized in types:
            types.add(name)
    for target, name in re.findall(rf"\btypedef\s+([^;]+?)\s+({_NAME})\s*;", source):
        normalized = _normalize(target)
        if normalized in types:
            types.add(name)
    return types


def _stable_induction(header: str, source: str) -> tuple[str, str] | None:
    """Recognize a local integer IV and a by-value integer trip-count bound."""
    match = re.fullmatch(
        rf"for\s*\(\s*{_INTEGRAL_TYPE}\s+({_NAME})\s*=\s*0\s*;"
        rf"\s*\1\s*<\s*({_NAME})\s*;"
        rf"\s*(?:\+\+\s*\1|\1\s*\+\+|\1\s*\+=\s*1)\s*\)",
        header,
    )
    if match is None:
        return None
    induction, bound = match.groups()
    prefix = source[: source.find("{")]
    if not any(
        re.fullmatch(rf"\s*{_INTEGRAL_TYPE}\s+{re.escape(bound)}\s*\)?\s*", parameter)
        for parameter in prefix.split(",")
    ):
        return None
    return induction, bound


def _pure_index(index: str, induction: str) -> bool:
    """A whitelist for side-effect-free integer IV/constant arithmetic."""
    compact = re.sub(r"\s+", "", index)
    if "++" in compact or "--" in compact:
        return False
    integer = r"(?:0|[1-9]\d*)(?:[uU]|[lL]|[uU][lL]|[lL][uU])?"
    if not re.fullmatch(rf"(?:{re.escape(induction)}|{integer}|[()+*\-])+", compact):
        return False
    if any(name != induction for name in re.findall(_NAME, compact)):
        # Integer suffixes are not identifiers in the grammar accepted above.
        stripped = re.sub(integer, "", compact)
        if any(name != induction for name in re.findall(_NAME, stripped)):
            return False
    depth = 0
    for char in compact:
        depth += (char == "(") - (char == ")")
        if depth < 0:
            return False
    return depth == 0


def _zero_store(
    statement: str,
    arithmetic_types: set[str],
    value_types: dict[str, str],
    induction: str | None,
) -> bool:
    assignment = _assignment(statement)
    if not assignment:
        return False
    left, operator, right = assignment
    if operator != "=":
        return False
    value = right.strip()
    cast = re.fullmatch(rf"({_NAME})\s*\(\s*(.*?)\s*\)", value, re.S)
    if _ZERO.fullmatch(value):
        pass
    elif not (cast and cast[1] in arithmetic_types and _ZERO.fullmatch(cast[2].strip())):
        return False
    access = list(_ACCESS.finditer(left))
    if len(access) != 1 or access[0].start() != 0 or access[0].end() != len(left):
        return False
    if access[0][1] not in value_types or induction is None:
        return False
    index = access[0][2]
    return _pure_index(index, induction)


def _floating_aliases(source: str) -> set[str]:
    result = {"float", "double", "long double"}
    for name, target in re.findall(rf"\busing\s+({_NAME})\s*=\s*([^;]+);", source):
        if _normalize(target) in result:
            result.add(name)
    for target, name in re.findall(rf"\btypedef\s+([^;]+?)\s+({_NAME})\s*;", source):
        if _normalize(target) in result:
            result.add(name)
    return result


def _stable_zero_bound(
    source: str,
    statements: list[str],
    induction_bound: tuple[str, str] | None,
    value_types: dict[str, str],
    source_context: str,
) -> bool:
    if induction_bound is None:
        return False
    _, bound = induction_bound
    if re.search(rf"&\s*{re.escape(bound)}\b", source):
        return False
    if re.search(rf"\b{re.escape(bound)}\s*(?:\+=|-=|\*=|/=|=|\+\+|--)", source):
        return False
    floating = _floating_aliases(source_context)
    for statement in statements:
        access = _ACCESS.search(_assignment(statement)[0])
        if access is None or value_types.get(access[1]) not in floating:
            # An integral or unknown store may legally overlap the integer bound.
            return False
    return True


def _context_position(
    context: str, function_text: str, relative_position: int
) -> int | None:
    if context.count(function_text) != 1:
        return None
    return context.index(function_text) + relative_position


def _macro_bound(
    header: str,
    original: str,
    candidate: str,
    *,
    original_position: int | None,
    candidate_positions: list[int | None],
    build_context: dict | None,
) -> dict | None:
    """Evaluate the active macro at the original loop and every candidate pass."""
    match = re.search(rf"<\s*({_NAME})\s*;", header)
    if match is None:
        return None
    name = match[1]
    positions_valid = original_position is not None and all(
        position is not None for position in candidate_positions
    )
    if not positions_valid:
        return {
            "macro": name,
            "original_replacement": None,
            "candidate_replacement": None,
            "candidate_replacements": [],
            "identical": False,
            "literal_trip_count": None,
            "reason": "effective_loop_bound_not_proven",
            "position_error": "exact_loop_source_position_unavailable",
        }
    original_evaluation = evaluate_object_macro(
        original, name, original_position, build_context
    )
    candidate_evaluations = [
        evaluate_object_macro(candidate, name, position, build_context)
        for position in candidate_positions
    ]
    evaluations = [original_evaluation, *candidate_evaluations]
    candidate_values = [item["replacement"] for item in candidate_evaluations]
    original_value = original_evaluation["replacement"]
    candidate_value = (
        candidate_values[0]
        if candidate_values
        and candidate_values[0] is not None
        and all(value == candidate_values[0] for value in candidate_values)
        else None
    )
    identical = original_value is not None and all(
        value == original_value for value in candidate_values
    )
    literal = original_evaluation["literal_trip_count"]
    literal_trip_count = (
        literal
        if identical
        and literal is not None
        and all(item["reliable"] for item in evaluations)
        and all(item["literal_trip_count"] == literal for item in evaluations)
        else None
    )
    issues = [issue for item in evaluations for issue in item["issues"]]
    context_reason = any(
        issue.startswith(("missing_header:", "invalid_header:")) for issue in issues
    )
    context_required = False
    if build_context is not None:
        without_context = [
            evaluate_object_macro(original, name, original_position),
            *[
                evaluate_object_macro(candidate, name, position)
                for position in candidate_positions
            ],
        ]
        context_required = any(
            (actual["replacement"], actual["literal_trip_count"], actual["reliable"])
            != (plain["replacement"], plain["literal_trip_count"], plain["reliable"])
            for actual, plain in zip(evaluations, without_context, strict=True)
        )
    return {
        "macro": name,
        "original_replacement": original_value,
        "candidate_replacement": candidate_value,
        "candidate_replacements": candidate_values,
        "identical": identical,
        "literal_trip_count": literal_trip_count,
        "reason": (
            "effective_loop_bound_literal_proven"
            if literal_trip_count is not None
            else "effective_loop_bound_context_unavailable"
            if context_reason
            else "effective_loop_bound_not_proven"
        ),
        "original_evaluation": original_evaluation,
        "candidate_evaluations": candidate_evaluations,
        "build_context_sha256": context_digest(build_context),
        "build_context_required": context_required,
    }


def _disjoint_reduction_proof(
    statements: list[str],
    groups: list[list[int]],
    source: str,
    source_context: str,
    contract: dict | None,
    effective_bound: dict | None,
) -> dict | None:
    if groups != [[0, 2], [1, 3]] or len(statements) != 4 or not contract:
        return None
    if contract.get("kind") != "pairwise_disjoint_array_reduction_fission":
        return None
    if contract.get("exact_fp") is not True or contract.get("fp_contract") != "off":
        return None
    compact = [_normalize_index(statement) for statement in statements]
    assignment = re.fullmatch(
        rf"({_NAME})\[({_NAME})\]=({_NAME})\[\2\]\+({_NAME})\[\2\];",
        compact[0],
    )
    second = re.fullmatch(
        rf"({_NAME})\[({_NAME})\]=({_NAME})\[\2\]\+({_NAME})\[\2\];",
        compact[2],
    )
    if assignment is None or second is None:
        return None
    a, induction, c, d = assignment.groups()
    b, second_induction, second_c, e = second.groups()
    if induction != second_induction or c != second_c:
        return None
    if compact[1] != f"{_normalize_index('sum')}+={a}[{induction}];":
        # Accept a named local scalar, but not a disguised memory operation.
        reduction = re.fullmatch(rf"({_NAME})\+={a}\[{induction}];", compact[1])
        if reduction is None:
            return None
        scalar = reduction[1]
    else:
        scalar = "sum"
    if compact[3] != f"{scalar}+={b}[{induction}];":
        return None
    arrays = [a, b, c, d, e]
    if len(set(arrays)) != 5 or set(contract.get("arrays", [])) != set(arrays):
        return None
    header_match = re.search(
        rf"for\s*\(\s*int\s+{induction}\s*=\s*0\s*;\s*"
        rf"{induction}\s*<\s*LEN_1D\s*;\s*{induction}\s*\+\+\s*\)",
        source,
    )
    bound = effective_bound
    if header_match is None or bound is None or bound["literal_trip_count"] != 32000:
        return None
    prefix = source[: source.find("for")]
    if not re.search(
        rf"\b(?:float|double|real_t)\s+{scalar}\s*;\s*"
        rf"{scalar}\s*=\s*(?:0\.?|0\.0+)[fFlL]?\s*;",
        prefix,
    ):
        return None
    if re.search(rf"&\s*{scalar}\b|\bvolatile\b", source):
        return None
    if (
        scalar == "sum"
        and "using real_t = float;" not in source_context
        and not re.search(r"\b(?:float|double)\s+sum\s*;", prefix)
    ):
        return None
    return {
        "kind": "pairwise_disjoint_array_reduction_fission",
        "arrays": arrays,
        "scalar": scalar,
        "induction": induction,
        "trip_count": 32000,
        "exact_fp": True,
        "fp_contract": "off",
        "precondition": "all five arrays are pairwise disjoint for 32000 elements",
        "reduction_order": "a[0],b[0],a[1],b[1],...,a[31999],b[31999]",
    }


def analyze_source_fission(
    original: FunctionIR,
    candidate: FunctionIR,
    *,
    source_context: str = "",
    candidate_source_context: str = "",
    contract: dict | None = None,
    disabled_rules: frozenset[str] | None = None,
    build_context: dict | None = None,
) -> dict:
    """Recognize exact statement fission and return a bounded semantic decision."""
    disabled = disabled_rules or frozenset()
    matched = _match_fission(original, candidate)
    if matched is None:
        return {"recognized": False, "status": "unknown"}
    record, statements, target_groups = matched
    record["recognized"] = True
    macro_bound = _macro_bound(
        record["loop_header"],
        source_context,
        candidate_source_context,
        original_position=_context_position(
            source_context, original.source_text, record["original_loop_start"]
        ),
        candidate_positions=[
            _context_position(candidate_source_context, candidate.source_text, position)
            for position in record["candidate_loop_starts"]
        ],
        build_context=build_context,
    )
    if macro_bound is not None:
        record["effective_loop_bound"] = macro_bound
        macro_evidence = (
            macro_bound.get("original_replacement") is not None
            or any(
                value is not None
                for value in macro_bound.get("candidate_replacements", [])
            )
            or any(
                evaluation.get("issues") != ["macro_not_defined"]
                for evaluation in [
                    macro_bound.get("original_evaluation", {}),
                    *macro_bound.get("candidate_evaluations", []),
                ]
            )
        )
        if macro_evidence and (
            not macro_bound["identical"] or macro_bound["literal_trip_count"] is None
        ):
            record.update(
                status="unknown",
                reason=macro_bound["reason"],
                checks=[
                    "The active macro replacement must be identical at every pass "
                    "in both translation units.",
                    "The bounded proof requires one literal integer trip-count macro.",
                ],
            )
            return record
    prefix_count = len(record["cloned_prefix_statements"])
    arithmetic_types = _arithmetic_types(source_context)
    induction_bound = _stable_induction(record["loop_header"], original.source_text)
    induction = induction_bound[0] if induction_bound else None
    value_types = {}
    for type_name, name in original.signature.pointers:
        normalized = _normalize(type_name).removeprefix("const ")
        if normalized in arithmetic_types:
            value_types[name] = normalized
    if (
        "zero_store" not in disabled
        and prefix_count == 0
        and statements
        and all(
            _zero_store(statement, arithmetic_types, value_types, induction)
            for statement in statements
        )
        and _stable_zero_bound(
            original.source_text,
            statements,
            induction_bound,
            value_types,
            source_context,
        )
        and not re.search(r"\bvolatile\b", original.source_text + candidate.source_text)
    ):
        record.update(
            status="verified",
            reason="zero_store_fission_preserves_final_state",
            checks=[
                "Complete non-loop prefix and suffix tokens are unchanged.",
                "Every loop statement occurs exactly once across identical domains.",
                "Every moved statement is an unconditional nonvolatile pure zero store.",
                "All passes are standalone statements in the same function-body scope.",
                "No stored type can overlap the by-value integer trip-count bound.",
                "All target cells are zero after every pass, including under "
                "data aliasing.",
            ],
        )
        return record

    integer_reduction = (
        analyze_integer_scalar_fission(
            statements=statements,
            groups=record["groups"],
            loop_header=record["loop_header"],
            function_source=original.source_text,
            source_context=source_context,
            loop_start=record["original_loop_start"],
            loop_end=record["original_loop_end"],
            parameter_types=value_types,
        )
        if prefix_count == 0 and "integer_scalar_reduction" not in disabled
        else None
    )
    if integer_reduction is not None:
        record.update(integer_reduction)
        return record

    reduction_proof = (
        _disjoint_reduction_proof(
            statements,
            record["groups"],
            original.source_text,
            source_context,
            contract,
            macro_bound,
        )
        if prefix_count == 0 and "reduction_order" not in disabled
        else None
    )
    if reduction_proof is not None:
        record.update(
            status="verified",
            reason="disjoint_coupled_reduction_fission_preserves_order",
            checks=[
                "The exact four-statement schedule is partitioned as [[0,2],[1,3]].",
                "All array writes precede both reduction passes under disjoint storage.",
                "The two FP reduction operations retain a[i],b[i] order per iteration.",
                "The local reduction scalar starts at zero and does not escape by address.",
                "The 32000-iteration domain and exact-FP/no-FMA contract are explicit.",
            ],
            contract=reduction_proof,
        )
        return record

    pointers = _pointer_map(original.source_text)
    original_events, effects = _events(statements, [], 0, pointers)
    candidate_events, _ = _events(statements, record["groups"], prefix_count, pointers)
    counterexample = (
        _alias_counterexample(
            original_events,
            candidate_events,
            effects,
            _parameters(original.source_text),
            _restricted_roots(original.source_text),
            original.source_text,
        )
        if "alias_counterexample" not in disabled
        else None
    )
    if counterexample is not None:
        record.update(
            status="rejected",
            reason="alias_sensitive_read_write_order_changed",
            counterexample=counterexample,
        )
        return record
    counterexample = (
        _scalar_counterexample(statements, record["groups"], effects, original.source_text)
        if "scalar_recurrence" not in disabled
        else None
    )
    if counterexample is not None:
        record.update(
            status="rejected",
            reason="loop_carried_scalar_update_separated",
            counterexample=counterexample,
        )
        return record
    record.update(
        status="unknown",
        reason="recognized_fission_requires_general_fp_proof",
        candidate_statement_counts=[len(group) for group in target_groups],
    )
    return record
