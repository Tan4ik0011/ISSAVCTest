"""Lossless row-region discovery in real translation units.

Only a complete row loop is replaced. Surrounding calls, checks, declarations,
other functions and return values stay in the original translation unit.
"""
from __future__ import annotations
from dataclasses import asdict
from pathlib import Path
import re
import clang.cindex as c
from .analyzer import setup_clang
from .checked_transformations import PlanRejected
from .numeric_discovery import FUNCTIONS, _qualified, _unwrap, _op
from .row_kernel_ir import discover_extended_shapes
from .row_kernel_codegen import generate_row_candidate, HEADER
from .numeric_dot_regions import discover_dot_shape,generate_dot_candidate


def owned_parameter_roots(fn,shape,raw):
    """Prove the region still uses the caller's independent owned buffers."""
    names={shape.kernel_ir.matrix.parameter,shape.kernel_ir.vector.parameter}
    roots={p.get_usr() for p in fn.get_arguments() if p.spelling in names}
    if len(roots)!=2:return False
    def references(node):
        return node.kind==c.CursorKind.DECL_REF_EXPR and node.referenced and node.referenced.get_usr() in roots
    def contains(node):return bool(references(node)) or any(contains(ch) for ch in node.get_children())
    def safe(node):
        children=list(node.get_children());kind=node.kind
        if kind in {c.CursorKind.ASM_STMT,getattr(c.CursorKind,'MS_ASM_STMT',c.CursorKind.ASM_STMT)}:return False
        if kind in {c.CursorKind.BINARY_OPERATOR,c.CursorKind.COMPOUND_ASSIGNMENT_OPERATOR} and len(children)==2:
            if references(_unwrap(children[0])) and (kind==c.CursorKind.COMPOUND_ASSIGNMENT_OPERATOR or _op(node,raw)=='='):return False
        if kind in {c.CursorKind.CXX_REINTERPRET_CAST_EXPR,c.CursorKind.CXX_STATIC_CAST_EXPR,c.CursorKind.CXX_CONST_CAST_EXPR,c.CursorKind.CXX_DYNAMIC_CAST_EXPR,c.CursorKind.CSTYLE_CAST_EXPR} and contains(node):return False
        if kind==c.CursorKind.UNARY_OPERATOR and children:
            tokens=[t.spelling for t in node.get_tokens()]
            if references(_unwrap(children[0])) and any(t in {'&','++','--'} for t in tokens):return False
        if kind==c.CursorKind.VAR_DECL and node.type.get_canonical().kind in {c.TypeKind.LVALUEREFERENCE,c.TypeKind.RVALUEREFERENCE} and contains(node):return False
        if kind==c.CursorKind.CALL_EXPR and node.referenced:
            arguments=list(node.get_arguments());formal=list(node.referenced.get_arguments())
            for arg,param in zip(arguments,formal):
                if param.type.get_canonical().kind in {c.TypeKind.LVALUEREFERENCE,c.TypeKind.RVALUEREFERENCE} and contains(arg):return False
        return all(safe(ch) for ch in children)
    return safe(fn)


