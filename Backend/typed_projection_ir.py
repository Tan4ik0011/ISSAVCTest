"""Ordered typed computation IR: value production is separate from memory stores.

Four-column SIMD for both precisions permits explicit float/double conversions
without silently changing expression grouping or intermediate rounding.
"""
from dataclasses import dataclass
from .projection_ir import MemoryView,identity,render

@dataclass(frozen=True)
class Expression:
    kind:str
    ctype:str
    value:str=''
    args:tuple=()
    index:tuple=()
    conversion:str=''

@dataclass(frozen=True)
class Operation:
    phase:str
    target:Expression
    expression:Expression
    declaration:bool=False
    assignment_conversion:str=''
    storage_duration:str='automatic'

@dataclass(frozen=True)
class TypedProjectionIR:
    scalar_type:str
    matrix:MemoryView
    vector:MemoryView
    coefficient:MemoryView
    rows:tuple
    first_column:tuple
    last_column:tuple
    operations:tuple
    external_scalars:tuple
    live_ins:tuple
    live_outs:tuple
    summation_order:str='ascending_rows_source_order'
    phase_order:tuple=('dot','scale','coefficient_store','update')

def nodes(expr):
    yield expr
    for arg in expr.args:yield from nodes(arg)

def scalar(expr,variable_map=None):
    variable_map=variable_map or {}
    if expr.kind=='literal':return expr.value
    if expr.kind=='variable':return variable_map.get(expr.value,expr.value)
    if expr.kind=='memory':
        def ix(value):
            if value[0]=='axis':return 'isac_pr_i' if value[1]=='row' else 'isac_pr_j'
            if value[0] in ('constant','parameter'):return render(value)
            return '('+ix(value[1])+value[0]+ix(value[2])+')'
        return expr.value+'['+ix(expr.index)+']'
    if expr.kind=='group':return '('+scalar(expr.args[0],variable_map)+')'
    if expr.kind=='cast':return '(('+expr.ctype+')('+scalar(expr.args[0],variable_map)+'))'
    if expr.kind in ('+','-','*','/'):
        return '('+scalar(expr.args[0],variable_map)+expr.kind+scalar(expr.args[1],variable_map)+')'
    if expr.kind in ('unary+','unary-'):return '('+expr.kind[-1]+scalar(expr.args[0],variable_map)+')'
    raise ValueError('unsupported typed expression')

def runtime_guard(ir):
    dtype=ir.scalar_type;a,v,c=(x.binding for x in (ir.matrix,ir.vector,ir.coefficient))
    rows,lo,hi=map(render,(ir.rows,ir.first_column,ir.last_column));ld=render(ir.matrix.row_stride);vs=render(ir.vector.row_stride)
    return f'''int isac_pr_fast=0;
#if defined(__AVX2__) && !defined(ISAC_PR_FORCE_FALLBACK)
 if(({rows})>=0 && ({rows})<=8192 && ({lo})>=0 && ({hi})>=({lo}) && ({hi})<=8192
    && ({ld})>=({hi}) && ({ld})<=8192 && ({vs})>0 && ({vs})<=8192){{
  size_t isac_pr_na=(size_t)({rows})*(size_t)({ld}),isac_pr_nv=(size_t)({rows})*(size_t)({vs}),isac_pr_nc=(size_t)({hi});
  if(isac_pr_na<=SIZE_MAX/sizeof({dtype}) && isac_pr_nv<=SIZE_MAX/sizeof({dtype}) && isac_pr_nc<=SIZE_MAX/sizeof({dtype})){{
   size_t isac_pr_ba=isac_pr_na*sizeof({dtype}),isac_pr_bv=isac_pr_nv*sizeof({dtype}),isac_pr_bc=isac_pr_nc*sizeof({dtype});
   uintptr_t isac_pr_a=(uintptr_t){a},isac_pr_v=(uintptr_t){v},isac_pr_c=(uintptr_t){c};
   isac_pr_fast=isac_pr_ba<=UINTPTR_MAX-isac_pr_a && isac_pr_bv<=UINTPTR_MAX-isac_pr_v && isac_pr_bc<=UINTPTR_MAX-isac_pr_c
    && (isac_pr_a+isac_pr_ba<=isac_pr_v || isac_pr_v+isac_pr_bv<=isac_pr_a)
    && (isac_pr_a+isac_pr_ba<=isac_pr_c || isac_pr_c+isac_pr_bc<=isac_pr_a)
    && (isac_pr_v+isac_pr_bv<=isac_pr_c || isac_pr_c+isac_pr_bc<=isac_pr_v);
  }}
 }}
#endif
#ifdef ISAC_PR_VERIFY
 if(isac_pr_fast)++isac_pr_fast_hits;else ++isac_pr_fallback_hits;
#endif
'''

