"""Conservative source -> LLVM IR -> machine provenance for loop expressions.

A result is resolved only when source-level Effect IR, optimized LLVM IR and
objdump's ELF addresses agree on the operation and its scalar/vector form.
Ambiguity, inlining and backend-only vectorization produce ``unknown`` rather
than a guessed attribution.  This module does not measure or claim speedup.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .effect_ir import ExpressionEffect, SourceSpan, build_effect_ir
from .loop_versioning import analyze_loop_versioning

_VECTOR_TYPE = re.compile(r"<(\d+) x (i\d+|half|float|double|ptr)>")
_SSA = r"%[-.\w]+"
_OPERATION = re.compile(rf"^\s*(?:({_SSA})\s*=\s*)?(?:(?:tail|musttail|notail)\s+)?(\w+)\s")
_FUNCTION = re.compile(r'^define\b.*?@("[^"]+"|[-.\w$]+)\(')
_DEBUG = re.compile(r"!dbg !(\d+)")
_LOCATION = re.compile(r"^!(\d+) = (.*)$", re.M)
_MACHINE = re.compile(r"^\s*([0-9a-f]+):\s+(?:[0-9a-f]{2}\s+)+\s*([a-z][a-z0-9.]*)\s*(.*)$")
_MACHINE_FUNCTION = re.compile(r"^([0-9a-f]+) <(.+)>:$")
_SOURCE_LOCATION = re.compile(r"^(.+?):(\d+)(?::(\d+))?(?:\s+\(discriminator\s+\d+\))?$")

_IR_FAMILIES = {
    "add": "add", "fadd": "add", "sub": "sub", "fsub": "sub",
    "mul": "mul", "fmul": "mul", "udiv": "div", "sdiv": "div", "fdiv": "div",
    "and": "and", "or": "or", "xor": "xor", "icmp": "cmp", "fcmp": "cmp",
    "select": "select",
}
_MACHINE_FAMILIES = {
    "add": "add", "padd": "add", "sub": "sub", "psub": "sub",
    "mul": "mul", "pmul": "mul", "div": "div", "and": "and", "pand": "and",
    "or": "or", "por": "or", "xor": "xor", "pxor": "xor",
    "cmp": "cmp", "pcmp": "cmp", "blend": "select",
}


@dataclass(frozen=True, slots=True)
class DebugLocation:
    file: str = ""
    line: int = 0
    column: int = 0
    inlined: bool = False


@dataclass(frozen=True, slots=True)
class IRInstruction:
    function: str
    result: str
    opcode: str
    family: str
    vector_width: int
    location: DebugLocation
    text: str


@dataclass(frozen=True, slots=True)
class MachineInstruction:
    function: str
    address: str
    mnemonic: str
    family: str
    vectorized: bool
    location: DebugLocation
    text: str


@dataclass(slots=True)
class ExpressionAttribution:
    expression_id: str
    semantic_key: str
    destination: str
    status: str = "unknown"
    vectorized: bool | None = None
    reason: str = ""
    source: SourceSpan | None = None
    ir_instructions: list[IRInstruction] = field(default_factory=list)
    machine_instructions: list[MachineInstruction] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _metadata_field(record: str, key: str) -> str:
    match = re.search(rf"\b{re.escape(key)}: !(\d+)\b", record)
    return match[1] if match else ""


def _debug_location(records: dict[str, str], location_id: str) -> DebugLocation:
    record = records.get(location_id, "")
    line = re.search(r"\bline: (\d+)", record)
    column = re.search(r"\bcolumn: (\d+)", record)
    scope = _metadata_field(record, "scope")
    seen = set()
    filename = ""
    while scope and scope not in seen:
        seen.add(scope)
        current = records.get(scope, "")
        found = re.search(r'!DIFile\(filename: "([^"]+)"', current)
        if found:
            filename = found[1]
            break
        scope = _metadata_field(current, "file") or _metadata_field(current, "scope")
    return DebugLocation(
        file=filename,
        line=int(line[1]) if line else 0,
        column=int(column[1]) if column else 0,
        inlined=bool(_metadata_field(record, "inlinedAt")),
    )


def parse_llvm_ir(text: str) -> list[IRInstruction]:
    """Parse arithmetic/select instructions with source metadata from textual IR."""
    records = dict(_LOCATION.findall(text))
    instructions = []
    function = ""
    for raw in text.splitlines():
        definition = _FUNCTION.match(raw)
        if definition:
            function = definition[1].strip('"')
            continue
        if raw.startswith("}"):
            function = ""
            continue
        if not function:
            continue
        instruction = raw.partition(";")[0].strip()
        operation = _OPERATION.match(instruction)
        if not operation:
            continue
        result, opcode = operation.groups()
        family = _IR_FAMILIES.get(opcode, "")
        if not family:
            continue
        debug = _DEBUG.search(raw)
        if not debug:
            continue
        vector = _VECTOR_TYPE.search(instruction)
        instructions.append(IRInstruction(
            function=function,
            result=result or "",
            opcode=opcode,
            family=family,
            vector_width=int(vector[1]) if vector else 1,
            location=_debug_location(records, debug[1]),
            text=instruction,
        ))
    return instructions


def _machine_family(mnemonic: str) -> str:
    normalized = mnemonic.removeprefix("v")
    for prefix, family in _MACHINE_FAMILIES.items():
        if normalized.startswith(prefix):
            return family
    return ""


def _machine_vectorized(mnemonic: str) -> bool | None:
    normalized = mnemonic.removeprefix("v")
    if normalized.endswith(("ss", "sd")):
        return False
    packed_float = bool(re.search(r"p[sd]\b", normalized))
    packed_integer = normalized.startswith("p") and normalized not in {"pop", "push"}
    if packed_float or packed_integer:
        return True
    if normalized.startswith(("add", "sub", "mul", "div", "and", "or", "xor", "cmp")):
        # Scalar x86 arithmetic can use XMM registers for one scalar lane.
        return False
    return None


def parse_objdump(text: str) -> list[MachineInstruction]:
    """Parse ``objdump -d -C -l`` output, retaining actual ELF addresses."""
    instructions = []
    function = ""
    location = DebugLocation()
    for raw in text.splitlines():
        header = _MACHINE_FUNCTION.match(raw)
        if header:
            function = header[2]
            location = DebugLocation()
            continue
        source = _SOURCE_LOCATION.match(raw.strip())
        if source and not _MACHINE.match(raw):
            location = DebugLocation(
                file=source[1], line=int(source[2]),
                column=int(source[3] or "0"),
            )
            continue
        match = _MACHINE.match(raw)
        if not match or not function:
            continue
        address, mnemonic, _operands = match.groups()
        family = _machine_family(mnemonic)
        vectorized = _machine_vectorized(mnemonic)
        if not family or vectorized is None or not location.line:
            continue
        instructions.append(MachineInstruction(
            function=function,
            address=f"0x{address}",
            mnemonic=mnemonic,
            family=family,
            vectorized=vectorized,
            location=location,
            text=raw.strip(),
        ))
    return instructions


def _function_matches(symbol: str, requested: str) -> bool:
    if not requested:
        return True
    plain = symbol.split("(", 1)[0].rsplit("::", 1)[-1].strip()
    # Clang keeps Itanium-mangled names in LLVM IR, while objdump -C prints
    # demangled symbols. Resolve the common source-name encoding without
    # accepting a merely similar suffix from another function.
    mangled = re.match(r"^_Z(\d+)", plain)
    if mangled:
        start = mangled.end()
        length = int(mangled[1])
        demangled = plain[start:start + length]
        if len(demangled) == length and re.fullmatch(r"[A-Za-z_]\w*", demangled):
            plain = demangled
    return symbol == requested or plain == requested


def _matching_effects(
    effects: list[ExpressionEffect], location: DebugLocation,
) -> list[ExpressionEffect]:
    exact = [
        effect for effect in effects
        if effect.span.contains(location.line, location.column)
    ]
    if exact or location.column:
        return exact
    return [effect for effect in effects if effect.span.line == location.line]


def _unknown(effect: ExpressionEffect, reason: str) -> ExpressionAttribution:
    return ExpressionAttribution(
        expression_id=effect.expression_id,
        semantic_key=effect.semantic_key,
        destination=effect.destination,
        reason=reason,
        source=effect.span,
    )


def attribute_expressions(
    effects: list[ExpressionEffect],
    llvm_ir: str,
    objdump: str,
    *,
    function: str = "",
) -> list[ExpressionAttribution]:
    """Resolve per-expression SIMD, abstaining on every ambiguous join."""
    ir_instructions = [
        item for item in parse_llvm_ir(llvm_ir)
        if _function_matches(item.function, function)
    ]
    machine_instructions = [
        item for item in parse_objdump(objdump)
        if _function_matches(item.function, function)
    ]
    results = {}
    for effect in effects:
        if not effect.operations:
            results[effect.expression_id] = _unknown(effect, "non_arithmetic_expression")
            continue
        ir_matches = [
            item for item in ir_instructions
            if item.family in effect.operations
            and _matching_effects([effect], item.location)
        ]
        machine_matches = [
            item for item in machine_instructions
            if item.family in effect.operations
            and _matching_effects([effect], item.location)
        ]
        # A line/column shared by two expressions is not evidence for either.
        ambiguous_ir = any(
            len(_matching_effects(effects, item.location)) > 1
            for item in ir_matches
        )
        ambiguous_machine = any(
            len(_matching_effects(effects, item.location)) > 1
            for item in machine_matches
        )
        result = _unknown(effect, "")
        result.ir_instructions = ir_matches
        result.machine_instructions = machine_matches
        results[effect.expression_id] = result
        if ambiguous_ir or ambiguous_machine:
            result.reason = "ambiguous_source_expression"
        elif not ir_matches or any(
            operation not in {item.family for item in ir_matches}
            for operation in effect.operations
        ):
            result.reason = "ir_instruction_not_found"
        elif not machine_matches or any(
            operation not in {item.family for item in machine_matches}
            for operation in effect.operations
        ):
            result.reason = "machine_instruction_not_found"
        elif any(item.location.inlined for item in ir_matches):
            result.reason = "inlined_provenance_unsupported"
        elif len({item.function for item in ir_matches}) != 1 or len(
            {item.function for item in machine_matches}
        ) != 1:
            result.reason = "ambiguous_function_provenance"
        elif len({item.vector_width > 1 for item in ir_matches}) != 1 or len(
            {item.vectorized for item in machine_matches}
        ) != 1:
            result.reason = "mixed_scalar_vector_provenance"
        else:
            ir_vectorized = ir_matches[0].vector_width > 1
            machine_vectorized = machine_matches[0].vectorized
            if ir_vectorized != machine_vectorized:
                result.reason = (
                    "backend_vectorization_requires_slp_analysis"
                    if machine_vectorized else "vector_ir_scalar_machine"
                )
            else:
                result.status = "resolved"
                result.vectorized = machine_vectorized
                result.reason = "source_ir_machine_agree"
    return [results[effect.expression_id] for effect in effects]


def attribution_from_dict(record: dict) -> ExpressionAttribution:
    """Restore nested attribution evidence without discarding instruction addresses."""
    data = dict(record)
    if data.get("source"):
        data["source"] = SourceSpan(**data["source"])
    data["ir_instructions"] = [
        IRInstruction(**{**item, "location": DebugLocation(**item["location"])})
        for item in data.get("ir_instructions", [])
    ]
    data["machine_instructions"] = [
        MachineInstruction(**{**item, "location": DebugLocation(**item["location"])})
        for item in data.get("machine_instructions", [])
    ]
    return ExpressionAttribution(**data)


def simd_transitions(
    before: list[ExpressionAttribution], after: list[ExpressionAttribution],
) -> dict[str, dict]:
    """Compare equal semantic ExpressionIDs across two revisions."""
    old = {item.expression_id: item for item in before}
    new = {item.expression_id: item for item in after}
    transitions = {}
    for expression_id in old.keys() & new.keys():
        source, target = old[expression_id], new[expression_id]
        if source.status != "resolved" or target.status != "resolved":
            transition = "unknown"
        elif source.vectorized and target.vectorized:
            transition = "retained"
        elif source.vectorized and not target.vectorized:
            transition = "lost"
        elif not source.vectorized and target.vectorized:
            transition = "gained"
        else:
            transition = "not_vectorized"
        transitions[expression_id] = {
            "destination": source.destination,
            "transition": transition,
            "before": source.to_dict(),
            "after": target.to_dict(),
        }
    for expression_id in old.keys() ^ new.keys():
        item = old.get(expression_id) or new[expression_id]
        transitions[expression_id] = {
            "destination": item.destination,
            "transition": "unknown",
            "reason": "semantic_expression_not_matched",
        }
    return transitions


def emitted_simd_transitions(
    before: list[ExpressionAttribution],
    after: list[ExpressionAttribution],
    *,
    after_llvm_ir: str,
    function: str = "",
) -> dict[str, dict]:
    """Compare emitted vector paths without hiding scalar alias fallbacks.

    A mixed candidate is promoted only to an *emitted-path* ``gained`` result when
    the original is fully resolved scalar, the candidate has both packed IR and
    packed ELF instructions, and Clang's IR contains explicit loop-versioning
    evidence.  The strict whole-expression transition remains separate and may
    stay ``unknown``.  No runtime-path or speedup inference is made.
    """
    old = {item.expression_id: item for item in before}
    new = {item.expression_id: item for item in after}
    strict = simd_transitions(before, after)
    transitions = {}
    for expression_id in old.keys() & new.keys():
        source, target = old[expression_id], new[expression_id]
        vector_ir = [item for item in target.ir_instructions if item.vector_width > 1]
        packed_machine = [item for item in target.machine_instructions if item.vectorized]
        scalar_ir = [item for item in target.ir_instructions if item.vector_width == 1]
        scalar_machine = [
            item for item in target.machine_instructions if item.vectorized is False
        ]
        functions = {
            item.function
            for item in vector_ir + scalar_ir
            if _function_matches(item.function, function)
        }
        versioning = analyze_loop_versioning(
            after_llvm_ir,
            functions=functions,
            vector_results={item.result for item in vector_ir if item.result},
            scalar_results={item.result for item in scalar_ir if item.result},
        )
        packed_linked = any(
            machine.family == ir.family
            and machine.location.line == ir.location.line
            for machine in packed_machine
            for ir in vector_ir
        )
        scalar_linked = any(
            machine.family == ir.family
            and machine.location.line == ir.location.line
            for machine in scalar_machine
            for ir in scalar_ir
        )
        emitted_gain = (
            source.status == "resolved"
            and source.vectorized is False
            and target.reason == "mixed_scalar_vector_provenance"
            and not any(item.location.inlined for item in target.ir_instructions)
            and bool(vector_ir and packed_machine and scalar_ir and scalar_machine)
            and packed_linked
            and scalar_linked
            and versioning["status"] == "resolved"
        )
        record = {
            "destination": source.destination,
            "transition": "gained" if emitted_gain else "unknown",
            "evidence_class": (
                "emitted_vector_path_with_scalar_alias_fallback"
                if emitted_gain else "insufficient_emitted_path_evidence"
            ),
            "strict_transition": strict[expression_id]["transition"],
            "scalar_fallback_preserved": bool(scalar_ir and scalar_machine),
            "loop_versioning_marker": (
                "LVerDomain" if versioning["status"] == "resolved" else None
            ),
            "loop_versioning": versioning,
            "packed_ir_elf_linked": packed_linked,
            "scalar_ir_elf_linked": scalar_linked,
            "vector_ir_instructions": [asdict(item) for item in vector_ir],
            "packed_machine_instructions": [asdict(item) for item in packed_machine],
            "before": source.to_dict(),
            "after": target.to_dict(),
            "scope": "Emitted SIMD path only; no runtime-path or speedup claim",
        }
        transitions[expression_id] = record
    for expression_id in old.keys() ^ new.keys():
        item = old.get(expression_id) or new[expression_id]
        transitions[expression_id] = {
            "destination": item.destination,
            "transition": "unknown",
            "evidence_class": "semantic_expression_not_matched",
            "strict_transition": "unknown",
        }
    return transitions


DEFAULT_CLANG_FLAGS = ("-O3", "-mavx2", "-std=c++17", "-ffp-contract=off")


def _run(command: list[str], *, cwd: Path, timeout: int) -> subprocess.CompletedProcess:
    result = subprocess.run(
        command, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False,
    )
    if result.returncode:
        raise RuntimeError(
            f"{Path(command[0]).name} failed ({result.returncode}): "
            f"{(result.stderr or result.stdout)[-2000:]}"
        )
    return result


def build_clang_provenance(
    source: str,
    function: str,
    *,
    flags: tuple[str, ...] = DEFAULT_CLANG_FLAGS,
    timeout: int = 60,
    artifacts: Path | None = None,
) -> dict:
    """Compile one translation unit and build provenance for its supported loops.

    The machine addresses belong to the hashed object produced here.  Timing a
    different binary is outside this method's evidence scope.
    """
    clang = shutil.which("clang++")
    objdump = shutil.which("objdump")
    if not clang or not objdump:
        raise RuntimeError("clang++ and objdump are required for native provenance")
    if artifacts is None:
        temporary = tempfile.TemporaryDirectory(prefix="isac-provenance-")
        directory = Path(temporary.name)
    else:
        temporary = None
        artifacts.mkdir(parents=True, exist_ok=True)
        directory = artifacts
    try:
        path = directory / "kernel.cpp"
        ir_path = directory / "kernel.ll"
        object_path = directory / "kernel.o"
        path.write_text(source, encoding="utf-8")
        debug_flags = (*flags, "-gline-tables-only")
        _run([clang, *debug_flags, "-S", "-emit-llvm", str(path), "-o", str(ir_path)],
             cwd=directory, timeout=timeout)
        _run([clang, *debug_flags, "-c", str(path), "-o", str(object_path)],
             cwd=directory, timeout=timeout)
        disassembly = _run([objdump, "-d", "-C", "-l", str(object_path)],
                           cwd=directory, timeout=timeout).stdout
        if temporary is not None:
            disassembly_path = None
        else:
            disassembly_path = directory / "kernel.objdump.txt"
            disassembly_path.write_text(disassembly, encoding="utf-8")
        from ..analyzer import setup_clang
        from ..ast.extractor import LoopIRExtractor

        setup_clang()
        loop_ir = LoopIRExtractor(path).extract()
        extracted = loop_ir.functions.get(function) if loop_ir is not None else None
        if extracted is None:
            raise ValueError(f"Function not found in LoopIR: {function}")
        effects, unsupported = build_effect_ir(extracted)
        llvm_ir = ir_path.read_text(encoding="utf-8")
        attributions = attribute_expressions(
            effects, llvm_ir, disassembly, function=function,
        )
        return {
            "compiler": "Clang",
            "function": function,
            "status": "completed",
            "flags": list(debug_flags),
            "scope": (
                "supported flat loops; source -> optimized LLVM IR -> hashed ELF "
                "object; no runtime-path or speedup claim"
            ),
            "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "llvm_ir_sha256": hashlib.sha256(ir_path.read_bytes()).hexdigest(),
            "object_sha256": hashlib.sha256(object_path.read_bytes()).hexdigest(),
            "effects": [asdict(effect) for effect in effects],
            "unsupported_loops": [asdict(loop) for loop in unsupported],
            "attributions": [item.to_dict() for item in attributions],
            "artifacts": None if temporary is not None else {
                "source": str(path), "llvm_ir": str(ir_path),
                "object": str(object_path), "objdump": str(disassembly_path),
            },
        }
    finally:
        if temporary is not None:
            temporary.cleanup()
