"""Explicit, checked phases and memory views for row dot/scale/update kernels.

This IR describes addresses, not source spellings. A reduction is completed
before its coefficient is used by any update tile.
"""
from __future__ import annotations

from dataclasses import dataclass
import clang.cindex as c
from .checked_transformations import PlanRejected, _operator_between, _text


@dataclass(frozen=True)
class MemoryView:
    parameter: str
    layout: str = "flat"
    row_stride: tuple = ("constant", 0)
    column_stride: tuple = ("constant", 1)
    offset: tuple = ("constant", 0)


@dataclass(frozen=True)
class RowKernelIR:
    matrix: MemoryView
    vector: MemoryView
    reduction_start: tuple
    reduction_end: tuple
    update_start: tuple
    update_end: tuple
    coefficient: tuple
    phases: tuple = ("dot", "scale", "update")
    reduction_order: str = "SIMD lanes; explicit type-specific tolerance"
    update_tile_elements: int = 8192


def cpp(expr, *, wide=False):
    op, *args = expr
    if op == "parameter":
        return f"static_cast<long long>({args[0]})" if wide else args[0]
    if op == "constant":
        return str(args[0]) + ("LL" if wide and type(args[0]) is int else "")
    if len(args) == 1:
        return f"({op}{cpp(args[0],wide=wide)})"
    return f"({cpp(args[0],wide=wide)} {op} {cpp(args[1],wide=wide)})"


def evaluate(expr, values):
    op, *args = expr
    if op == "parameter": return values[args[0]]
    if op == "constant": return args[0]
    a = evaluate(args[0], values)
    if len(args) == 1: return a if op == "+" else -a
    b = evaluate(args[1], values)
    return a+b if op == "+" else a-b if op == "-" else a*b


def legacy_ir(shape):
    expressions = dict(shape.role_expressions)
    return RowKernelIR(
        MemoryView(shape.matrix,row_stride=expressions["lda"]), MemoryView(shape.vector),
        expressions["start"], expressions["n"], expressions["start"], expressions["n"], expressions["gamma"])


