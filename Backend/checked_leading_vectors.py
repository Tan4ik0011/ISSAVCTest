"""Checked FP64/FP32 Householder row kernel using shifted leading vectors.

The source contract is deliberately narrow. The SIMD reduction uses an explicit
type-specific numeric policy; it is not an exact checked transformation.
Only active matrix elements are read or written, including boundary blocks.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Mapping

import clang.cindex as clang

from .checked_transformations import PlanRejected, _parse, _text, _unwrap as _base_unwrap, _same_file, _operator_between

LEADING_VECTORS = "leading_vectors.fp64.v1"
LEADING_VECTORS_FLOAT = "leading_vectors.fp32.v1"
ATOL = 1e-12
RTOL = 1e-10
MAX_COLUMNS = 8192


def numeric_config(scalar_type):
    return {"width":8,"atol":1e-6,"rtol":1e-5,"template":LEADING_VECTORS_FLOAT,"cases":127055,"policy":"float_tolerance"} if scalar_type=="float" else {
        "width":4,"atol":ATOL,"rtol":RTOL,"template":LEADING_VECTORS,"cases":31943,"policy":"mvv_tolerance"}


@dataclass(frozen=True, slots=True)
class LeadingVectorsPlan:
    template_id: str
    source_sha256: str
    loop_offset: int
    node_offset: int


@dataclass(frozen=True, slots=True)
class LeadingShape:
    function: str
    matrix: str
    vector: str
    rows: str
    lda: str
    start: str
    upper: str
    gamma: str
    parameter_order: tuple[str, ...]
    loop_offset: int
    end_offset: int
    node_offset: int
    function_offset: int
    embedded: bool = False
    context_loops: int = 0
    scalar_type: str = "double"
    parameter_types: tuple[tuple[str,str], ...] = ()
    role_expressions: tuple[tuple[str,tuple], ...] = ()
    local_integer_expressions: tuple[tuple, ...] = ()
    kernel_ir: object | None = None


@dataclass(frozen=True)
class RegionValue:
    """A value captured at the boundary of a fully checked region."""
    declaration: object


def parse_leading_vectors_plan(payload: Mapping[str, object]) -> LeadingVectorsPlan:
    if not isinstance(payload, Mapping) or set(payload) != {
        "template_id", "source_sha256", "loop_offset", "node_offset",
    }:
        raise PlanRejected("plan_structure", "leading-vector plan fields must match exactly")
    if payload["template_id"] not in {LEADING_VECTORS,LEADING_VECTORS_FLOAT}:
        raise PlanRejected("unknown_template", "unsupported leading-vector template")
    if not isinstance(payload["source_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", payload["source_sha256"]):
        raise PlanRejected("plan_structure", "invalid source hash")
    if any(type(payload[k]) is not int or payload[k] < 0 for k in ("loop_offset", "node_offset")):
        raise PlanRejected("plan_structure", "invalid source offsets")
    return LeadingVectorsPlan(**payload)


def _unwrap(node):
    node = _base_unwrap(node)
    while node.kind == clang.CursorKind.PAREN_EXPR:
        children = list(node.get_children())
        if len(children) != 1:
            break
        node = _base_unwrap(children[0])
    return node


def _resolve(node, aliases, depth=0):
    node = _unwrap(node)
    if depth > 16:
        raise PlanRejected("alias_depth", "local aliases are too deeply nested")
    if node.kind == clang.CursorKind.DECL_REF_EXPR and node.referenced.get_usr() in aliases:
        if isinstance(aliases[node.referenced.get_usr()], RegionValue):
            return node
        return _resolve(aliases[node.referenced.get_usr()], aliases, depth+1)
    return node


def _ref(node, usr: str | None = None, *, parameter: bool = False):
    node = _unwrap(node)
    ref = node.referenced if node.kind == clang.CursorKind.DECL_REF_EXPR else None
    if ref is None or (usr is not None and ref.get_usr() != usr):
        raise PlanRejected("expression_shape", "expected a direct variable reference")
    if parameter and ref.kind != clang.CursorKind.PARM_DECL:
        raise PlanRejected("expression_shape", "expected an immutable value parameter")
    if ref.type.is_volatile_qualified() or ref.type.get_canonical().is_volatile_qualified():
        raise PlanRejected("volatile", "volatile references are unsupported")
    return ref


def _value_expression(node,aliases,depth=0):
    """Pure scalar AST, expanded through already declared immutable bindings."""
    if depth>16: raise PlanRejected("alias_depth","scalar expression is too deeply nested")
    node=_unwrap(node)
    if node.kind==clang.CursorKind.VAR_DECL and isinstance(aliases.get(node.get_usr()),RegionValue):
        if node.type.is_volatile_qualified(): raise PlanRejected('volatile','volatile boundary value')
        return ('parameter',node.spelling)
    if node.kind==clang.CursorKind.PARM_DECL:
        if node.type.is_volatile_qualified(): raise PlanRejected('volatile','volatile parameter')
        return ('parameter',node.spelling)
    if node.kind==clang.CursorKind.VAR_DECL and node.get_usr() in aliases:
        return _value_expression(aliases[node.get_usr()],aliases,depth+1)
    if node.kind==clang.CursorKind.DECL_REF_EXPR:
        ref=_ref(node)
        if isinstance(aliases.get(ref.get_usr()), RegionValue):
            if ref.type.get_canonical().kind in {clang.TypeKind.INT,clang.TypeKind.FLOAT,clang.TypeKind.DOUBLE}:
                return ('parameter',ref.spelling)
        if ref.get_usr() in aliases: return _value_expression(aliases[ref.get_usr()],aliases,depth+1)
        if ref.kind==clang.CursorKind.PARM_DECL and ref.type.get_canonical().kind in {clang.TypeKind.INT,clang.TypeKind.FLOAT,clang.TypeKind.DOUBLE}:
            return ('parameter',ref.spelling)
    if node.kind in {clang.CursorKind.INTEGER_LITERAL,clang.CursorKind.FLOATING_LITERAL}:
        spelling=''.join(t.spelling for t in node.get_tokens())
        if re.fullmatch(r'\d+',spelling): return ('constant',int(spelling))
        if re.fullmatch(r'(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[fF]?',spelling):
            import math
            value=float(spelling.rstrip('fF'))
            if math.isfinite(value): return ('constant',value)
    children=list(node.get_children())
    if node.kind==clang.CursorKind.UNARY_OPERATOR and len(children)==1:
        op=next(node.get_tokens()).spelling
        if op in {'+','-'}: return (op,_value_expression(children[0],aliases,depth+1))
    if node.kind==clang.CursorKind.BINARY_OPERATOR and len(children)==2:
        # Token boundaries distinguish the operator from operators in children.
        between=[t.spelling for t in node.get_tokens() if children[0].extent.end.offset<=t.extent.start.offset<children[1].extent.start.offset]
        if between in [['+'],['-'],['*']]: return (between[0],*(_value_expression(c,aliases,depth+1) for c in children))
    raise PlanRejected('local_expression','local bindings require pure scalar +, - or * expressions')


def _bound_ref(node,aliases,*,allow_literal=False):
    node=_unwrap(node)
    if allow_literal and node.kind==clang.CursorKind.INTEGER_LITERAL and node.type.get_canonical().kind==clang.TypeKind.INT:
        return node
    ref=_ref(node)
    if isinstance(aliases.get(ref.get_usr()),RegionValue):
        pass
    elif ref.get_usr() in aliases:
        initial=_unwrap(aliases[ref.get_usr()])
        if initial.kind==clang.CursorKind.DECL_REF_EXPR: return _bound_ref(initial,aliases)
        _value_expression(node,aliases)
    elif ref.kind!=clang.CursorKind.PARM_DECL:
        raise PlanRejected('local_alias','bound is not an immutable binding')
    if ref.type.get_canonical().kind!=clang.TypeKind.INT:
        raise PlanRejected('loop_shape','bounds require int arithmetic')
    return ref


def _pair(raw: bytes, node, operator: str):
    node = _unwrap(node)
    children = list(node.get_children())
    if node.kind not in {clang.CursorKind.BINARY_OPERATOR, clang.CursorKind.COMPOUND_ASSIGNMENT_OPERATOR} or len(children) != 2:
        raise PlanRejected("expression_shape", f"expected operator {operator}")
    if _operator_between(raw, node, children[0], children[1]) != operator:
        raise PlanRejected("expression_shape", f"expected operator {operator}")
    return children


def _loop(raw: bytes, loop, *, outer: bool = False, aliases=None, allow_literal_bounds=False):
    aliases = aliases or {}
    children = list(loop.get_children())
    if loop.kind != clang.CursorKind.FOR_STMT or len(children) != 4:
        raise PlanRejected("loop_shape", "requires a canonical for loop")
    init, cond, inc, body = children
    declarations = list(init.get_children())
    if init.kind != clang.CursorKind.DECL_STMT or len(declarations) != 1:
        raise PlanRejected("loop_shape", "requires one declared induction variable")
    induction = declarations[0]
    initial = list(induction.get_children())
    if induction.type.kind != clang.TypeKind.INT or induction.type.is_volatile_qualified() or len(initial) != 1 or not _automatic(induction):
        raise PlanRejected("loop_shape", "requires int induction")
    if outer:
        if _text(raw, _unwrap(initial[0])).strip() != "0":
            raise PlanRejected("loop_shape", "outer loop must begin at zero")
        start = None
    else:
        start = _bound_ref(initial[0],aliases,allow_literal=allow_literal_bounds)
        if start.type.kind != clang.TypeKind.INT:
            raise PlanRejected("loop_shape", "start must be an int parameter")
    lhs, rhs = _pair(raw, cond, "<")
    _ref(lhs, induction.get_usr())
    upper = _bound_ref(rhs,aliases,allow_literal=allow_literal_bounds)
    if upper.type.kind != clang.TypeKind.INT:
        raise PlanRejected("loop_shape", "upper bound must be an int parameter")
    inc_children = list(inc.get_children())
    if inc.kind != clang.CursorKind.UNARY_OPERATOR or len(inc_children) != 1 or re.sub(r"\s", "", _text(raw, inc)) not in {f"++{induction.spelling}", f"{induction.spelling}++"}:
        raise PlanRejected("loop_shape", "requires unit forward increment")
    _ref(inc_children[0], induction.get_usr())
    if body.kind != clang.CursorKind.COMPOUND_STMT:
        raise PlanRejected("loop_shape", "loop bodies must have braces")
    return induction, start, upper, list(body.get_children())


def _array(node, pointers=None):
    node = _unwrap(node)
    children = list(node.get_children())
    if node.kind != clang.CursorKind.ARRAY_SUBSCRIPT_EXPR or len(children) != 2:
        raise PlanRejected("memory_shape", "expected one direct array subscript")
    pointer = _ref(children[0])
    ptype = pointer.type.get_canonical()
    if ptype.kind != clang.TypeKind.POINTER or ptype.is_volatile_qualified():
        raise PlanRejected("memory_shape", "requires pointer parameters")
    dtype = ptype.get_pointee().get_canonical()
    if dtype.kind not in {clang.TypeKind.DOUBLE,clang.TypeKind.FLOAT} or dtype.is_volatile_qualified():
        raise PlanRejected("type_mismatch", "the leading-vector template supports nonvolatile float/double")
    if pointer.get_usr() in (pointers or {}):
        base, offsets = pointers[pointer.get_usr()]
        return base, [*offsets, children[1]]
    if pointer.kind != clang.CursorKind.PARM_DECL:
        raise PlanRejected("memory_shape", "array pointer is not a proven local alias")
    return pointer, [children[1]]


def _terms(raw, node, aliases):
    node = _resolve(node, aliases)
    if node.type.get_canonical().kind != clang.TypeKind.INT:
        raise PlanRejected("index_shape", "indices must use int arithmetic")
    if node.kind == clang.CursorKind.INTEGER_LITERAL and _text(raw,node).strip() == "0":
        return []
    if node.kind == clang.CursorKind.BINARY_OPERATOR:
        children = list(node.get_children())
        if len(children) == 2 and _operator_between(raw,node,*children) == "+":
            return _terms(raw,children[0],aliases)+_terms(raw,children[1],aliases)
    return [node]


def _index(raw, nodes, row, col, aliases):
    terms = [t for node in nodes for t in _terms(raw,node,aliases)]
    lda = None
    column_count = 0
    for term in terms:
        if term.kind == clang.CursorKind.DECL_REF_EXPR and col is not None and term.referenced.get_usr() == col.get_usr():
            column_count += 1
            continue
        left, right = _pair(raw,term,"*")
        refs = [_ref(n) for n in (left,right)]
        if refs[1].get_usr() == row.get_usr():
            refs.reverse()
        if refs[0].get_usr() != row.get_usr() or lda is not None:
            raise PlanRejected("index_shape", "requires one row*lda term")
        lda = _bound_ref(right if refs[1].get_usr()==_ref(right).get_usr() else left,aliases)
    if lda is None or column_count != (1 if col is not None else 0):
        raise PlanRejected("index_shape", "requires row*lda+i, allowing reordered terms and local offsets")
    return lda


def _vector_index(raw, nodes, col, aliases):
    terms = [t for node in nodes for t in _terms(raw,node,aliases)]
    if len(terms) != 1:
        raise PlanRejected("index_shape", "shared vector requires index i")
    _ref(terms[0],col.get_usr())


def _pointer_init(raw,node,pointers):
    node = _unwrap(node)
    if node.kind == clang.CursorKind.DECL_REF_EXPR:
        ref = _ref(node)
        if ref.get_usr() in pointers:
            return pointers[ref.get_usr()]
        if ref.kind == clang.CursorKind.PARM_DECL:
            return ref, []
    children = list(node.get_children())
    if node.kind == clang.CursorKind.UNARY_OPERATOR and len(children) == 1 and _text(raw,node).lstrip().startswith("&"):
        return _array(children[0],pointers)
    if node.kind == clang.CursorKind.BINARY_OPERATOR and len(children) == 2 and _operator_between(raw,node,*children) == "+":
        left,right = children
        if _unwrap(right).type.get_canonical().kind == clang.TypeKind.POINTER:
            left,right = right,left
        base,offsets = _pointer_init(raw,left,pointers)
        return base,[*offsets,right]
    raise PlanRejected("pointer_alias", "requires a pure matrix pointer plus a row offset")


def _automatic(node):
    return node.storage_class not in {clang.StorageClass.STATIC,clang.StorageClass.EXTERN} and not any(t.spelling in {'static','extern','thread_local','__thread'} for t in node.get_tokens())


def _declarations(raw,statements,aliases,pointers,*,row=None):
    for statement in statements:
        if statement.kind != clang.CursorKind.DECL_STMT:
            raise PlanRejected("kernel_shape", "only immutable local aliases may precede the kernel")
        for declaration in statement.get_children():
            initial = list(declaration.get_children())
            dtype = declaration.type.get_canonical()
            if declaration.kind != clang.CursorKind.VAR_DECL or dtype.is_volatile_qualified() or len(initial) != 1 or not _automatic(declaration):
                raise PlanRejected("local_alias", "requires one pure initializer per local alias")
            if dtype.kind == clang.TypeKind.INT:
                init = _resolve(initial[0],aliases)
                if row is None:
                    _value_expression(initial[0],aliases)
                else:
                    # Either a bound alias or exactly one row*lda offset.
                    if init.kind == clang.CursorKind.DECL_REF_EXPR:
                        ref = _ref(init)
                        if ref.kind != clang.CursorKind.PARM_DECL:
                            raise PlanRejected("local_alias", "local bounds must refer to parameters")
                    else:
                        _index(raw,[init],row,None,aliases)
                aliases[declaration.get_usr()] = initial[0]
            elif row is not None and dtype.kind == clang.TypeKind.POINTER:
                pointee = dtype.get_pointee().get_canonical()
                if pointee.kind not in {clang.TypeKind.DOUBLE,clang.TypeKind.FLOAT} or pointee.is_volatile_qualified():
                    raise PlanRejected("type_mismatch", "row pointer must point to float/double")
                base,offsets = _pointer_init(raw,initial[0],pointers)
                if offsets:
                    _index(raw,offsets,row,None,aliases)
                pointers[declaration.get_usr()] = (base,offsets)
            elif row is None and dtype.kind in {clang.TypeKind.FLOAT,clang.TypeKind.DOUBLE}:
                _value_expression(initial[0],aliases)
                aliases[declaration.get_usr()]=initial[0]
            else:
                raise PlanRejected("local_alias", "only local int bounds/offsets and row pointers are supported")


def _accumulation(raw,node,acc):
    node = _unwrap(node)
    children = list(node.get_children())
    if len(children) != 2:
        raise PlanRejected("kernel_shape", "requires sum accumulation")
    operator = _operator_between(raw,node,*children)
    _ref(children[0],acc.get_usr())
    if operator == "+=":
        return children[1]
    if operator == "=":
        left,right = _pair(raw,children[1],"+")
        _ref(left,acc.get_usr())
        return right
    raise PlanRejected("kernel_shape", "requires sum += product or sum = sum + product")


def _function_context(source):
    unit = _parse(source, "input.cpp")
    raw = source.encode("utf-8")
    top = [n for n in unit.cursor.get_children() if _same_file(n, "input.cpp")]
    if len(top) != 1 or top[0].kind != clang.CursorKind.FUNCTION_DECL or not top[0].is_definition():
        raise PlanRejected("function_shape", "requires one standalone function without other declarations")
    fn = top[0]
    params = list(fn.get_arguments())
    bodies = [n for n in fn.get_children() if n.kind == clang.CursorKind.COMPOUND_STMT]
    if fn.result_type.kind != clang.TypeKind.VOID or fn.type.is_function_variadic() or len(params) < 6 or len(params)>32 or len(bodies) != 1:
        raise PlanRejected("function_shape", "requires void kernel(T*, const T*, four int parameters, T), T=float/double")
    statements = list(bodies[0].get_children())
    if not statements:
        raise PlanRejected("function_shape", "function requires an outer row loop")
    return fn, params, statements, raw


def _analyze_outer(raw, fn, params, outer, aliases):
    function_aliases=dict(aliases)
    aliases, pointers = dict(aliases), {}
    row, _, rows, body = _loop(raw, outer, outer=True, aliases=aliases)
    if len(body) < 4:
        raise PlanRejected("kernel_shape", "requires sum initialization, dot loop, scaling, update loop")
    prefix_statements = body[:-3]
    sum_statements = [statement for statement in prefix_statements
                      if statement.kind == clang.CursorKind.DECL_STMT
                      and len(list(statement.get_children())) == 1
                      and next(statement.get_children()).type.kind in {clang.TypeKind.DOUBLE,clang.TypeKind.FLOAT}]
    if len(sum_statements) != 1:
        raise PlanRejected("kernel_shape", "requires exactly one float/double sum before the dot loop")
    _declarations(raw,[statement for statement in prefix_statements if statement != sum_statements[0]],aliases,pointers,row=row)
    body = [sum_statements[0],*body[-3:]]
    sums = list(body[0].get_children())
    if len(sums) != 1 or sums[0].type.kind not in {clang.TypeKind.DOUBLE,clang.TypeKind.FLOAT} or sums[0].type.is_volatile_qualified() or not _automatic(sums[0]):
        raise PlanRejected("kernel_shape", "sum must be a local float/double initialized to zero")
    acc = sums[0]
    initial = list(acc.get_children())
    if len(initial) != 1 or _text(raw, _unwrap(initial[0])).strip() not in {"0", "0.0", "0.0f", "0.0F"}:
        raise PlanRejected("kernel_shape", "sum must be initialized to zero")
    col, start, upper, dot = _loop(raw, body[1], aliases=aliases)
    if len(dot) != 1:
        raise PlanRejected("kernel_shape", "dot loop must contain only the accumulation")
    rhs = _accumulation(raw,dot[0],acc)
    ma, ve = _pair(raw, rhs, "*")
    matrix, index = _array(ma,pointers)
    vector, vi = _array(ve,pointers)
    if matrix.type.get_pointee().is_const_qualified():
        matrix,vector,index,vi = vector,matrix,vi,index
    if matrix.type.get_pointee().is_const_qualified():
        raise PlanRejected("memory_shape", "matrix must be writable")
    lda = _index(raw,index,row,col,aliases)
    if not vector.type.get_pointee().is_const_qualified():
        raise PlanRejected("memory_shape", "shared vector parameter must be const float/double*")
    _vector_index(raw,vi,col,aliases)
    scale = _unwrap(body[2])
    scale_children = list(scale.get_children())
    if len(scale_children) != 2:
        raise PlanRejected("kernel_shape", "requires scaling the sum")
    lhs,rhs = scale_children
    _ref(lhs, acc.get_usr())
    scale_operator = _operator_between(raw,scale,lhs,rhs)
    if scale_operator == "=":
        left,right = _pair(raw,rhs,"*")
        if _unwrap(left).kind == clang.CursorKind.DECL_REF_EXPR and _unwrap(left).referenced.get_usr() == acc.get_usr():
            _ref(left,acc.get_usr()); rhs=right
        else:
            _ref(right,acc.get_usr()); rhs=left
    elif scale_operator != "*=":
        raise PlanRejected("kernel_shape", "requires scalar *= gamma or scalar = scalar * gamma")
    gamma = _ref(rhs)
    _value_expression(rhs,aliases)
    if gamma.type.kind != acc.type.kind or matrix.type.get_pointee().get_canonical().kind != acc.type.kind or vector.type.get_pointee().get_canonical().kind != acc.type.kind:
        raise PlanRejected("type_mismatch", "matrix, vector, sum and gamma must share float/double type")
    col2, start2, upper2, update = _loop(raw, body[3], aliases=aliases)
    if start.get_usr() != start2.get_usr() or upper.get_usr() != upper2.get_usr() or len(update) != 1:
        raise PlanRejected("kernel_shape", "dot and update loops must cover the same interval")
    update_node = _unwrap(update[0])
    update_children = list(update_node.get_children())
    if len(update_children) != 2:
        raise PlanRejected("kernel_shape", "requires one row update")
    lhs,rhs = update_children
    operator = _operator_between(raw,update_node,lhs,rhs)
    matrix2, index2 = _array(lhs,pointers)
    lda2 = _index(raw,index2,row,col2,aliases)
    if operator == "=":
        read,rhs = _pair(raw,rhs,"-")
        read_matrix,read_index = _array(read,pointers)
        read_lda = _index(raw,read_index,row,col2,aliases)
        if read_matrix.get_usr() != matrix2.get_usr() or read_lda.get_usr() != lda2.get_usr():
            raise PlanRejected("memory_shape", "assignment must read exactly the updated matrix element")
    elif operator != "-=":
        raise PlanRejected("kernel_shape", "requires matrix -= scalar*vector")
    ss, ve2 = _pair(raw, rhs, "*")
    if _unwrap(ve2).kind == clang.CursorKind.DECL_REF_EXPR and _unwrap(ve2).referenced.get_usr() == acc.get_usr():
        ss,ve2 = ve2,ss
    _ref(ss, acc.get_usr())
    vector2, vi = _array(ve2,pointers)
    _vector_index(raw,vi,col2,aliases)
    if matrix.get_usr() != matrix2.get_usr() or vector.get_usr() != vector2.get_usr() or lda.get_usr() != lda2.get_usr():
        raise PlanRejected("memory_shape", "dot and update must use the same matrix and vector")
    roles = (matrix, vector, rows, lda, start, upper, gamma)
    if len({n.get_usr() for n in roles}) != 7:
        raise PlanRejected("parameter_shape", "all seven parameter roles must be distinct")
    if any(p.type.is_volatile_qualified() or (p not in (matrix,vector) and p.type.get_canonical().kind not in {clang.TypeKind.INT,clang.TypeKind.FLOAT,clang.TypeKind.DOUBLE}) for p in params):
        raise PlanRejected('parameter_shape','additional parameters must be nonvolatile int/float/double values')
    expressions=tuple((name,_value_expression(node,aliases)) for name,node in zip(('rows','lda','start','n','gamma'),roles[2:]))
    return LeadingShape(fn.spelling, *(n.spelling for n in roles), tuple(n.spelling for n in params), outer.extent.start.offset, outer.extent.end.offset, body[1].extent.start.offset, fn.location.offset,
                        scalar_type="float" if acc.type.kind==clang.TypeKind.FLOAT else "double",
                        parameter_types=tuple((p.spelling,'int' if p.type.get_canonical().kind==clang.TypeKind.INT else 'float' if p.type.get_canonical().kind==clang.TypeKind.FLOAT else 'double' if p.type.get_canonical().kind==clang.TypeKind.DOUBLE else 'pointer') for p in params),
                        role_expressions=expressions,
                        local_integer_expressions=tuple(_value_expression(initial,function_aliases) for initial in function_aliases.values() if initial.type.get_canonical().kind==clang.TypeKind.INT))


def _phase_expression(raw,node,shape,row,col,aliases,pointers):
    node = _unwrap(node)
    if node.kind in {clang.CursorKind.FLOATING_LITERAL,clang.CursorKind.INTEGER_LITERAL}:
        return
    if node.kind == clang.CursorKind.DECL_REF_EXPR:
        _value_expression(node,aliases)
        return
    if node.kind == clang.CursorKind.ARRAY_SUBSCRIPT_EXPR:
        base,index = _array(node,pointers)
        if base.spelling == shape.matrix:
            if _index(raw,index,row,col,aliases).spelling == shape.lda:
                return
        elif base.spelling == shape.vector:
            _vector_index(raw,index,col,aliases)
            return
    children = list(node.get_children())
    if node.kind == clang.CursorKind.UNARY_OPERATOR and len(children)==1 and next(node.get_tokens()).spelling in {"+","-"}:
        _phase_expression(raw,children[0],shape,row,col,aliases,pointers)
        return
    if node.kind == clang.CursorKind.BINARY_OPERATOR and len(children)==2 and _operator_between(raw,node,*children) in {"+","-","*","/"}:
        for child in children:
            _phase_expression(raw,child,shape,row,col,aliases,pointers)
        return
    raise PlanRejected("context_expression","surrounding phases require pure arithmetic on the same active elements")


def _validate_phase(raw,outer,shape,aliases):
    """Bounded surrounding row passes, with no writes to kernel bindings."""
    aliases,pointers = dict(aliases),{}
    row,_,rows,body = _loop(raw,outer,outer=True,aliases=aliases)
    if rows.spelling != shape.rows or not body:
        raise PlanRejected("context_geometry","surrounding phases must cover the same rows")
    _declarations(raw,body[:-1],aliases,pointers,row=row)
    col,start,upper,updates = _loop(raw,body[-1],aliases=aliases)
    if (start.spelling,upper.spelling) != (shape.start,shape.upper) or not updates:
        raise PlanRejected("context_geometry","surrounding phases must cover the same active interval")
    for update in updates:
        update = _unwrap(update)
        children = list(update.get_children())
        if update.kind not in {clang.CursorKind.BINARY_OPERATOR,clang.CursorKind.COMPOUND_ASSIGNMENT_OPERATOR} or len(children)!=2:
            raise PlanRejected("context_statement","surrounding phase requires elementwise assignments")
        if _operator_between(raw,update,*children) not in {"=","+=","-=","*=","/="}:
            raise PlanRejected("context_statement","unsupported surrounding assignment")
        base,index = _array(children[0],pointers)
        if base.spelling != shape.matrix or _index(raw,index,row,col,aliases).spelling != shape.lda:
            raise PlanRejected("context_memory","surrounding phases may update only the same matrix elements")
        _phase_expression(raw,children[1],shape,row,col,aliases,pointers)


def _discover_legacy_shapes(source):
    from dataclasses import replace
    fn,params,statements,raw = _function_context(source)
    aliases, loops, snapshots, found = {},[],{},[]
    failure = None
    for index,statement in enumerate(statements):
        if statement.kind == clang.CursorKind.DECL_STMT:
            _declarations(raw,[statement],aliases,{})
        elif statement.kind == clang.CursorKind.FOR_STMT:
            loops.append(statement)
            snapshots[statement.extent.start.offset] = dict(aliases)
            try:
                found.append(_analyze_outer(raw,fn,params,statement,aliases))
            except PlanRejected as exc:
                failure = exc
        elif statement.kind == clang.CursorKind.RETURN_STMT and not list(statement.get_children()) and index==len(statements)-1:
            pass
        else:
            raise PlanRejected("function_context","requires immutable bounds and sequential bounded row phases")
    if not found:
        raise failure or PlanRejected("kernel_shape","no complete row dot/update kernel found")
    core_offsets = {s.loop_offset for s in found}
    valid = []
    for shape in found:
        roles = (shape.matrix,shape.vector,shape.rows,shape.lda,shape.start,shape.upper,shape.gamma)
        if any((s.matrix,s.vector,s.rows,s.lda,s.start,s.upper,s.gamma)!=roles for s in found):
            raise PlanRejected("context_geometry","all embedded row kernels must share the same parameter roles")
        for loop in loops:
            if loop.extent.start.offset not in core_offsets:
                _validate_phase(raw,loop,shape,snapshots[loop.extent.start.offset])
        valid.append(replace(shape,embedded=len(loops)>1,context_loops=len(loops)-1,
            local_integer_expressions=tuple(_value_expression(initial,aliases) for initial in aliases.values()
                if initial.type.get_canonical().kind==clang.TypeKind.INT)))
    return tuple(valid)


def _discover_shapes(source):
    from dataclasses import replace
    from .row_kernel_ir import legacy_ir, discover_extended_shapes
    try:
        shapes = _discover_legacy_shapes(source)
    except PlanRejected:
        return discover_extended_shapes(source)
    return tuple(replace(s,kernel_ir=legacy_ir(s)) for s in shapes)


def analyze_leading_vectors(source: str, *, loop_offset=None) -> LeadingShape:
    shapes = _discover_shapes(source)
    if loop_offset is not None:
        shapes = tuple(s for s in shapes if s.loop_offset==loop_offset)
    if len(shapes)!=1:
        raise PlanRejected("ambiguous_loop","select one discovered row kernel by its byte offset")
    return shapes[0]


def discover_leading_vectors_plans(source: str) -> tuple[LeadingVectorsPlan, ...]:
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    return tuple(LeadingVectorsPlan(numeric_config(s.scalar_type)["template"],digest,s.loop_offset,s.node_offset) for s in _discover_shapes(source))


def extract_leading_kernel(source,plan):
    """Owned verification copy; original context is retained in the candidate."""
    shape = analyze_leading_vectors(source,loop_offset=plan.loop_offset)
    fn,params,statements,raw = _function_context(source)
    body = next(n for n in fn.get_children() if n.kind==clang.CursorKind.COMPOUND_STMT)
    declarations = []
    for statement in statements:
        if statement.extent.start.offset >= shape.loop_offset:
            break
        if statement.kind==clang.CursorKind.DECL_STMT:
            declarations.append(_text(raw,statement))
    header = raw[fn.extent.start.offset:body.extent.start.offset].decode()
    return header+"{\n"+"\n".join(declarations)+"\n"+raw[shape.loop_offset:shape.end_offset].decode()+"\n}\n"


def build_leading_vectors_candidate(source: str, plan: LeadingVectorsPlan) -> str:
    from dataclasses import asdict
    plan = parse_leading_vectors_plan(asdict(plan))
    raw = source.encode("utf-8")
    if hashlib.sha256(raw).hexdigest() != plan.source_sha256:
        raise PlanRejected("stale_source", "source changed after discovery")
    s = analyze_leading_vectors(source,loop_offset=plan.loop_offset)
    config = numeric_config(s.scalar_type)
    if plan.template_id != config["template"]:
        raise PlanRejected("type_mismatch","plan precision differs from the recognized kernel")
    W = config["width"]
    if (plan.loop_offset, plan.node_offset) != (s.loop_offset, s.node_offset):
        raise PlanRejected("ambiguous_node", "leading-vector loop offsets do not match")
    from .row_kernel_codegen import generate_row_candidate
    return generate_row_candidate(source,s,"MVV")


def _legacy_mvv_candidate(source, s, config, W):
    # Historical generator retained for the standalone factor experiment.
    raw = source.encode("utf-8")
    prefix = f"isac_mvv_{s.loop_offset}_"
    while re.search(r"\b" + re.escape(prefix) + r"\w*", source):
        prefix += "x_"
    role_values = (s.matrix, s.vector, s.rows, s.lda, s.start, s.upper, s.gamma)
    a, v, rows, lda, lo, n, gamma = (f"MVVROLE{i}" for i in range(7))
    fallback_fragment = raw[s.loop_offset:s.end_offset].decode("utf-8")
    original = "MVVORIGINAL"
    # Short/oversized/overlapping inputs use the exact original loop. All buffer
    # extents below are bounds on owned stack storage, not promises about callers.
    code = f"""{{
    // ISAC_MVV_POLICY: {s.scalar_type}; atol={config['atol']} rtol={config['rtol']}; compile with -mavx2 -ffp-contract=off
    bool Pfast = {rows} >= 2 && {lda} > 0 && {lo} >= 0 && {lo} < {n}
        && {n} <= {lda} && {n} <= {MAX_COLUMNS} && {n} - {lo} >= {2*W}
        && static_cast<long long>({rows}) * {lda} <= {2147483647-W}LL;
    if (Pfast) {{
        const auto Pa = reinterpret_cast<std::uintptr_t>({a});
        const auto Pv = reinterpret_cast<std::uintptr_t>({v});
        const auto Pab = static_cast<std::uintptr_t>({rows}) * {lda} * sizeof(double);
        const auto Pvb = static_cast<std::uintptr_t>({n}) * sizeof(double);
        Pfast = Pa <= UINTPTR_MAX - Pab && Pv <= UINTPTR_MAX - Pvb
            && (Pa + Pab <= Pv || Pv + Pvb <= Pa);
    }}
    if (Pfast) {{
        /* ISAC_MVV_FAST_PATH */
        const int Plen = {n} - {lo};
        const int Pbase = (reinterpret_cast<std::uintptr_t>({a}) % 32) / sizeof(double);
        int Pg = {lda}, Pw = {W};
        while (Pw != 0) {{ const int Pt = Pg % Pw; Pg = Pw; Pw = Pt; }}
        const int Pperiod = {W} / Pg;
        const int Pcount = {rows} < Pperiod ? {rows} : Pperiod;
        alignas(32) double Pleaders[{W}][{MAX_COLUMNS + 2*W}];
        int Pleft[{W}], Pwidth[{W}];
        int Pslot[{W}] = {{0}};
        /* ISAC_MVV_PREPARE */
        for (int Pt = 0; Pt < Pcount; ++Pt) {{
            const int Ps = (Pbase + (Pt * ({lda} % {W})) + ({lo} % {W})) % {W};
            Pslot[Ps] = Pt;
            Pleft[Pt] = Ps;
            Pwidth[Pt] = ((Ps + Plen + {W-1}) / {W}) * {W};
            for (int Pj = 0; Pj < Pwidth[Pt]; ++Pj)
                Pleaders[Pt][Pj] = (Pj >= Ps && Pj < Ps + Plen) ? {v}[{lo} + Pj - Ps] : 0.0;
        }}
        for (int Pr = 0; Pr < {rows}; ++Pr) {{
            const int Pbegin = Pr * {lda} + {lo};
            const int Pend = Pr * {lda} + {n};
            const int Ps = (Pbase + (Pr % {W}) * ({lda} % {W}) + ({lo} % {W})) % {W};
            const int Pt = Pslot[Ps];
            const int Porigin = Pbegin - Pleft[Pt];
            __m256d Psum = _mm256_setzero_pd();
            /* ISAC_MVV_DOT */
            for (int Pj = 0; Pj < Pwidth[Pt]; Pj += {W}) {{
                const int Pidx = Porigin + Pj;
                __m256d Px;
                if (Pidx >= Pbegin && Pidx + {W} <= Pend) {{
                    Px = _mm256_load_pd({a} + Pidx);
                }} else {{
                    alignas(32) double Pedge[{W}] = {{0}};
                    for (int Pl = 0; Pl < {W}; ++Pl)
                        if (Pidx + Pl >= Pbegin && Pidx + Pl < Pend) Pedge[Pl] = {a}[Pidx + Pl];
                    Px = _mm256_load_pd(Pedge);
                }}
                Psum = _mm256_add_pd(Psum, _mm256_mul_pd(Px, _mm256_load_pd(Pleaders[Pt] + Pj)));
            }}
            alignas(32) double Plane[{W}];
            _mm256_store_pd(Plane, Psum);
            const double Pscalar = {"((Plane[0]+Plane[1])+(Plane[2]+Plane[3]))" if W==4 else "(((Plane[0]+Plane[1])+(Plane[2]+Plane[3]))+((Plane[4]+Plane[5])+(Plane[6]+Plane[7])))"} * {gamma};
            const __m256d Pscale = _mm256_set1_pd(Pscalar);
            /* ISAC_MVV_UPDATE */
            for (int Pj = 0; Pj < Pwidth[Pt]; Pj += {W}) {{
                const int Pidx = Porigin + Pj;
                const __m256d Pdelta = _mm256_mul_pd(Pscale, _mm256_load_pd(Pleaders[Pt] + Pj));
                if (Pidx >= Pbegin && Pidx + {W} <= Pend) {{
                    _mm256_store_pd({a} + Pidx, _mm256_sub_pd(_mm256_load_pd({a} + Pidx), Pdelta));
                }} else {{
                    alignas(32) double Pedge[{W}] = {{0}};
                    for (int Pl = 0; Pl < {W}; ++Pl)
                        if (Pidx + Pl >= Pbegin && Pidx + Pl < Pend) Pedge[Pl] = {a}[Pidx + Pl];
                    _mm256_store_pd(Pedge, _mm256_sub_pd(_mm256_load_pd(Pedge), Pdelta));
                    for (int Pl = 0; Pl < {W}; ++Pl)
                        if (Pidx + Pl >= Pbegin && Pidx + Pl < Pend) {a}[Pidx + Pl] = Pedge[Pl];
                }}
            }}
        }}
    }} else {{
        /* ISAC_MVV_FALLBACK */
        {original}
    }}
}}"""
    # Substitute once so source identifiers and comments are never recursively
    # interpreted as generator placeholders.
    if s.scalar_type=="float":
        code = re.sub(r"\bdouble\b","float",code).replace("__m256d","__m256").replace("_pd(","_ps(")
    def substitute(match):
        if match.group(1) == "MVVORIGINAL":
            return fallback_fragment
        if match.group(2) is not None:
            return prefix + match.group(2)
        return role_values[int(match.group(3))]
    code = re.sub(r"\b(P([A-Za-z]\w*)|MVVROLE([0-6])|MVVORIGINAL)\b", substitute, code)
    candidate = raw[:s.loop_offset] + code.encode("utf-8") + raw[s.end_offset:]
    return "#include <immintrin.h>\n#include <cstdint>\n" + candidate.decode("utf-8")
