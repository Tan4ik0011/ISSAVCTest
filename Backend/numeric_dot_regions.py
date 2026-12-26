"""Typed, read-only dot phase over standard fixed contiguous arrays.

The whole function must be exactly seed, dot, return. This library model is
limited to std::array<float/double,N>; arbitrary overloaded indexing is refused.
"""
from dataclasses import dataclass
from pathlib import Path
import re
import clang.cindex as c
from .numeric_discovery import _unwrap,_op
from .checked_leading_vectors import _automatic,numeric_config
from .checked_transformations import PlanRejected
from .row_kernel_ir import MemoryView
from .row_kernel_codegen import HEADER


@dataclass(frozen=True)
class DotKernelIR:
    matrix: MemoryView
    vector: MemoryView
    reduction_start: tuple
    reduction_end: tuple
    phases: tuple=('dot',)
    immutable_inputs: bool=True
    reduction_order: str='SIMD lanes; type-specific tolerance'


@dataclass(frozen=True)
class DotShape:
    function: str
    parameter_order: tuple
    parameter_types: tuple
    loop_offset: int
    end_offset: int
    function_offset: int
    scalar_type: str
    kernel_ir: DotKernelIR
    accumulator: str
    array_extents: tuple
    pure_library_callees: tuple


def array_type(typ):
    match=re.fullmatch(r'(?:const\s+)?std::array<\s*(float|double)\s*,\s*(\d+)\s*>\s*&',typ)
    if not match:return None
    size=int(match[2])
    return (match[1],size) if 0<size<=65536 else None