def discover_row_regions(path, context, *, function_usr=None):
    setup_clang()
    path=Path(path).resolve();raw=path.read_bytes();source=raw.decode('utf-8')
    unit=c.Index.create().parse(str(path),args=[*context.arguments,'-working-directory',context.directory])
    errors=[str(d) for d in unit.diagnostics if d.severity>=c.Diagnostic.Error]
    if errors: return [], [{'reason':'parse_failed','detail':errors[:3]}]
    regions=[];refusals=[]
    def walk(node,fn=None):
        if node.location.file and Path(str(node.location.file)).resolve()!=path:return
        if node.kind in FUNCTIONS:
            fn=node
        if node.kind==c.CursorKind.FOR_STMT and fn is not None:
            if function_usr is None or fn.get_usr()==function_usr:
                try:
                    # Macro expansions do not have a lossless source interval.
                    tokens=list(node.get_tokens())
                    if not tokens or tokens[0].spelling!='for' or raw[node.extent.start.offset:node.extent.start.offset+3]!=b'for':
                        raise PlanRejected('macro_region','literal source loop required')
                    family='rows'
                    try:shape,=discover_extended_shapes(source,context=(fn,list(fn.get_arguments()),[node],raw),region=True)
                    except PlanRejected:
                        shape=discover_dot_shape(fn,node,raw);family='dot'
                    # Refuse translation-unit observables affected by inserting
                    # headers or moving source line positions, just like hints.
                    if re.search(r'\b(?:__LINE__|__COUNTER__|__INCLUDE_LEVEL__|__BASE_FILE__|__builtin_LINE|__builtin_COLUMN|source_location|ISAC_NUMERIC_ORIGINAL)\b',source):
                        raise PlanRejected('source_observable','source position or reserved macro is observable')
                    if fn.kind!=c.CursorKind.FUNCTION_DECL:
                        raise PlanRejected('method_region','method/template environment requires additional proof')
                    regions.append({'shape':shape,'function_usr':fn.get_usr(),'function':_qualified(fn),'line':node.location.line,
                                    'owned_parameter_roots':owned_parameter_roots(fn,shape,raw),'family':family})
                    return # Do not offer overlapping inner regions.
                except (PlanRejected,ValueError) as exc:
                    refusals.append({'function':_qualified(fn),'loop_offset':node.extent.start.offset,'line':node.location.line,
                                     'reason':getattr(exc,'code','kernel_shape'),'detail':str(exc)})
        for child in node.get_children():walk(child,fn)
    walk(unit.cursor)
    return regions,refusals


def region_candidate(source, region, variant, *, profile=None):
    if region.get('family')=='dot':return generate_dot_candidate(source,region,variant,profile)
    shape=region['shape'];generated=generate_row_candidate(source,shape,variant)
    # A build-time original path verifies the exact untouched region too.
    body=generated[len(HEADER):].encode();raw=source.encode()
    tail=len(raw)-shape.end_offset
    end=len(body)-tail if tail else len(body)
    replacement=body[shape.loop_offset:end]
    if profile is not None:
        from .row_kernel_ir import cpp,evaluate
        ir=shape.kernel_ir;values=profile['captured_scalar_values']
        expressions=[dict(shape.role_expressions)['rows'],ir.reduction_start,ir.reduction_end,ir.update_start,ir.update_end,
                     ir.matrix.row_stride,ir.matrix.column_stride,ir.matrix.offset,ir.vector.column_stride,ir.vector.offset]
        checks=[f'({cpp(e,wide=True)})=={evaluate(e,values)}LL' for e in expressions]
        checks.append(f'({shape.gamma})==static_cast<{shape.scalar_type}>({values[shape.gamma]})')
        replacement=('if ('+' && '.join(checks)+') {\n').encode()+replacement+b'\n} else {\n'+raw[shape.loop_offset:shape.end_offset]+b'\n}'
    guarded=b'\n#ifdef ISAC_NUMERIC_ORIGINAL\n'+raw[shape.loop_offset:shape.end_offset]+b'\n#else\n'+replacement+b'\n#endif\n'
    return (HEADER.encode()+raw[:shape.loop_offset]+guarded+raw[shape.end_offset:])


def region_record(region):
    shape=region['shape']
    return {'function':region['function'],'function_usr':region['function_usr'],'line':region['line'],
            'family':region.get('family','rows'),
            'loop_offset':shape.loop_offset,'end_offset':shape.end_offset,'scalar_type':shape.scalar_type,'kernel_ir':asdict(shape.kernel_ir),
            'captured_values':shape.parameter_order,'owned_parameter_roots':region['owned_parameter_roots'],
            'replacement_scope':('complete read-only dot loop' if region.get('family')=='dot' else 'complete outer row loop')+'; surrounding source preserved'}
