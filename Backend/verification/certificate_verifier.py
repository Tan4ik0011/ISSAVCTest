"""Independent semantic replay for bounded ISAC fission certificates.

This module intentionally does not import the producer, AST extractor, FP audit,
or source_fission policy.  It uses a small separate scanner and supports only
six replay rules.  Other certificates can pass integrity checks but their
semantic verdict remains ``unknown``.  SHA-256 is integrity, not correctness.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from .integer_reduction_replay import replay_integer_scalar_reduction
from .macro_replay import context_digest, replay_reduction_bound

SCHEMA = "isac.fission-certificate.v3"
POLICY = "fission_expression_certificate_v3"
_NAME = r"[A-Za-z_]\w*"
_ZERO = r"(?:0(?:\.0*)?|\.0+)[fFlL]?"
_NUMBER = r"[+-]?(?:(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)[fFlL]?"
_INTEGRAL = r"(?:int|long|longlong|short|unsigned|unsignedint|unsignedlong)"


@dataclass(frozen=True)
class _Loop:
    start: int
    end: int
    header: str
    statements: tuple[str, ...]
    unconditional: bool


def _canonical(value: dict) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _clean(text: str) -> str:
    """Remove comments while retaining byte positions and line structure."""
    pattern = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', re.S)

    def replace(match):
        token = match.group(0)
        if token.startswith(("/", '"', "'")) and not token.startswith(("//", "/*")):
            return token
        return "".join("\n" if char == "\n" else " " for char in token)

    return pattern.sub(replace, text)


def _flat(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _statements(body: str) -> tuple[str, ...]:
    result = []
    start = 0
    depth = 0
    for index, char in enumerate(body):
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == ";" and depth == 0:
            result.append(body[start : index + 1])
            start = index + 1
    if _flat(body[start:]):
        raise ValueError("non-statement loop content")
    return tuple(result)


def _unconditional_context(text: str, start: int) -> bool:
    prefix = "\n".join(
        line
        for line in text[:start].splitlines()
        if not line.lstrip().startswith("#")
    )
    strings = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'')
    code = strings.sub(lambda match: " " * len(match.group(0)), prefix)
    depth = code.count("{") - code.count("}")
    previous = next((char for char in reversed(code) if not char.isspace()), "")
    return depth == 1 and previous in {"", "{", "}", ";"}


def _loops(text: str) -> list[_Loop]:
    clean = _clean(text)
    result = []
    for match in re.finditer(r"\bfor\s*\(", clean):
        cursor = match.end()
        depth = 1
        while cursor < len(clean) and depth:
            depth += (clean[cursor] == "(") - (clean[cursor] == ")")
            cursor += 1
        if depth:
            continue
        opening = cursor
        while opening < len(clean) and clean[opening].isspace():
            opening += 1
        if opening >= len(clean) or clean[opening] != "{":
            continue
        cursor = opening + 1
        depth = 1
        while cursor < len(clean) and depth:
            depth += (clean[cursor] == "{") - (clean[cursor] == "}")
            cursor += 1
        if depth:
            continue
        try:
            statements = _statements(clean[opening + 1 : cursor - 1])
        except ValueError:
            continue
        result.append(
            _Loop(
                match.start(),
                cursor,
                _flat(clean[match.start() : opening]),
                statements,
                _unconditional_context(clean, match.start()),
            )
        )
    return result


def _fission(original: str, candidate: str) -> tuple[_Loop, list[_Loop], list[str]] | None:
    """Recognize complete contiguous fission independently of the producer."""
    left = _clean(original)
    right = _clean(candidate)
    original_loops = _loops(left)
    candidate_loops = _loops(right)
    matches = []
    for source in original_loops:
        if not source.unconditional:
            continue
        targets = [
            (index, loop)
            for index, loop in enumerate(candidate_loops)
            if loop.header == source.header
        ]
        for position, _ in targets:
            for count in range(2, len(candidate_loops) - position + 1):
                group = candidate_loops[position : position + count]
                if any(loop.header != source.header for loop in group):
                    continue
                if any(not loop.unconditional for loop in group):
                    continue
                if any(
                    _flat(
                        "\n".join(
                            line
                            for line in right[a.end : b.start].splitlines()
                            if not line.lstrip().startswith("#")
                        )
                    )
                    for a, b in zip(group, group[1:], strict=False)
                ):
                    continue
                if _flat(left[: source.start]) != _flat(right[: group[0].start]):
                    continue
                if _flat(left[source.end :]) != _flat(right[group[-1].end :]):
                    continue
                consumed = [
                    _flat(statement) for loop in group for statement in loop.statements
                ]
                expected = [_flat(statement) for statement in source.statements]
                if sorted(consumed) != sorted(expected) or len(set(expected)) != len(
                    expected
                ):
                    continue
                matches.append((source, group, consumed))
    return matches[0] if len(matches) == 1 else None


def _arithmetic_destinations(source: str) -> set[str]:
    prefix = source[: source.find("{")]
    result = set()
    for match in re.finditer(
        rf"\b(?:const\s+)?(?:float|double|int|long|short|char|bool|Real_t)\s*"
        rf"(?:__restrict(?:__)?\s*)?\*\s*(?:__restrict(?:__)?\s*)?({_NAME})",
        prefix,
    ):
        result.add(match[1])
    return result


def _stable_induction(source: _Loop, original: str) -> tuple[str, str] | None:
    match = re.fullmatch(
        rf"for\({_INTEGRAL}({_NAME})=0;\1<({_NAME});"
        rf"(?:\+\+\1|\1\+\+|\1\+=1)\)",
        source.header,
    )
    if match is None:
        return None
    induction, bound = match.groups()
    prefix = original[: original.find("{")]
    if not any(
        re.fullmatch(rf"{_INTEGRAL}{re.escape(bound)}\)?", _flat(parameter))
        for parameter in prefix.split(",")
    ):
        return None
    return induction, bound


def _pure_index(index: str, induction: str) -> bool:
    if "++" in index or "--" in index:
        return False
    integer = r"(?:0|[1-9]\d*)(?:[uU]|[lL]|[uU][lL]|[lL][uU])?"
    if not re.fullmatch(rf"(?:{re.escape(induction)}|{integer}|[()+*\-])+", index):
        return False
    identifiers = re.findall(_NAME, re.sub(integer, "", index))
    if any(name != induction for name in identifiers):
        return False
    depth = 0
    for char in index:
        depth += (char == "(") - (char == ")")
        if depth < 0:
            return False
    return depth == 0


def _zero_statement(statement: str, destinations: set[str], induction: str | None) -> bool:
    compact = _flat(statement)
    match = re.fullmatch(rf"({_NAME})\[([^\[\]]+)\]=(.+);", compact)
    if not match or match[1] not in destinations:
        return False
    root, index, value = match.groups()
    if induction is None or not _pure_index(index, induction):
        return False
    return bool(
        re.fullmatch(_ZERO, value)
        or re.fullmatch(
            rf"(?:float|double|int|long|short|char|bool|Real_t)\(({_ZERO})\)", value
        )
    )


def _owners(groups: list[_Loop], source: _Loop) -> dict[int, int]:
    result = {}
    for pass_index, loop in enumerate(groups):
        for statement in loop.statements:
            flat = _flat(statement)
            for source_index, source_statement in enumerate(source.statements):
                if flat == _flat(source_statement):
                    result[source_index] = pass_index
    return result


def _restricted(source: str, root: str) -> bool:
    prefix = source[: source.find("{")]
    for parameter in prefix.split(","):
        if re.search(rf"\b{re.escape(root)}\b", parameter) and "restrict" in parameter:
            return True
    return False


def _destination_types(source: str) -> dict[str, str]:
    prefix = source[: source.find("{")]
    result = {}
    for match in re.finditer(
        rf"\b(?:const\s+)?(float|double|int|long|short|char|bool|Real_t)\s*"
        rf"(?:__restrict(?:__)?\s*)?\*\s*(?:__restrict(?:__)?\s*)?({_NAME})",
        prefix,
    ):
        result[match[2]] = match[1]
    return result


def _floating_aliases(source: str) -> set[str]:
    result = {"float", "double"}
    for name, target in re.findall(rf"\busing\s+({_NAME})\s*=\s*([^;]+);", source):
        if _flat(target) in result:
            result.add(name)
    for target, name in re.findall(rf"\btypedef\s+([^;]+?)\s+({_NAME})\s*;", source):
        if _flat(target) in result:
            result.add(name)
    return result


def _replay_zero(source: _Loop, original: str) -> bool:
    if "volatile" in original:
        return False
    destinations = _arithmetic_destinations(original)
    induction_bound = _stable_induction(source, original)
    if induction_bound is None:
        return False
    induction, bound = induction_bound
    if re.search(rf"&\s*{re.escape(bound)}\b", original):
        return False
    if re.search(rf"\b{re.escape(bound)}\s*(?:\+=|-=|\*=|/=|=|\+\+|--)", original):
        return False
    types = _destination_types(original)
    floating = _floating_aliases(original)
    for statement in source.statements:
        match = re.fullmatch(rf"({_NAME})\[[^\[\]]+\]=.+;", _flat(statement))
        if match is None or types.get(match[1]) not in floating:
            return False
    return bool(source.statements) and all(
        _zero_statement(statement, destinations, induction)
        for statement in source.statements
    )


def _replay_alias(
    certificate: dict, source: _Loop, groups: list[_Loop], original: str
) -> bool:
    evidence = certificate.get("source_schedule", {}).get("counterexample", {})
    try:
        read = int(evidence["read_statement"])
        write = int(evidence["write_statement"])
        read_root = evidence["read_root"]
        write_root = evidence["write_root"]
        index = evidence["index"]
    except (KeyError, TypeError, ValueError):
        return False
    if read == write or read >= len(source.statements) or write >= len(source.statements):
        return False
    if len(source.statements) != 2:
        return False
    if re.search(r"\b(?:return|throw|goto)\b", original[: source.start]):
        return False
    read_statement = _flat(source.statements[read])
    write_statement = _flat(source.statements[write])
    if "=" not in read_statement or "=" not in write_statement:
        return False
    read_text = read_statement.split("=", 1)[-1].removesuffix(";")
    write_rhs = write_statement.split("=", 1)[-1].removesuffix(";")
    if not re.fullmatch(_NUMBER, write_rhs):
        return False
    cell = f"{read_root}[{_flat(index)}]"
    if not re.fullmatch(
        rf"(?:{re.escape(cell)}|{re.escape(cell)}\+{_NUMBER}"
        rf"|{_NUMBER}\+{re.escape(cell)})",
        read_text,
    ):
        return False
    write_text = write_statement.split("=", 1)[0]
    if f"{read_root}[{_flat(index)}]" not in read_text:
        return False
    if f"{write_root}[{_flat(index)}]" not in write_text:
        return False
    if read_root == write_root:
        pass
    elif _restricted(original, read_root) or _restricted(original, write_root):
        return False
    witness = _alias_witness(read_statement, write_statement, read_root, write_root, index)
    if witness is None or evidence.get("input") != witness["input"]:
        return False
    if evidence.get("observed_difference") != witness["observed_difference"]:
        return False
    owners = _owners(groups, source)
    before = read < write
    after = (
        owners.get(read, -1) < owners.get(write, -1)
        if owners.get(read) != owners.get(write)
        else before
    )
    return before != after


def _alias_witness(
    read_statement: str, write_statement: str, read_root: str, write_root: str, index: str
) -> dict | None:
    read_match = re.fullmatch(rf"({_NAME})\[[^\[\]]+\]=(.+);", read_statement)
    write_match = re.fullmatch(rf"({_NAME})\[[^\[\]]+\]=({_NUMBER});", write_statement)
    if read_match is None or write_match is None:
        return None
    destination_root = read_match[1]
    written = float(write_match[2])
    cell = f"{read_root}[{_flat(index)}]"
    rhs = read_match[2]
    offset = 0.0
    if rhs != cell:
        match = re.fullmatch(
            rf"(?:{re.escape(cell)}\+({_NUMBER})|({_NUMBER})\+{re.escape(cell)})", rhs
        )
        if match is None:
            return None
        offset = float(match[1] or match[2])
    initial = 7.0 if written == 5.0 else 5.0
    if destination_root in {read_root, write_root}:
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
            "alias": f"{read_root} == {write_root}",
            "initial_aliased_cell": initial,
            "other_arrays": "disjoint and zero-initialized",
        },
        "observed_difference": {
            "root": destination_root,
            "index": _flat(index),
            "original": original_value,
            "candidate": candidate_value,
        },
    }


def _integer_update(
    original: str, scalar: str, operator: str, rhs: str
) -> tuple[int, int] | None:
    prefix = original[: original.find("for")]
    declarations = re.findall(rf"\bint\s+{re.escape(scalar)}\s*=\s*([+-]?\d+)\s*;", prefix)
    assignments = re.findall(
        rf"(?:\bint\s+)?\b{re.escape(scalar)}\s*=\s*([+-]?\d+)\s*;", prefix
    )
    writes = re.findall(
        rf"(?:\bint\s+)?\b{re.escape(scalar)}\s*(?:\+=|-=|\*=|/=|=)", prefix
    )
    if (
        len(declarations) != 1
        or not assignments
        or len(writes) != len(assignments)
        or not re.fullmatch(r"[+-]?\d+", rhs)
    ):
        return None
    initial = int(assignments[-1])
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
        magnitude = abs(initial) // abs(operand)
        result = magnitude if (initial >= 0) == (operand >= 0) else -magnitude
    else:
        return None
    if not -(2**31) <= result < 2**31:
        return None
    return initial, result


def _visible_scalar_read(statement: str, scalar: str) -> bool:
    compact = _flat(statement)
    if "=" not in compact or "[" not in compact.split("=", 1)[0]:
        return False
    left, right = compact.split("=", 1)
    right = right.removesuffix(";")
    return left.endswith(f"[{scalar}]") or f"[{scalar}]" in right or right == scalar


def _replay_recurrence(
    certificate: dict, source: _Loop, groups: list[_Loop], original: str
) -> bool:
    evidence = certificate.get("source_schedule", {}).get("counterexample", {})
    try:
        reader = int(evidence["reader_statement"])
        update = int(evidence["update_statement"])
        scalar = evidence["scalar"]
    except (KeyError, TypeError, ValueError):
        return False
    if len(source.statements) != 2:
        return False
    prefix = original[: source.start]
    if re.search(r"\b(?:return|throw|goto|break|continue)\b", prefix):
        return False
    bound_match = re.search(rf"<({_NAME})(?:\+\+|\+=1)", source.header)
    if bound_match is None:
        # Split the condition from the increment explicitly in the compact grammar.
        bound_match = re.search(rf"<({_NAME});", source.header)
    if bound_match is None:
        return False
    bound = bound_match[1]
    if re.search(rf"\b{re.escape(bound)}\s*(?:\+=|-=|\*=|/=|=)", prefix):
        return False
    expected_input = {
        bound: 2,
        "arrays": ("disjoint; source cells contain distinct sentinels 11 and 22"),
    }
    if evidence.get("input") != expected_input:
        return False
    if reader >= update or update >= len(source.statements):
        return False
    if not _visible_scalar_read(source.statements[reader], scalar):
        return False
    match = re.match(
        rf"^\s*{re.escape(scalar)}\s*(\+=|-=|\*=|/=)\s*([+-]?\d+)\s*;",
        source.statements[update],
    )
    if match is None:
        return False
    evaluated = _integer_update(original, scalar, match[1], match[2])
    if evaluated is None or evaluated[0] == evaluated[1]:
        return False
    observed = evidence.get("observed_difference", {})
    if (
        observed.get("reader_statement") != reader
        or observed.get("initial_scalar") != evaluated[0]
        or observed.get("updated_scalar") != evaluated[1]
        or observed.get("sentinels") != [11, 22]
    ):
        return False
    owners = _owners(groups, source)
    return owners.get(reader) != owners.get(update)


def _replay_disjoint_reduction(
    certificate: dict,
    source: _Loop,
    groups: list[_Loop],
    original: str,
    candidate: str,
    build_context: dict | None,
) -> tuple[bool, dict]:
    """Independently replay the four-statement disjoint coupled-reduction lemma."""
    bound = replay_reduction_bound(
        original,
        candidate,
        source.start,
        [loop.start for loop in groups],
        "LEN_1D",
        build_context,
    )
    if bound["literal_trip_count"] != 32000:
        return False, bound
    if len(source.statements) != 4 or _owners(groups, source) != {0: 0, 1: 1, 2: 0, 3: 1}:
        return False, bound
    compact = [_flat(statement) for statement in source.statements]
    first = re.fullmatch(
        rf"({_NAME})\[({_NAME})\]=({_NAME})\[\2\]\+({_NAME})\[\2\];",
        compact[0],
    )
    second = re.fullmatch(
        rf"({_NAME})\[({_NAME})\]=({_NAME})\[\2\]\+({_NAME})\[\2\];",
        compact[2],
    )
    if first is None or second is None:
        return False, bound
    a, induction, c, d = first.groups()
    b, second_induction, second_c, e = second.groups()
    if induction != second_induction or c != second_c:
        return False, bound
    reduction = re.fullmatch(rf"({_NAME})\+={a}\[{induction}\];", compact[1])
    if reduction is None:
        return False, bound
    scalar = reduction[1]
    if compact[3] != f"{scalar}+={b}[{induction}];":
        return False, bound
    arrays = [a, b, c, d, e]
    if len(set(arrays)) != 5:
        return False, bound
    if source.header != f"for(int{induction}=0;{induction}<LEN_1D;{induction}++)":
        return False, bound
    prefix = original[: source.start]
    if not re.search(
        rf"\b(?:float|double|real_t)\s+{scalar}\s*;\s*"
        rf"{scalar}\s*=\s*(?:0\.?|0\.0+)[fFlL]?\s*;",
        prefix,
    ):
        return False, bound
    if "real_t" in prefix and "using real_t = float;" not in original:
        return False, bound
    if re.search(rf"&\s*{scalar}\b|\bvolatile\b", original):
        return False, bound
    expected = {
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
    return certificate.get("source_schedule", {}).get("contract") == expected, bound


def verify_certificate(
    certificate: dict,
    original: str,
    candidate: str,
    *,
    build_context: dict | None = None,
) -> dict:
    """Validate envelope and independently replay a bounded semantic decision."""
    errors = []
    if (
        certificate.get("certificate_schema") != SCHEMA
        or certificate.get("policy") != POLICY
    ):
        errors.append("schema_or_policy_mismatch")
    if certificate.get("source_sha256") != _digest(original):
        errors.append("source_hash_mismatch")
    if certificate.get("candidate_sha256") != _digest(candidate):
        errors.append("candidate_hash_mismatch")
    payload = {key: value for key, value in certificate.items() if key != "evidence_sha256"}
    if certificate.get("evidence_sha256") != _digest(_canonical(payload)):
        errors.append("evidence_hash_mismatch")
    if certificate.get("formal_proof") is not False:
        errors.append("unsupported_formal_proof_claim")

    claimed = certificate.get("status")
    reason = certificate.get("reason")
    replayed = False
    replay = "unknown"
    replay_reason = None
    bound_metadata = certificate.get("source_schedule", {}).get(
        "effective_loop_bound", {}
    )
    expected_context = bound_metadata.get("build_context_sha256")
    actual_context = context_digest(build_context)
    if (
        claimed in {"verified", "rejected"}
        and bound_metadata.get("build_context_required")
        and build_context is None
    ):
        errors.append("effective_loop_bound_context_unavailable")
    elif (
        claimed in {"verified", "rejected"}
        and expected_context is not None
        and expected_context != actual_context
    ):
        errors.append("effective_loop_bound_context_mismatch")
    if (
        not errors
        and claimed in {"verified", "rejected"}
        and reason
        in {
            "zero_store_fission_preserves_final_state",
            "alias_sensitive_read_write_order_changed",
            "loop_carried_scalar_update_separated",
            "disjoint_coupled_reduction_fission_preserves_order",
            "independent_integer_scalar_reduction_fission_preserves_order",
            "shared_scalar_noncommutative_updates_separated",
        }
    ):
        matched = _fission(original, candidate)
        if matched is None:
            errors.append("independent_fission_not_recognized")
        else:
            source, groups, _ = matched
            if reason in {
                "independent_integer_scalar_reduction_fission_preserves_order",
                "shared_scalar_noncommutative_updates_separated",
            }:
                decision = replay_integer_scalar_reduction(
                    certificate, source, groups, original
                )
            elif reason == "zero_store_fission_preserves_final_state":
                decision = "verified" if _replay_zero(source, original) else "unknown"
            elif reason == "alias_sensitive_read_write_order_changed":
                decision = (
                    "rejected"
                    if _replay_alias(certificate, source, groups, original)
                    else "unknown"
                )
            elif reason == "loop_carried_scalar_update_separated":
                decision = (
                    "rejected"
                    if _replay_recurrence(certificate, source, groups, original)
                    else "unknown"
                )
            else:
                proved, bound_replay = _replay_disjoint_reduction(
                    certificate, source, groups, original, candidate, build_context
                )
                decision = "verified" if proved else "unknown"
                replay_reason = bound_replay.get("reason")
            replayed = True
            replay = decision
            if decision != claimed:
                errors.append("semantic_replay_disagrees")
    return {
        "valid": not errors,
        "status": replay if not errors else "unknown",
        "replayed": replayed,
        "independent_policy": "isac-independent-bounded-replay-v3",
        "errors": errors,
        "replay_reason": replay_reason or next(
            (
                error
                for error in errors
                if error.startswith("effective_loop_bound_context_")
            ),
            reason
            if reason
            in {
                "effective_loop_bound_not_proven",
                "effective_loop_bound_context_unavailable",
            }
            else None,
        ),
        "scope": (
            "Integrity plus constructive replay of six bounded source rules; "
            "other semantics and unproved witnesses remain unknown"
        ),
    }