def discover_dot_shape(fn,loop,raw):
    bodies=[n for n in fn.get_children() if n.kind==c.CursorKind.COMPOUND_STMT]
    if len(bodies)!=1:raise PlanRejected('dot_function','one defined function body required')
    statements=list(bodies[0].get_children())
    if len(statements)!=3 or statements[0].kind!=c.CursorKind.DECL_STMT or statements[1]!=loop or statements[2].kind!=c.CursorKind.RETURN_STMT:
        raise PlanRejected('dot_function','requires a complete seed/dot/return function')
    declarations=list(statements[0].get_children())
    if len(declarations)!=1:raise PlanRejected('dot_seed','one reduction scalar required')
    acc=declarations[0];dtype=acc.type.get_canonical()
    if dtype.kind not in {c.TypeKind.FLOAT,c.TypeKind.DOUBLE} or dtype.is_volatile_qualified() or not _automatic(acc):
        raise PlanRejected('dot_type','automatic FP32/FP64 reduction required')
    initial=[n for n in acc.get_children() if n.kind not in {c.CursorKind.TYPE_REF,c.CursorKind.NAMESPACE_REF}]
    if len(initial)!=1 or raw[_unwrap(initial[0]).extent.start.offset:_unwrap(initial[0]).extent.end.offset].strip() not in {b'0',b'0.0',b'0.0f',b'0.0F'}:
        raise PlanRejected('dot_seed','zero seed required')
    params=list(fn.get_arguments());arrays={}
    for param in params:
        array=array_type(param.type.get_canonical().spelling)
        if array:arrays[param.get_usr()]=(param,array)
    if len(arrays)!=2 or len(params)!=3 or fn.result_type.get_canonical().kind!=dtype.kind or fn.type.is_function_variadic():
        raise PlanRejected('dot_parameters','two fixed arrays, one int bound, matching scalar return required')
    children=list(loop.get_children())
    if len(children)!=4:raise PlanRejected('dot_loop','canonical for required')
    init,cond,inc,body=children;inds=list(init.get_children())
    if init.kind!=c.CursorKind.DECL_STMT or len(inds)!=1:raise PlanRejected('dot_loop','one declared int induction required')
    induction=inds[0];seed=list(induction.get_children())
    if induction.type.get_canonical().kind!=c.TypeKind.INT or induction.type.get_canonical().is_volatile_qualified() or not _automatic(induction) or len(seed)!=1 or raw[seed[0].extent.start.offset:seed[0].extent.end.offset].strip()!=b'0':
        raise PlanRejected('dot_loop','forward int induction from zero required')
    def ref(node,usr):
        node=_unwrap(node)
        if node.kind!=c.CursorKind.DECL_REF_EXPR or not node.referenced or node.referenced.get_usr()!=usr:
            raise PlanRejected('dot_expression','direct checked reference required')
    pair=list(cond.get_children())
    if len(pair)!=2 or _op(cond,raw)!='<':raise PlanRejected('dot_loop','strict upper bound required')
    ref(pair[0],induction.get_usr());end=_unwrap(pair[1])
    if end.kind!=c.CursorKind.DECL_REF_EXPR or not end.referenced or end.referenced.kind!=c.CursorKind.PARM_DECL:
        raise PlanRejected('dot_bound','bound parameter required')
    bound=end.referenced;bt=bound.type.get_canonical()
    if bt.kind==c.TypeKind.LVALUEREFERENCE:bt=bt.get_pointee().get_canonical()
    if bt.kind!=c.TypeKind.INT or bt.is_volatile_qualified():raise PlanRejected('dot_bound','nonvolatile int value/reference required')
    if re.sub(r'\s','',raw[inc.extent.start.offset:inc.extent.end.offset].decode()) not in {induction.spelling+'++','++'+induction.spelling}:
        raise PlanRejected('dot_loop','unit increment required')
    items=list(body.get_children()) if body.kind==c.CursorKind.COMPOUND_STMT else [body]
    if len(items)!=1:raise PlanRejected('dot_expression','one accumulation required')
    stmt=_unwrap(items[0]);parts=list(stmt.get_children())
    if len(parts)!=2 or _op(stmt,raw)!='+=':raise PlanRejected('dot_expression','sum += product required')
    ref(parts[0],acc.get_usr());product=_unwrap(parts[1]);operands=list(product.get_children())
    if len(operands)!=2 or _op(product,raw)!='*':raise PlanRejected('dot_expression','one typed product required')
    callees=set()
    def access(node):
        node=_unwrap(node)
        if node.kind!=c.CursorKind.CALL_EXPR or not node.referenced or node.referenced.spelling!='operator[]':
            raise PlanRejected('dot_memory','standard array indexing required')
        args=list(node.get_arguments())
        if len(args)!=2:raise PlanRejected('dot_memory','one array and one index required')
        obj=_unwrap(args[0]);index=_unwrap(args[1])
        if obj.kind!=c.CursorKind.DECL_REF_EXPR or obj.referenced.get_usr() not in arrays:
            raise PlanRejected('dot_memory','fixed array parameter required')
        ref(index,induction.get_usr());param,array=arrays[obj.referenced.get_usr()]
        if node.type.get_canonical().kind!=dtype.kind or array[0]!=('float' if dtype.kind==c.TypeKind.FLOAT else 'double'):
            raise PlanRejected('dot_type','mixed precision unsupported')
        # Canonical std::array of primitive FP has standard contiguous storage
        # and an effect-free subscript on the bounded fast path.
        if (not node.referenced.get_usr().startswith('c:@N@std@S@array>')
                or not c.conf.lib.clang_Location_isInSystemHeader(node.referenced.location)
                or Path(str(node.referenced.location.file)).name!='array'):
            raise PlanRejected('dot_memory','unproved overloaded accessor')
        callees.add(node.referenced.get_usr());return param.spelling,array[1]
    left,ls=access(operands[0]);right,rs=access(operands[1])
    if left==right:raise PlanRejected('dot_memory','two independent parameter views required')
    returned=list(statements[2].get_children())
    if len(returned)!=1:raise PlanRejected('dot_return','scalar return required')
    ref(returned[0],acc.get_usr())
    ir=DotKernelIR(MemoryView(left,'std_array'),MemoryView(right,'std_array'),('constant',0),('parameter',bound.spelling))
    return DotShape(fn.spelling,tuple(p.spelling for p in params),tuple((p.spelling,'std_array' if p.get_usr() in arrays else 'int') for p in params),
        loop.extent.start.offset,loop.extent.end.offset,fn.location.offset,'float' if dtype.kind==c.TypeKind.FLOAT else 'double',ir,acc.spelling,((left,ls),(right,rs)),tuple(sorted(callees)))


