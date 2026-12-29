"""Native C/C++ numerical loop inventory, independent of kernel templates.

This is discovery, not a dependence proof. It accepts a real compilation
context, reports parse failures, and keeps unsupported operations visible.
The compiler-controlled tuning route uses the compiler's legality analysis;
these descriptive AST facts never authorize ivdep/restrict/reassociation.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
import hashlib
import json
from pathlib import Path
import re
import shlex

import clang.cindex as c

from .analyzer import setup_clang

K = c.CursorKind
LOOPS = {K.FOR_STMT, K.WHILE_STMT, K.DO_STMT, K.CXX_FOR_RANGE_STMT}
FUNCTIONS = {K.FUNCTION_DECL, K.CXX_METHOD, K.FUNCTION_TEMPLATE,
             K.CONSTRUCTOR, K.DESTRUCTOR, K.CONVERSION_FUNCTION}
FLOATS = {c.TypeKind.FLOAT, c.TypeKind.DOUBLE, c.TypeKind.LONGDOUBLE}


@dataclass(frozen=True)
class CompilationContext:
    arguments: tuple[str, ...]
    directory: str
    origin: str = "explicit"

    def clang_arguments(self) -> list[str]:
        """Resolve build-relative paths without libclang's process-wide chdir.

        Keep the recorded command unchanged. -working-directory in libclang 14
        changes the caller's cwd even on parse failure; rebase path arguments
        instead, including flags read from response files.
        """
        directory = Path(self.directory).resolve()

        def absolute(value):
            # Clang expands these include paths relative to its sysroot.
            if value.startswith(("=", "$SYSROOT")) or value == "-":
                return value
            return str((directory / value).resolve())

        def expand(arguments, active=()):
            result = []
            for arg in arguments:
                if arg.startswith("@"):
                    path = (directory / arg[1:]).resolve()
                    if path in active or len(active) >= 8:
                        raise ValueError("cyclic or excessively nested compiler response files")
                    result.extend(expand(shlex.split(path.read_text(encoding="utf-8")), (*active, path)))
                else:
                    result.append(arg)
            return result

        arguments = expand(self.arguments)
        path_options = ("-isystem", "-iquote", "-idirafter", "-iprefix", "-isysroot",
                        "--sysroot", "-iframework", "-I", "-F", "-B")
        file_options = ("-include", "-imacros", "-include-pch", "-ivfsoverlay", "-fmodule-map-file")
        # Forced includes may be found through -I rather than the build cwd.
        # Rebase existing build-relative files; retain header search names.
        def file_path(value):
            resolved = (directory / value).resolve()
            return str(resolved) if resolved.exists() or Path(value).is_absolute() else value

        result, i = [], 0
        while i < len(arguments):
            arg = arguments[i]
            if arg in (*path_options, *file_options, "-working-directory"):
                if i + 1 == len(arguments):
                    raise ValueError(f"missing argument for {arg}")
                value = arguments[i + 1]
                if arg != "-working-directory":
                    result.extend((arg, file_path(value) if arg in file_options else absolute(value)))
                i += 2
                continue
            if arg.startswith("-working-directory="):
                i += 1
                continue
            for prefix in ("--sysroot=", "--gcc-toolchain=", "-fmodule-map-file=", *path_options):
                if arg.startswith(prefix) and len(arg) > len(prefix):
                    arg = prefix + absolute(arg[len(prefix):])
                    break
            result.append(arg)
            i += 1
        return result

    @classmethod
    def from_database(cls, source: str | Path, database: str | Path):
        source = Path(source).resolve()
        entries = json.loads(Path(database).read_text(encoding="utf-8"))
        matches = [e for e in entries if (Path(e["directory"]) / e["file"]).resolve() == source]
        if len(matches) != 1:
            raise ValueError("one unambiguous compilation database entry required")
        e = matches[0]
        argv = e.get("arguments") or shlex.split(e["command"])
        if not argv:
            raise ValueError("empty compile command")
        flags, i = [], 1
        while i < len(argv):
            token = argv[i]
            if token in ("-o", "-MF", "-MT", "-MQ"):
                i += 2
                continue
            if token in ("-c", "-MD", "-MMD", "-MP"):
                i += 1
                continue
            # Only remove the actual source argument, not flags containing names.
            if not token.startswith("-") and (Path(e["directory"]) / token).resolve() == source:
                i += 1
                continue
            flags.append(token)
            i += 1
        return cls(tuple(flags), str(Path(e["directory"]).resolve()), "compilation_database")


def _qualified(node) -> str:
    names = []
    while node and node.kind != K.TRANSLATION_UNIT:
        if node.spelling:
            names.append(node.spelling)
        node = node.semantic_parent
    return "::".join(reversed(names))


def _unwrap(n):
    while n.kind in (K.UNEXPOSED_EXPR, K.PAREN_EXPR):
        ch = list(n.get_children())
        if len(ch) != 1:
            break
        n = ch[0]
    return n


def _op(n, raw):
    ch = list(n.get_children())
    if len(ch) != 2:
        return "unknown"
    part = raw[ch[0].extent.end.offset:ch[1].extent.start.offset].decode("utf-8", errors="replace")
    return re.sub(r"/\*.*?\*/|//[^\n]*", "", part, flags=re.S).strip()


def _body(n):
    ch = list(n.get_children())
    return ch[0] if n.kind == K.DO_STMT else ch[-1] if ch else n


def _local_walk(n):
    yield n
    for child in n.get_children():
        if child.kind not in LOOPS | FUNCTIONS | {K.LAMBDA_EXPR}:
            yield from _local_walk(child)


def _loop_record(n, fn, raw, parent):
    body = _body(n)
    nodes = list(_local_walk(body))
    floating = []
    memory = []
    calls = []
    operators = {}
    for node in nodes:
        if node.kind in (K.BINARY_OPERATOR, K.COMPOUND_ASSIGNMENT_OPERATOR):
            op = _op(node, raw)
            operators[op] = operators.get(op, 0) + 1
            if op in ("+", "-", "*", "/", "+=", "-=", "*=", "/="):
                if node.type.get_canonical().kind in FLOATS:
                    floating.append(node.type.get_canonical().spelling)
        if node.kind == K.ARRAY_SUBSCRIPT_EXPR:
            memory.append({"expression": raw[node.extent.start.offset:node.extent.end.offset].decode("utf-8", errors="replace"),
                           "type": node.type.get_canonical().spelling,
                           "line": node.location.line})
        elif node.kind==K.UNARY_OPERATOR and list(node.get_tokens()) and list(node.get_tokens())[0].spelling=="*":
            memory.append({"expression":raw[node.extent.start.offset:node.extent.end.offset].decode("utf-8",errors="replace"),
                           "type":node.type.get_canonical().spelling,"line":node.location.line,"access_kind":"pointer_dereference"})
        elif node.kind==K.DECL_REF_EXPR and node.referenced and node.referenced.type.get_canonical().kind==c.TypeKind.LVALUEREFERENCE:
            if node.type.get_canonical().kind in FLOATS:
                memory.append({"expression":node.spelling,"type":node.type.get_canonical().spelling,
                               "line":node.location.line,"access_kind":"reference_lvalue","aliasing":"not_proven"})
        elif node.kind == K.CALL_EXPR:
            decl = node.referenced
            name = _qualified(decl) if decl else node.spelling
            calls.append(name or "<indirect_call>")
            # Overloaded indexing stays an effectful call until its definition
            # or library contract has been checked. Still discover its loop.
            if decl and decl.spelling == "operator[]":
                memory.append({"expression": raw[node.extent.start.offset:node.extent.end.offset].decode("utf-8", errors="replace"),
                               "type": node.type.get_canonical().spelling,
                               "line": node.location.line, "accessor_effects": "not_proven"})
    start, end = n.extent.start.offset, n.extent.end.offset
    keyword = {K.FOR_STMT: b"for", K.WHILE_STMT: b"while", K.DO_STMT: b"do", K.CXX_FOR_RANGE_STMT: b"for"}[n.kind]
    rewriteable = raw[start:start + len(keyword)] == keyword
    reasons = []
    if not rewriteable:
        reasons.append("macro_or_noncontiguous_source_range")
    if not floating:
        reasons.append("no_direct_floating_arithmetic")
    if not memory:
        reasons.append("no_array_or_container_access")
    nested = any(ch.kind in LOOPS for ch in _descendants(body))
    if nested:
        reasons.append("outer_loop_use_inner_candidates_first")
    return {"id": f"{fn.get_usr()}@{start}", "source": n.location.file.name,
            "function": _qualified(fn), "function_usr": fn.get_usr(),
            "function_return_type": fn.result_type.spelling,
            "kind": n.kind.name, "line": n.location.line, "column": n.location.column,
            "start": start, "end": end, "end_line": n.extent.end.line,
            "parent_start": parent, "nested": nested, "direct_fp_operations": len(floating),
            "fp_types": sorted(set(floating)), "operators": operators,
            "memory_references": memory, "calls": sorted(set(calls)),
            "branches": sum(ch.kind in (K.IF_STMT, K.SWITCH_STMT, K.CONDITIONAL_OPERATOR) for ch in nodes),
            "early_exits": sum(ch.kind in (K.BREAK_STMT, K.RETURN_STMT, K.GOTO_STMT) for ch in nodes),
            "compiler_tuning_candidate": not reasons, "discovery_reasons": reasons,
            "custom_rewrite_legality": "not_proven", "trip_count": None,
            "dynamic_execution_count": None, "unaligned_fraction": None}


def _descendants(n):
    for ch in n.get_children():
        yield ch
        if ch.kind not in FUNCTIONS | {K.LAMBDA_EXPR}:
            yield from _descendants(ch)


def discover_numeric_loops(source: str | Path, context: CompilationContext) -> dict:
    """Find all source loops, including namespaces, methods and overloaded functions."""
    setup_clang()
    path = Path(source).resolve()
    raw = path.read_bytes()
    flags = context.clang_arguments()
    tu = c.Index.create().parse(str(path), args=flags)
    errors = [str(d) for d in tu.diagnostics if d.severity >= c.Diagnostic.Error]
    out = {"source": str(path), "source_sha256": hashlib.sha256(raw).hexdigest(),
           "compilation_context": asdict(context), "parse_success": not errors,
           "errors": errors, "loops": [], "replacement_authorized": False}
    if errors:
        return out  # Never infer from the recovered, incomplete AST.
    functions, function_records, seen = [], [], set()
    global_main_declarations = set()
    def visit(n, owner=None, parent=None):
        if n.kind != K.TRANSLATION_UNIT and (not n.location.file or n.location.file.name != str(path)):
            return
        if n.kind == K.FUNCTION_DECL and n.spelling == "main" and n.semantic_parent.kind == K.TRANSLATION_UNIT:
            global_main_declarations.add(n.location.offset)
        if n.kind in FUNCTIONS and n.is_definition():
            owner, parent = n, None
            functions.append((_qualified(n), n.get_usr(), n.location.line))
            params = []
            for arg in n.get_arguments():
                typ = arg.type.get_canonical()
                base = typ.get_pointee().get_canonical() if typ.kind in (c.TypeKind.POINTER, c.TypeKind.LVALUEREFERENCE, c.TypeKind.RVALUEREFERENCE) else typ
                dimensions = []
                while base.kind == c.TypeKind.CONSTANTARRAY:
                    dimensions.append(base.get_array_size())
                    base = base.get_array_element_type().get_canonical()
                params.append({"name":arg.spelling,"usr":arg.get_usr(),"type":arg.type.spelling,
                               "canonical_type":typ.spelling,"kind":typ.kind.name,
                               "element_type":base.spelling,"element_kind":base.kind.name,"dimensions":dimensions,
                               "restrict":typ.is_restrict_qualified(),"const_element":base.is_const_qualified()})
            template_params = [{"name":p.spelling,"kind":p.kind.name,"type":p.type.spelling} for p in n.get_children()
                               if p.kind in (K.TEMPLATE_TYPE_PARAMETER,K.TEMPLATE_NON_TYPE_PARAMETER,K.TEMPLATE_TEMPLATE_PARAMETER)]
            function_records.append({"usr":n.get_usr(),"name":_qualified(n),"line":n.location.line,
                                     "mangled_name":n.mangled_name,
                                     "start":n.extent.start.offset,"end":n.extent.end.offset,
                                     "kind":n.kind.name,"return_type":n.result_type.spelling,
                                     "return_kind":n.result_type.get_canonical().kind.name,
                                     "parameters":params,"template_parameters":template_params})
            record = function_records[-1]
            record['streaming_state_safe']=True
            roles = {"lower":set(),"upper":set(),"step":set()}
            fixed_extents = []
            file_effects = []
            hidden_state = set()
            callees = set()
            for item in _descendants(n):
                if item.kind in {K.ASM_STMT,getattr(K,'MS_ASM_STMT',K.ASM_STMT)}:
                    record['streaming_state_safe']=False
                if item.kind==K.CALL_EXPR and item.referenced:callees.add(item.referenced.get_usr())
                if item.kind==K.DECL_REF_EXPR and item.referenced and item.referenced.kind==K.VAR_DECL:
                    decl=item.referenced
                    if decl.semantic_parent.kind in (K.TRANSLATION_UNIT,K.NAMESPACE) or decl.storage_class==c.StorageClass.STATIC:
                        dtype=decl.type.get_canonical()
                        const=dtype.is_const_qualified();volatile=dtype.is_volatile_qualified()
                        while dtype.kind==c.TypeKind.CONSTANTARRAY:
                            dtype=dtype.get_array_element_type().get_canonical()
                            const=const or dtype.is_const_qualified();volatile=volatile or dtype.is_volatile_qualified()
                        # Const pointer/record objects can expose mutable deep
                        # storage. Only immutable primitive constants are known
                        # independent of previous streaming invocations.
                        if not const or volatile or dtype.kind in {c.TypeKind.POINTER,c.TypeKind.LVALUEREFERENCE,c.TypeKind.RVALUEREFERENCE,c.TypeKind.RECORD}:
                            record['streaming_state_safe']=False
                    if decl.semantic_parent.kind in (K.TRANSLATION_UNIT,K.NAMESPACE) and not decl.type.is_const_qualified():
                        hidden_state.add("mutable_global:"+_qualified(decl))
                if item.kind==K.VAR_DECL and item.storage_class==c.StorageClass.STATIC and not item.type.is_const_qualified():
                    hidden_state.add("private_static:"+item.spelling)
                if item.kind==K.CALL_EXPR and item.referenced and item.referenced.spelling in ("fopen","freopen","open","creat","remove","rename","system","popen"):
                    file_effects.append(item.referenced.spelling)
                if item.kind == K.FOR_STMT:
                    pieces = list(item.get_children())
                    if len(pieces) == 4:
                        for label, part in zip(("lower","upper","step"),pieces[:3]):
                            for ref in (part, *_descendants(part)):
                                decl = ref.referenced if ref.kind == K.DECL_REF_EXPR else None
                                if decl and decl.kind == K.PARM_DECL:
                                    roles[label].add(decl.get_usr())
                if item.kind == K.VAR_DECL:
                    typ = item.type.get_canonical()
                    if re.search(r"\bbasic_(?:if|of|f)stream\b",typ.spelling):file_effects.append(typ.spelling)
                    while typ.kind == c.TypeKind.CONSTANTARRAY:
                        if typ.get_array_size()>0: fixed_extents.append(typ.get_array_size())
                        typ = typ.get_array_element_type().get_canonical()
            record["bound_parameter_roles"] = {k:sorted(v) for k,v in roles.items()}
            record["local_fixed_extents"] = sorted(set(fixed_extents))
            record["file_effects"] = sorted(set(file_effects))
            record["hidden_state"] = sorted(hidden_state)
            record["callees"] = sorted(callees)
        if n.kind in LOOPS and owner is not None:
            key = (n.extent.start.offset, n.extent.end.offset)
            if key not in seen:
                seen.add(key)
                out["loops"].append(_loop_record(n, owner, raw, parent))
            parent = n.extent.start.offset
        for ch in n.get_children():
            visit(ch, owner, parent)
    visit(tu.cursor)
    source_file = tu.get_file(str(path))
    extent = c.SourceRange.from_locations(c.SourceLocation.from_offset(tu,source_file,0),
                                         c.SourceLocation.from_offset(tu,source_file,len(raw)))
    main_uses = [t.location.offset for t in tu.get_tokens(extent=extent)
                 if t.kind == c.TokenKind.IDENTIFIER and t.spelling == "main"
                 and t.location.offset not in global_main_declarations]
    # The include harness renames the unused global main with a macro. Other
    # identifiers named main could alter __func__, stringization or a called
    # entry point. Such translation units require the unchanged linked harness.
    out["include_harness_main_collisions"] = main_uses
    by_usr={f["usr"]:f for f in function_records}
    for _ in range(len(function_records)):
        changed=False
        for fn in function_records:
            states=set(fn["hidden_state"])
            for usr in fn["callees"]:
                if usr in by_usr:states.update(by_usr[usr]["hidden_state"])
            if states!=set(fn["hidden_state"]):fn["hidden_state"]=sorted(states);changed=True
        if not changed:break
    out["functions"] = functions
    out["function_records"] = function_records
    out["loop_count"] = len(out["loops"])
    out["candidate_count"] = sum(loop["compiler_tuning_candidate"] for loop in out["loops"])
    return out


def build_compiler_tuning_candidate(source: bytes, inventory: dict, *, factor: int = 4,
                                    selected_starts: tuple[int, ...] | None = None,
                                    strategy: str = "balanced") -> bytes:
    """Safe compiler hints: compiler must still prove every transformation legal.

    Does not emit ivdep, omp simd, restrict, assume_aligned or unsafe FP flags.
    Keeps the original body, expression grouping, stores, calls and loop order.
    ISAC_NUMERIC_ORIGINAL disables all hints for forced-fallback verification.
    """
    if factor not in (2, 4, 8):
        raise ValueError("unroll factor must be 2, 4 or 8")
    if strategy not in ("balanced","distribution"):
        raise ValueError("unknown compiler strategy")
    if not inventory.get("parse_success") or hashlib.sha256(source).hexdigest() != inventory["source_sha256"]:
        raise ValueError("stale source or incomplete AST")
    if b"ISAC_NUMERIC_ORIGINAL" in source or b"__builtin_COLUMN" in source or b"source_location" in source:
        raise ValueError("reserved macro or observable source column")
    choices = [loop for loop in inventory["loops"] if loop["compiler_tuning_candidate"]]
    if selected_starts is not None:
        if len(set(selected_starts)) != len(selected_starts):
            raise ValueError("duplicate selected loop")
        choices = [loop for loop in choices if loop["start"] in selected_starts]
        if len(choices) != len(selected_starts):
            raise ValueError("unoffered loop")
    if not choices:
        raise ValueError("no compiler tuning candidates")
    filename = json.dumps(inventory["source"], ensure_ascii=False)
    result = source
    for loop in sorted(choices, key=lambda item: item["start"], reverse=True):
        before = source[:loop["start"]]
        # Do not override any existing user optimization pragma. A pragma may
        # be separated from the loop by comments, so inspect a token suffix.
        suffix = re.sub(rb"/\*.*?\*/|//[^\n]*", b"", before, flags=re.S)
        if re.search(rb"#\s*pragma[^\n]*\s*$", suffix):
            raise ValueError("existing loop pragma")
        clang_hint = f"vectorize(enable) interleave_count({factor}) unroll_count({factor})" if strategy=="balanced" else "distribute(enable) vectorize(enable)"
        hint = (f"\n#ifndef ISAC_NUMERIC_ORIGINAL\n"
                f"#if defined(__clang__)\n"
                f"#pragma clang loop {clang_hint}\n"
                f"#elif defined(__GNUC__)\n#pragma GCC unroll {factor}\n#endif\n#endif\n"
                f"#line {loop['line']} {filename}\n").encode()
        result = result[:loop["start"]] + hint + result[loop["start"]:]
    return result