def discover_extended_shapes(source, *, context=None, region=False):
    # Imported lazily to keep legacy recognition available independently.
    from .checked_leading_vectors import (
        LeadingShape, _function_context, _unwrap, _ref, _loop, _pair,
        _value_expression, _accumulation, _automatic, RegionValue,
    )
    fn, params, statements, raw = context or _function_context(source)
    aliases, pointers, shapes, contexts, integers = {}, {}, [], [], []
    zero, one = ("constant",0), ("constant",1)

    def expression(node, bindings, row=None, col=None):
        node = _unwrap(node)
        if node.kind == c.CursorKind.DECL_REF_EXPR:
            ref = node.referenced
            if row is not None and ref.get_usr() == row.get_usr(): return ("row",)
            if col is not None and ref.get_usr() == col.get_usr(): return ("column",)
            if isinstance(bindings.get(ref.get_usr()),RegionValue): return _value_expression(node,bindings)
            if ref.get_usr() in bindings: return expression(bindings[ref.get_usr()],bindings,row,col)
        return _value_expression(node, bindings) if node.kind != c.CursorKind.BINARY_OPERATOR else binary(node,bindings,row,col)

    def binary(node, bindings, row, col):
        children = list(node.get_children())
        if len(children)!=2: raise PlanRejected("index_shape","two operands required")
        op = _operator_between(raw,node,*children)
        if op not in {"+","-","*"}: raise PlanRejected("index_shape","only pure integer +,-,* indexes supported")
        return (op,*(expression(n,bindings,row,col) for n in children))

    def add(a,b):
        return b if a==zero else a if b==zero else ("+",a,b)

    def mul(a,b):
        return zero if zero in (a,b) else b if a==one else a if b==one else ("*",a,b)

    def linear(expr):
        if expr==("row",): return one,zero,zero
        if expr==("column",): return zero,one,zero
        if expr[0] in {"constant","parameter"}: return zero,zero,expr
        if len(expr)!=3: raise PlanRejected("index_shape","signed index terms require a separate proof")
        a,b=linear(expr[1]),linear(expr[2])
        if expr[0]=="+": return tuple(add(x,y) for x,y in zip(a,b))
        if expr[0]=="-":
            if a[0]!=zero or a[1]!=zero or b[0]!=zero or b[1]!=zero:
                raise PlanRejected("index_shape","negative induction coefficients unsupported")
            return zero,zero,expr
        if any(x!=zero for x in a[:2]) and any(x!=zero for x in b[:2]):
            raise PlanRejected("index_shape","nonlinear induction indexes unsupported")
        if any(x!=zero for x in a[:2]): return mul(a[0],b[2]),mul(a[1],b[2]),mul(a[2],b[2])
        return mul(b[0],a[2]),mul(b[1],a[2]),mul(b[2],a[2])

    def view(node,bindings,views,row,col):
        node=_unwrap(node); ch=list(node.get_children())
        if node.kind!=c.CursorKind.ARRAY_SUBSCRIPT_EXPR or len(ch)!=2:
            raise PlanRejected("memory_shape","indexed memory access required")
        base=_unwrap(ch[0])
        if base.kind==c.CursorKind.ARRAY_SUBSCRIPT_EXPR:
            parent,index=list(base.get_children()); ref=_ref(parent,parameter=not region)
            if region and ref.kind!=c.CursorKind.PARM_DECL and not isinstance(bindings.get(ref.get_usr()),RegionValue): raise PlanRejected('memory_shape','automatic boundary pointer required')
            if _unwrap(index).kind!=c.CursorKind.DECL_REF_EXPR or _ref(index).get_usr()!=row.get_usr():
                raise PlanRejected("matrix_layout","row-pointer table must be indexed by the current row")
            r,s,o=linear(expression(ch[1],bindings,row,col))
            if r!=zero: raise PlanRejected("matrix_layout","row index cannot enter row-pointer column address")
            return MemoryView(ref.spelling,"row_pointers",zero,s,o),ref
        ref=_ref(base)
        r,s,o=linear(expression(ch[1],bindings,row,col))
        if ref.get_usr() in views:
            previous,decl=views[ref.get_usr()]
            return MemoryView(previous.parameter,previous.layout,add(previous.row_stride,r),add(previous.column_stride,s),add(previous.offset,o)),decl
        if ref.kind!=c.CursorKind.PARM_DECL and not (region and isinstance(bindings.get(ref.get_usr()),RegionValue)):
            raise PlanRejected("pointer_alias","pointer must be a parameter or proved local view")
        return MemoryView(ref.spelling,"flat",r,s,o),ref

    def pointer(node,bindings,views,row):
        node=_unwrap(node); ch=list(node.get_children())
        if node.kind==c.CursorKind.DECL_REF_EXPR:
            ref=_ref(node)
            if ref.get_usr() in views: return views[ref.get_usr()]
            if ref.kind==c.CursorKind.PARM_DECL: return MemoryView(ref.spelling,column_stride=zero),ref
        if node.kind==c.CursorKind.ARRAY_SUBSCRIPT_EXPR:
            base,index=ch;ref=_ref(base,parameter=True)
            _ref(index,row.get_usr())
            return MemoryView(ref.spelling,"row_pointers",zero,zero,zero),ref
        if node.kind==c.CursorKind.UNARY_OPERATOR and _text(raw,node).lstrip().startswith("&"):
            result,ref=view(ch[0],bindings,views,row,None)
            return result,ref
        if node.kind==c.CursorKind.BINARY_OPERATOR and len(ch)==2 and _operator_between(raw,node,*ch)=="+":
            a,b=ch
            if _unwrap(b).type.get_canonical().kind==c.TypeKind.POINTER: a,b=b,a
            result,ref=pointer(a,bindings,views,row)
            r,s,o=linear(expression(b,bindings,row,None))
            if s!=zero: raise PlanRejected("pointer_alias","view cannot depend on column before column loop")
            return MemoryView(result.parameter,result.layout,add(result.row_stride,r),result.column_stride,add(result.offset,o)),ref
        raise PlanRejected("pointer_alias","unproved local pointer")

    def declarations(items,bindings,views,row=None):
        for stmt in items:
            if stmt.kind!=c.CursorKind.DECL_STMT: raise PlanRejected("kernel_shape","pure declarations required")
            for decl in stmt.get_children():
                initial=[n for n in decl.get_children() if n.kind not in {c.CursorKind.TYPE_REF,c.CursorKind.TEMPLATE_REF,c.CursorKind.NAMESPACE_REF}]; typ=decl.type.get_canonical()
                if len(initial)!=1 or typ.is_volatile_qualified() or not _automatic(decl):
                    raise PlanRejected("storage_duration","initialized automatic local required")
                if typ.kind==c.TypeKind.POINTER:
                    if typ.get_pointee().is_volatile_qualified():
                        raise PlanRejected("type","volatile pointer views are unsupported")
                    views[decl.get_usr()]=pointer(initial[0],bindings,views,row)
                elif typ.kind in {c.TypeKind.INT,c.TypeKind.FLOAT,c.TypeKind.DOUBLE}:
                    initial_expression=expression(initial[0],bindings,row,None)
                    if typ.kind==c.TypeKind.INT and row is None:integers.append(initial_expression)
                    bindings[decl.get_usr()]=initial[0]
                else: raise PlanRejected("type","unsupported local type")

    def kernel(outer,bindings,views):
        local=dict(bindings);local_views=dict(views)
        row,_,rows,body=_loop(raw,outer,outer=True,aliases=local,allow_literal_bounds=region)
        if len(body)<4: raise PlanRejected("kernel_shape","dot, scale and update phases required")
        prefix=body[:-3]; dot_loop,scale,update_loop=body[-3:]
        sums=[s for s in prefix if s.kind==c.CursorKind.DECL_STMT and len(list(s.get_children()))==1 and next(s.get_children()).type.get_canonical().kind in {c.TypeKind.FLOAT,c.TypeKind.DOUBLE}]
        if len(sums)!=1: raise PlanRejected("kernel_shape","one local reduction scalar required")
        declarations([s for s in prefix if s!=sums[0]],local,local_views,row)
        acc=next(sums[0].get_children());initial=[n for n in acc.get_children() if n.kind not in {c.CursorKind.TYPE_REF,c.CursorKind.TEMPLATE_REF,c.CursorKind.NAMESPACE_REF}]
        acc_type=acc.type.get_canonical().kind
        if acc.type.get_canonical().is_volatile_qualified() or not _automatic(acc) or len(initial)!=1 or _text(raw,_unwrap(initial[0])).strip() not in {"0","0.0","0.0f","0.0F"}:
            raise PlanRejected("seed","automatic sum initialized to zero required")
        col,start,end,dot=_loop(raw,dot_loop,aliases=local,allow_literal_bounds=region)
        if len(dot)!=1: raise PlanRejected("kernel_shape","single dot accumulation required")
        x,y=_pair(raw,_accumulation(raw,dot[0],acc),"*")
        mx,mp=view(x,local,local_views,row,col);vx,vp=view(y,local,local_views,row,col)
        if mx.row_stride==zero and mx.layout=="flat": mx,vx,mp,vp=vx,mx,vp,mp
        if vx.layout!="flat" or vx.row_stride!=zero or mx.column_stride==zero or vx.column_stride==zero:
            raise PlanRejected("matrix_layout","independent row view and shared strided vector required")
        mt=mp.type.get_canonical().get_pointee()
        if mx.layout=="row_pointers": mt=mt.get_canonical().get_pointee()
        vt=vp.type.get_canonical().get_pointee()
        if mt.is_const_qualified() or not vt.is_const_qualified() or mt.is_volatile_qualified() or vt.is_volatile_qualified() or mt.get_canonical().kind!=acc_type or vt.get_canonical().kind!=acc_type:
            raise PlanRejected("type_mismatch","writable matrix, const vector and sum must share precision")
        lhs,rhs=list(_unwrap(scale).get_children());_ref(lhs,acc.get_usr())
        op=_operator_between(raw,_unwrap(scale),lhs,rhs)
        if op=="=":
            a,b=_pair(raw,rhs,"*")
            if _unwrap(a).kind==c.CursorKind.DECL_REF_EXPR and _ref(a).get_usr()==acc.get_usr(): rhs=b
            else: _ref(b,acc.get_usr());rhs=a
        elif op!="*=": raise PlanRejected("scale_shape","multiplicative scaling required")
        gamma=_ref(rhs); coefficient=_value_expression(rhs,local)
        if gamma.type.get_canonical().kind!=acc_type: raise PlanRejected("type_mismatch","coefficient precision differs")
        uc,us,ue,updates=_loop(raw,update_loop,aliases=local,allow_literal_bounds=region)
        if len(updates)!=1: raise PlanRejected("update","one update required")
        stmt=_unwrap(updates[0]);lhs,rhs=list(stmt.get_children());op=_operator_between(raw,stmt,lhs,rhs)
        um,ump=view(lhs,local,local_views,row,uc)
        if op=="=":
            read,rhs=_pair(raw,rhs,"-")
            if view(read,local,local_views,row,uc)[0]!=um: raise PlanRejected("update","updated element must be read unchanged")
        elif op!="-=": raise PlanRejected("update","subtractive projection update required")
        a,b=_pair(raw,rhs,"*")
        if _unwrap(b).kind==c.CursorKind.DECL_REF_EXPR and _ref(b).get_usr()==acc.get_usr(): a,b=b,a
        _ref(a,acc.get_usr());uv,uvp=view(b,local,local_views,row,uc)
        if um!=mx or uv!=vx: raise PlanRejected("memory_shape","dot and update views must match")
        ir=RowKernelIR(mx,vx,_value_expression(start,local),_value_expression(end,local),_value_expression(us,local),_value_expression(ue,local),coefficient)
        if not region and any(p.type.is_volatile_qualified() or (p not in (mp,vp) and p.type.get_canonical().kind not in {c.TypeKind.INT,c.TypeKind.FLOAT,c.TypeKind.DOUBLE}) for p in params):
            raise PlanRejected("parameter_shape","only two data pointers and primitive scalar parameters supported")
        # lda remains the physical pitch for flat row/column-major layouts.
        pitch=mx.row_stride if mx.row_stride not in {zero,one} else mx.column_stride
        roles=[("rows",_value_expression(rows,local)),("start",ir.reduction_start),("n",ir.reduction_end),("gamma",coefficient)]
        lda=cpp(pitch)
        if pitch not in {zero,one}: roles.insert(1,("lda",pitch))
        dimensions=[e for name,e in roles if name!="gamma"]
        if not region and len(set(dimensions))!=len(dimensions):
            raise PlanRejected("parameter_shape","dimension roles must vary independently")
        def scalar_address(e):
            if e[0]=="constant":
                if type(e[1]) is not int or abs(e[1])>1048576: raise PlanRejected("index_shape","bounded integer address constants required")
            elif e[0]=="parameter":
                if dict((p.spelling,p.type.kind) for p in params).get(e[1])!=c.TypeKind.INT: raise PlanRejected("index_shape","integer address parameters required")
            elif e[0] in {"+","-","*"} and len(e)==3:
                if e[0]=="*" and e[1][0]!="constant" and e[2][0]!="constant": raise PlanRejected("index_shape","nonlinear address coefficients require a separate overflow proof")
                scalar_address(e[1]);scalar_address(e[2])
            else: raise PlanRejected("index_shape","unsupported address expression")
        for e in (mx.row_stride,mx.column_stride,mx.offset,vx.column_stride,vx.offset): scalar_address(e)
        return LeadingShape(fn.spelling,mp.spelling,vp.spelling,rows.spelling,lda,start.spelling,end.spelling,gamma.spelling,
            tuple(p.spelling for p in params),outer.extent.start.offset,outer.extent.end.offset,dot_loop.extent.start.offset,fn.location.offset,
            scalar_type="float" if acc_type==c.TypeKind.FLOAT else "double",
            parameter_types=tuple((p.spelling,"int" if p.type.get_canonical().kind==c.TypeKind.INT else "float" if p.type.get_canonical().kind==c.TypeKind.FLOAT else "double" if p.type.get_canonical().kind==c.TypeKind.DOUBLE else "pointer") for p in params),
            role_expressions=tuple(roles),kernel_ir=ir)

    def validate_context(outer,bindings,views,shape):
        local=dict(bindings);local_views=dict(views)
        row,_,rows,body=_loop(raw,outer,outer=True,aliases=local)
        if _value_expression(rows,local)!=dict(shape.role_expressions)['rows']:
            raise PlanRejected('context_geometry','surrounding passes must use the same rows')
        declarations(body[:-1],local,local_views,row)
        col,start,end,items=_loop(raw,body[-1],aliases=local)
        interval=(_value_expression(start,local),_value_expression(end,local))
        if interval not in {(shape.kernel_ir.reduction_start,shape.kernel_ir.reduction_end),(shape.kernel_ir.update_start,shape.kernel_ir.update_end)}:
            raise PlanRejected('context_geometry','surrounding pass requires a proved active interval')
        def pure(node):
            node=_unwrap(node);ch=list(node.get_children())
            if node.kind==c.CursorKind.ARRAY_SUBSCRIPT_EXPR:
                if view(node,local,local_views,row,col)[0] not in (shape.kernel_ir.matrix,shape.kernel_ir.vector):
                    raise PlanRejected('context_memory','surrounding reads require a proved view')
            elif node.kind==c.CursorKind.BINARY_OPERATOR and len(ch)==2 and _operator_between(raw,node,*ch) in {'+','-','*','/'}:
                for n in ch:pure(n)
            else:_value_expression(node,local)
        if not items:raise PlanRejected('context_expression','surrounding pass is empty')
        for item in items:
            item=_unwrap(item);ch=list(item.get_children())
            if len(ch)!=2 or _operator_between(raw,item,*ch) not in {'=','+=','-=','*='} or view(ch[0],local,local_views,row,col)[0]!=shape.kernel_ir.matrix:
                raise PlanRejected('context_expression','only elementwise matrix writes may surround the kernel')
            pure(ch[1])

    def condition(node,bindings):
        node=_unwrap(node);ch=list(node.get_children())
        if node.kind==c.CursorKind.BINARY_OPERATOR and len(ch)==2 and _operator_between(raw,node,*ch) in {"<",">","<=",">=","==","!=","&&","||"}:
            for n in ch: condition(n,bindings)
        else: _value_expression(node,bindings)

    def walk(items,bindings,views):
        for stmt in items:
            if stmt.kind==c.CursorKind.DECL_STMT: declarations([stmt],bindings,views)
            elif stmt.kind==c.CursorKind.IF_STMT:
                ch=list(stmt.get_children());condition(ch[0],bindings)
                for branch in ch[1:]:
                    walk(list(branch.get_children()) if branch.kind==c.CursorKind.COMPOUND_STMT else [branch],dict(bindings),dict(views))
            elif stmt.kind==c.CursorKind.RETURN_STMT and not list(stmt.get_children()): pass
            elif stmt.kind==c.CursorKind.FOR_STMT:
                try:shapes.append(kernel(stmt,bindings,views))
                except PlanRejected:contexts.append((stmt,dict(bindings),dict(views)))
            else: raise PlanRejected("function_context","only pure declarations, scalar guards and complete kernels supported")
    if region:
        # The complete region has no calls or writes to these captured values.
        # Declarations elsewhere may compute them with arbitrary preparation;
        # generated expressions read the actual values on entry.
        def refs(node):
            if node.kind==c.CursorKind.DECL_REF_EXPR and node.referenced:
                yield node.referenced
            for child in node.get_children(): yield from refs(child)
        boundary={p.get_usr():RegionValue(p) for p in params}
        for stmt in statements:
            for ref in refs(stmt):
                if ref.kind==c.CursorKind.VAR_DECL and ref.semantic_parent.kind not in {c.CursorKind.TRANSLATION_UNIT,c.CursorKind.NAMESPACE} and _automatic(ref) and ref.extent.start.offset<stmt.extent.start.offset:
                    boundary[ref.get_usr()]=RegionValue(ref)
                    if all(p.get_usr()!=ref.get_usr() for p in params): params.append(ref)
            shapes.append(kernel(stmt,boundary,{}))
        return tuple(shapes)
    walk(statements,aliases,pointers)
    if not shapes: raise PlanRejected("kernel_shape","no supported dot/update region")
    if len(shapes)!=1: raise PlanRejected("ambiguous_loop","one extended kernel per function required")
    for stmt,bindings,views in contexts:validate_context(stmt,bindings,views,shapes[0])
    from dataclasses import replace
    return (replace(shapes[0],embedded=True,context_loops=len(contexts),local_integer_expressions=tuple(integers)),)
