"""CFG-bound LLVM loop-versioning evidence.

The recognizer intentionally handles a small, explicit Clang IR shape.  It does
not search free-form text for SIMD markers: pointer comparisons must feed a
conditional branch whose successors reach the attributed vector and scalar
loops in the same function.  Alias-scope and loop metadata are resolved through
actual metadata references, never comments.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_SSA = r"%[-.\w]+"
_FUNCTION = re.compile(r'^define\b.*?@("[^"]+"|[-.\w$]+)\(')
_LABEL = re.compile(r"^([-.\w$]+):")
_BRANCH = re.compile(
    rf"\bbr\s+i1\s+({_SSA}),\s*label\s+%([-.\w$]+),\s*"
    rf"label\s+%([-.\w$]+)"
)
_LOCATION = re.compile(r"^!(\d+) = (.*)$", re.M)
_DEBUG = re.compile(r"!dbg !(\d+)")
_LOOP = re.compile(r"!llvm\.loop !(\d+)")
_ALIAS = re.compile(r"!alias\.scope !(\d+)")
_POINTER_CHECK = re.compile(
    rf"({_SSA})\s*=\s*icmp\s+ult\s+(?:half|float|double|i\d+|ptr)\s*\*"
)


@dataclass(slots=True)
class _Block:
    label: str
    lines: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


@dataclass(slots=True)
class _Function:
    name: str
    blocks: dict[str, _Block]


def _functions(text: str) -> dict[str, _Function]:
    result: dict[str, _Function] = {}
    current: _Function | None = None
    block: _Block | None = None
    for raw in text.splitlines():
        definition = _FUNCTION.match(raw)
        if definition:
            name = definition[1].strip('"')
            current = _Function(name, {"0": _Block("0")})
            result[name] = current
            block = current.blocks["0"]
            continue
        if current is None:
            continue
        if raw.startswith("}"):
            current = None
            block = None
            continue
        label = _LABEL.match(raw)
        if label:
            block = current.blocks.setdefault(label[1], _Block(label[1]))
            continue
        if block is not None:
            block.lines.append(raw.partition(";")[0].strip())
    return result


def _reachable(blocks: dict[str, _Block], start: str, target: str) -> bool:
    pending = [start]
    seen: set[str] = set()
    while pending:
        label = pending.pop()
        if label == target:
            return True
        if label in seen or label not in blocks:
            continue
        seen.add(label)
        for line in blocks[label].lines:
            pending.extend(re.findall(r"label\s+%([-.\w$]+)", line))
    return False


def _definitions(function: _Function) -> dict[str, str]:
    result = {}
    for block in function.blocks.values():
        for line in block.lines:
            match = re.match(rf"\s*({_SSA})\s*=", line)
            if match:
                result[match[1]] = line
    return result


def _pointer_dependencies(condition: str, definitions: dict[str, str]) -> set[str]:
    pending = [condition]
    seen: set[str] = set()
    checks: set[str] = set()
    while pending:
        value = pending.pop()
        if value in seen:
            continue
        seen.add(value)
        line = definitions.get(value, "")
        check = _POINTER_CHECK.search(line)
        if check:
            checks.add(check[1])
        pending.extend(re.findall(_SSA, line))
    return checks


def _loop_lines(block: _Block, records: dict[str, str]) -> set[int]:
    result: set[int] = set()
    for line in block.lines:
        for loop_id in _LOOP.findall(line):
            record = records.get(loop_id, "")
            for metadata_id in re.findall(r"!(\d+)", record):
                location = records.get(metadata_id, "")
                if "DILocation" not in location:
                    continue
                line_match = re.search(r"\bline: (\d+)", location)
                if line_match:
                    result.add(int(line_match[1]))
    return result


def _vectorized_loop(block: _Block, records: dict[str, str]) -> bool:
    for line in block.lines:
        for loop_id in _LOOP.findall(line):
            pending = [loop_id]
            seen: set[str] = set()
            while pending:
                metadata_id = pending.pop()
                if metadata_id in seen:
                    continue
                seen.add(metadata_id)
                record = records.get(metadata_id, "")
                if '"llvm.loop.isvectorized", i32 1' in record:
                    return True
                pending.extend(re.findall(r"!(\d+)", record))
    return False


def _has_lver_domain(block: _Block, records: dict[str, str]) -> bool:
    for line in block.lines:
        for alias_id in _ALIAS.findall(line):
            pending = [alias_id]
            seen: set[str] = set()
            while pending:
                metadata_id = pending.pop()
                if metadata_id in seen:
                    continue
                seen.add(metadata_id)
                record = records.get(metadata_id, "")
                if '"LVerDomain"' in record:
                    return True
                pending.extend(re.findall(r"!(\d+)", record))
    return False


def _debug_lines(lines: list[str], records: dict[str, str]) -> set[int]:
    result = set()
    for line in lines:
        for debug_id in _DEBUG.findall(line):
            match = re.search(r"\bline: (\d+)", records.get(debug_id, ""))
            if match:
                result.add(int(match[1]))
    return result


def analyze_loop_versioning(
    llvm_ir: str,
    *,
    functions: set[str],
    vector_results: set[str],
    scalar_results: set[str],
) -> dict:
    """Return a constructive CFG witness or a fail-closed reason."""
    base = {
        "status": "unknown",
        "function": None,
        "conditional_branch": None,
        "pointer_checks": [],
        "vector_blocks": [],
        "scalar_blocks": [],
        "loop_debug_lines": [],
        "alias_domain": None,
    }
    if not functions or not vector_results or not scalar_results:
        return {**base, "reason": "attributed_ir_instructions_required"}
    records = dict(_LOCATION.findall(llvm_ir))
    candidates = []
    for name, function in _functions(llvm_ir).items():
        if name not in functions:
            continue
        vector_blocks = {
            label
            for label, block in function.blocks.items()
            if any(f"{result} =" in block.text for result in vector_results)
        }
        scalar_blocks = {
            label
            for label, block in function.blocks.items()
            if any(f"{result} =" in block.text for result in scalar_results)
        }
        if not vector_blocks or not scalar_blocks:
            continue
        definitions = _definitions(function)
        for label, block in function.blocks.items():
            for line in block.lines:
                branch = _BRANCH.search(line)
                if branch is None:
                    continue
                condition, left, right = branch.groups()
                checks = _pointer_dependencies(condition, definitions)
                if not checks:
                    continue
                for vector_label in vector_blocks:
                    for scalar_label in scalar_blocks:
                        paths = (
                            _reachable(function.blocks, left, vector_label)
                            and _reachable(function.blocks, right, scalar_label)
                        ) or (
                            _reachable(function.blocks, right, vector_label)
                            and _reachable(function.blocks, left, scalar_label)
                        )
                        if not paths:
                            continue
                        vector_block = function.blocks[vector_label]
                        scalar_block = function.blocks[scalar_label]
                        if not _vectorized_loop(vector_block, records):
                            continue
                        common_lines = _loop_lines(vector_block, records) & _loop_lines(
                            scalar_block, records
                        )
                        check_lines = _debug_lines(
                            [definitions[check] for check in checks], records
                        )
                        header_lines = common_lines & check_lines
                        if not header_lines:
                            continue
                        target_lines = _debug_lines(
                            vector_block.lines + scalar_block.lines, records
                        )
                        if not any(
                            header < target < max(common_lines)
                            for header in header_lines
                            for target in target_lines
                        ):
                            continue
                        if not _has_lver_domain(vector_block, records):
                            continue
                        candidates.append(
                            {
                                "status": "resolved",
                                "reason": "cfg_pointer_check_vector_and_scalar_loops",
                                "function": name,
                                "conditional_branch": {
                                    "block": label,
                                    "text": line,
                                    "successors": [left, right],
                                },
                                "pointer_checks": sorted(checks),
                                "vector_blocks": [vector_label],
                                "scalar_blocks": [scalar_label],
                                "loop_debug_lines": sorted(common_lines),
                                "alias_domain": "LVerDomain",
                            }
                        )
    if len(candidates) != 1:
        return {
            **base,
            "reason": "no_unique_cfg_loop_versioning_witness",
            "candidate_count": len(candidates),
        }
    return candidates[0]