def generate_dot_candidate(source,region,variant,profile=None):
    shape=region['shape'];ir=shape.kernel_ir;t=shape.scalar_type;W=numeric_config(t)['width'];suffix='ps' if t=='float' else 'pd';reg='__m256' if t=='float' else '__m256d'
    intrinsic=lambda op:f'_mm256_{op}_{suffix}'
    prefix=f'isac_rows_{shape.loop_offset}_'
    while re.search(r'\b'+re.escape(prefix)+r'\w*',source):prefix+='x_'
    n=ir.reduction_end[1];x=ir.matrix.parameter;y=ir.vector.parameter;capacity=min(v for _,v in shape.array_extents)
    guard=f'int Pn=DOT_USER_BOUND; bool Pfast=Pn>={W} && Pn<={capacity};'
    if profile:guard+=f' Pfast=Pfast && Pn=={profile["n"]};'
    prep=release=''
    if variant=='MVV':
        prep=f'''int Pleft=0,Pwidth=0; {t}* Pleaders=nullptr;
 if(Pfast){{Pleft=(reinterpret_cast<std::uintptr_t>(Pa)%32)/sizeof({t});Pwidth=((Pn+Pleft+{W-1})/{W})*{W};Pleaders=static_cast<{t}*>(_mm_malloc(Pwidth*sizeof({t}),32));Pfast=Pleaders!=nullptr;
 if(Pfast)for(int Pj=0;Pj<Pwidth;++Pj){{int Pi=Pj-Pleft;Pleaders[Pj]=Pi>=0&&Pi<Pn?Pb[Pi]:{t}(0);}}}}'''
        release='_mm_free(Pleaders);'
    count=4 if variant=='N4' else 1
    dot=' '.join(f'{reg} Ps{j}={intrinsic("setzero")}();' for j in range(count))+' int Pi=0;'
    if variant=='MVV':
        dot+=f'''for(int Pj=0;Pj<Pwidth;Pj+={W}){{Pi=Pj-Pleft; {reg} Px;
 if(Pi>=0&&Pi<=Pn-{W}) Px={intrinsic('load')}(Pa+Pi);
 else{{alignas(32) {t} Pedge[{W}]={{0}};for(int Pl=0;Pl<{W};++Pl)if(Pi+Pl>=0&&Pi+Pl<Pn)Pedge[Pl]=Pa[Pi+Pl];Px={intrinsic('load')}(Pedge);}}
 Ps0={intrinsic('add')}(Ps0,{intrinsic('mul')}(Px,{intrinsic('load')}(Pleaders+Pj)));}} Pi=Pn;'''
    else:
        if count==4:
            dot+=f'for(;Pi<=Pn-{4*W};Pi+={4*W}){{'+''.join(f'Ps{j}={intrinsic("add")}(Ps{j},{intrinsic("mul")}({intrinsic("loadu")}(Pa+Pi+{j*W}),{intrinsic("loadu")}(Pb+Pi+{j*W})));' for j in range(4))+'}'
        dot+=f'for(;Pi<=Pn-{W};Pi+={W}) Ps0={intrinsic("add")}(Ps0,{intrinsic("mul")}({intrinsic("loadu")}(Pa+Pi),{intrinsic("loadu")}(Pb+Pi)));'
        if count==4:dot+=f'Ps0={intrinsic("add")}({intrinsic("add")}(Ps0,Ps1),{intrinsic("add")}(Ps2,Ps3));'
    total='((Planes[0]+Planes[1])+(Planes[2]+Planes[3]))'
    if W==8:total='('+total+'+((Planes[4]+Planes[5])+(Planes[6]+Planes[7])))'
    dot+=f'alignas(32) {t} Planes[{W}];{intrinsic("store")}(Planes,Ps0); DOT_USER_ACC={total}; for(;Pi<Pn;++Pi)DOT_USER_ACC+=Pa[Pi]*Pb[Pi];'
    raw=source.encode();end=shape.end_offset
    # Clang excludes the terminator of a single-statement loop body. Move it
    # inside the replacement so both the SIMD fallback and forced original
    # remain complete statements.
    if raw[end-1:end]!=b'}':
        terminator=re.match(rb'\s*;',raw[end:])
        if not terminator:raise ValueError('dot statement terminator missing')
        end+=terminator.end()
    original=raw[shape.loop_offset:end].decode()
    fast='ISAC_MVV_FAST_PATH' if variant=='MVV' else 'ISAC_ROW_SIMD_FAST_PATH';fallback='ISAC_MVV_FALLBACK' if variant=='MVV' else 'ISAC_ROW_SIMD_FALLBACK'
    code=f'{{ /* ISAC_DOT_PHASE: {variant}; read-only fixed arrays */ const {t}* Pa=DOT_USER_A.data(); const {t}* Pb=DOT_USER_B.data(); {guard} {prep} if(Pfast){{/* {fast} */ {dot}}}else{{/* {fallback} */ DOT_ORIGINAL}} {release}}}'
    code=re.sub(r'\bP([A-Za-z]\w*)\b',lambda m:prefix+m[1],code)
    roles={'DOT_USER_A':x,'DOT_USER_B':y,'DOT_USER_BOUND':n,'DOT_USER_ACC':shape.accumulator,'DOT_ORIGINAL':original}
    # Insert user text only after renaming generated identifiers, in one pass.
    code=re.sub(r'\b(?:'+ '|'.join(roles)+r')\b',lambda m:roles[m[0]],code)
    guarded='\n#ifdef ISAC_NUMERIC_ORIGINAL\n'+original+'\n#else\n'+code+'\n#endif\n'
    return HEADER.encode()+raw[:shape.loop_offset]+guarded.encode()+raw[end:]
