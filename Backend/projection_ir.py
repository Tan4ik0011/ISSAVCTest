"""Syntax-independent projection/update description and trusted SIMD emitter.

No Clang cursors or AST source fragments enter the computation generator.
Only the exact source fallback is carried by the separate splice binding.
"""
from dataclasses import dataclass,asdict
import hashlib,json

@dataclass(frozen=True)
class MemoryView:
    binding: str
    base_parameter: str
    offset: tuple
    element_type: str
    row_stride: tuple
    column_stride: int=1

@dataclass(frozen=True)
class ProjectionIR:
    scalar_type: str
    matrix: MemoryView
    vector: MemoryView
    coefficient: MemoryView
    rows: tuple
    first_column: tuple
    last_column: tuple
    operations: tuple=('scalar_product','coefficient_store','dependent_array_update')
    summation_order: str='ascending_rows_source_order'
    coefficient_live_out: str=''
    ordered_coefficient_consumer: str=''
    live_ins: tuple=()
    live_outs: tuple=()

def identity(ir):return hashlib.sha256(json.dumps(asdict(ir),sort_keys=True).encode()).hexdigest()
def render(expr):
    if expr[0]=='constant':return str(expr[1])
    if expr[0]=='parameter':return expr[1]
    if expr[0] in ('+','-','*'):return '('+render(expr[1])+expr[0]+render(expr[2])+')'
    raise ValueError('untrusted integer expression in projection IR')

def generate_region(ir,fallback):
    """Column SIMD, preserving row sums and any ordered scalar consumer."""
    if ir.operations!=('scalar_product','coefficient_store','dependent_array_update') or ir.summation_order!='ascending_rows_source_order':raise ValueError('unsupported projection semantics')
    dtype=ir.scalar_type;w=4 if dtype=='double' else 8;s='pd' if w==4 else 'ps';vec='__m256d' if w==4 else '__m256'
    a,v,c=(m.binding for m in (ir.matrix,ir.vector,ir.coefficient))
    rows,lo,hi=map(render,(ir.rows,ir.first_column,ir.last_column));ld=render(ir.matrix.row_stride);vs=render(ir.vector.row_stride)
    aa=f'{a}[isac_pr_i*({ld})+isac_pr_j]';vv=f'{v}[isac_pr_i*({vs})]';cc=f'{c}[isac_pr_j]'
    # Views already point at their proven offsets. Guards describe those views,
    # not the original allocations, and apply at entry to this exact region.
    guard=f'''int isac_pr_fast=0;
#if defined(__AVX2__) && !defined(ISAC_PR_FORCE_FALLBACK)
 if(({rows})>0 && ({rows})<=8192 && ({lo})>=0 && ({hi})>=({lo}) && ({hi})<=8192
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
    # Scalar coefficient consumers run in original column order after the
    # independent memory updates. Their accumulator never enters core reads.
    lane=''
    if ir.coefficient_live_out or ir.ordered_coefficient_consumer:
        lane=f'{dtype} isac_pr_lanes[{w}]; _mm256_storeu_{s}(isac_pr_lanes,isac_pr_dot);\n'
        lane+=f'for(int isac_pr_lane=0;isac_pr_lane<{w};++isac_pr_lane){{\n'
        if ir.coefficient_live_out:lane+=f'{ir.coefficient_live_out}=isac_pr_lanes[isac_pr_lane];\n'
        if ir.ordered_coefficient_consumer:lane+=f'{ir.ordered_coefficient_consumer}+=isac_pr_lanes[isac_pr_lane];\n'
        lane+='}'
    tail_live=''
    if ir.coefficient_live_out:tail_live+=f'{ir.coefficient_live_out}=isac_pr_dot_scalar;'
    if ir.ordered_coefficient_consumer:tail_live+=f'{ir.ordered_coefficient_consumer}+=isac_pr_dot_scalar;'
    return f'''{{
 {guard}
#if defined(__AVX2__)
 if(isac_pr_fast){{
  int isac_pr_j=({lo});
  for(;isac_pr_j<=({hi})-{w};isac_pr_j+={w}){{
   {vec} isac_pr_dot=_mm256_setzero_{s}();
   for(int isac_pr_i=0;isac_pr_i<({rows});++isac_pr_i)
    isac_pr_dot=_mm256_add_{s}(isac_pr_dot,_mm256_mul_{s}(_mm256_set1_{s}({vv}),_mm256_loadu_{s}(&{aa})));
   _mm256_storeu_{s}(&{cc},isac_pr_dot);
   for(int isac_pr_i=0;isac_pr_i<({rows});++isac_pr_i)
    _mm256_storeu_{s}(&{aa},_mm256_sub_{s}(_mm256_loadu_{s}(&{aa}),_mm256_mul_{s}(_mm256_set1_{s}({vv}),isac_pr_dot)));
   {lane}
  }}
  for(;isac_pr_j<({hi});++isac_pr_j){{
   {dtype} isac_pr_dot_scalar=0;
   for(int isac_pr_i=0;isac_pr_i<({rows});++isac_pr_i)isac_pr_dot_scalar+={vv}*{aa};
   {cc}=isac_pr_dot_scalar;
   for(int isac_pr_i=0;isac_pr_i<({rows});++isac_pr_i){aa}-={vv}*isac_pr_dot_scalar;
   {tail_live}
  }}
 }}else
#endif
 {fallback}
}}'''