def generate_typed_region(ir,fallback):
    if ir.phase_order!=('dot','scale','coefficient_store','update') or ir.summation_order!='ascending_rows_source_order':raise ValueError('unsupported typed computation schedule')
    phases=[x.phase for x in ir.operations]
    if phases[:2]!=['dot_seed','dot'] or phases[-2:]!=['coefficient_store','update'] or not all(x=='scale' for x in phases[2:-2]) or len(phases)<5:raise ValueError('unsupported ordered operations')
    scalar_targets={x.target.value:x.target.ctype for x in ir.operations if x.target.kind=='variable'}
    mapped={name:'isac_pr_value_'+str(index) for index,name in enumerate(scalar_targets)}
    intrinsic={'float':('_mm','ps','__m128'),'double':('_mm256','pd','__m256d')}
    def convert(value,source,target):
        if source==target:return value
        if (source,target)==('float','double'):return '_mm256_cvtps_pd('+value+')'
        if (source,target)==('double','float'):return '_mm256_cvtpd_ps('+value+')'
        raise ValueError('varying integer conversions are outside the SIMD class')
    def varying(expr):
        return any(n.kind=='variable' and n.value in mapped or n.kind=='memory' and n.value!=ir.vector.binding for n in nodes(expr))
    def emit(expr):
        if not varying(expr):
            if expr.ctype not in intrinsic:raise ValueError('integer invariant must be converted to FP before broadcast')
            p,s,_=intrinsic[expr.ctype];return p+'_set1_'+s+'('+scalar(expr)+')'
        if expr.kind=='variable':return mapped[expr.value]
        if expr.kind=='memory':
            p,s,_=intrinsic[expr.ctype];return p+'_loadu_'+s+'(&'+scalar(expr)+')'
        if expr.kind=='group':return emit(expr.args[0])
        if expr.kind=='cast':return convert(emit(expr.args[0]),expr.args[0].ctype,expr.ctype)
        p,s,_=intrinsic[expr.ctype]
        if expr.kind in ('+','-','*','/'):
            opcode={'+':'add','-':'sub','*':'mul','/':'div'}[expr.kind]
            return p+'_'+opcode+'_'+s+'('+emit(expr.args[0])+','+emit(expr.args[1])+')'
        if expr.kind=='unary+':return emit(expr.args[0])
        if expr.kind=='unary-':return p+'_xor_'+s+'('+emit(expr.args[0])+','+p+'_set1_'+s+'(-0.0'+('f' if expr.ctype=='float' else '')+'))'
        raise ValueError('unsupported varying typed expression')
    def statement(operation,vectorized):
        target=operation.target
        if vectorized:
            value=emit(operation.expression)
            if target.kind=='variable':return mapped[target.value]+'='+value+';'
            p,s,_=intrinsic[target.ctype];return p+'_storeu_'+s+'(&'+scalar(target)+','+value+');'
        return (target.ctype+' ' if operation.declaration else '')+scalar(target)+'='+scalar(operation.expression)+';'
    rows,lo,hi=map(render,(ir.rows,ir.first_column,ir.last_column))
    def body(vectorized):
        result=[]
        if vectorized:result += [intrinsic[t][2]+' '+mapped[name]+';' for name,t in scalar_targets.items()]
        for operation in ir.operations:
            stmt=statement(operation,vectorized)
            if operation.phase in ('dot','update'):stmt=f'for(int isac_pr_i=0;isac_pr_i<({rows});++isac_pr_i){{{stmt}}}'
            result.append(stmt)
        if vectorized:
            for name in ir.external_scalars:
                t=scalar_targets[name];p,s,_=intrinsic[t]
                result.append(f'{t} isac_pr_last_{mapped[name]}[4];{p}_storeu_{s}(isac_pr_last_{mapped[name]},{mapped[name]});{name}=isac_pr_last_{mapped[name]}[3];')
        return '\n'.join(result)
    return '{\n'+runtime_guard(ir)+f'''
#if defined(__AVX2__)
 if(isac_pr_fast){{
  int isac_pr_j=({lo});
  for(;isac_pr_j<=({hi})-4;isac_pr_j+=4){{
{body(True)}
  }}
  for(;isac_pr_j<({hi});++isac_pr_j){{
{body(False)}
  }}
 }}else
#endif
 {fallback}
}}'''
