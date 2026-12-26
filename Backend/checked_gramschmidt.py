"""Checked semantic C99 Gram-Schmidt replacement (2D and explicit-stride flat)."""
from dataclasses import asdict,dataclass
import hashlib
from pathlib import Path
import re
import clang.cindex as clang
from .analyzer import setup_clang
from .checked_transformations import PlanRejected
from .gramschmidt_ast import discover_shape,find_functions

TEMPLATE='gramschmidt_columns.ast.v2'
ROOT=Path(__file__).resolve().parents[1]
POLY=ROOT/'examples/polybench'
REFERENCE=ROOT/'eval/real_row_corpus/upstream/polybench/linear-algebra/solvers/gramschmidt/gramschmidt.c'
REFERENCE_SHA='a693f97c1a9d3cf1de8568919772e281075590f1ab703b4a79a3658ce9a41184'
DEPENDENCIES={
 'utilities/polybench.h':'a709a71b20ae86e46215c2645c604ea0296771bc3e8efbce63bcd9676f58b521',
 'utilities/polybench.c':'5de1de319495831bdb589a1ae8c2bfaf336f55c5549ab428c83d9d5905177f58',
 'linear-algebra/solvers/gramschmidt/gramschmidt.h':'cdd62972c51689f2c0408da9aa5fd331e8883453ab4b29b653630f94edbba0c5'}

def sha(data): return hashlib.sha256(data).hexdigest()

@dataclass(frozen=True)
class GSContext:
    scalar_type:str='double'
    m_capacity:int=200
    n_capacity:int=240
    padding:int=0

    def validate(self):
        if self.scalar_type not in ('float','double') or any(type(v) is not int for v in (self.m_capacity,self.n_capacity,self.padding)):
            raise PlanRejected('context','invalid Gram-Schmidt compile context')
        if not (1<=self.m_capacity<=8192 and 1<=self.n_capacity<=8192 and 0<=self.padding<=32):
            raise PlanRejected('context','unsupported capacities or padding')
        return self

    def flags(self):
        self.validate()
        return ['-x','c','-std=c99',f'-DM={self.m_capacity}',f'-DN={self.n_capacity}',
                f'-DPOLYBENCH_PADDING_FACTOR={self.padding}',f'-DDATA_TYPE_IS_{self.scalar_type.upper()}',
                '-I',str(POLY/'utilities'),'-I',str(POLY/'linear-algebra/solvers/gramschmidt')]

@dataclass(frozen=True)
class GSPlan:
    template_id:str
    source_sha256:str
    context_sha256:str
    function_offset:int
    loop_offset:int
    end_offset:int

def context_identity(context):
    context.validate()
    for path,expected in DEPENDENCIES.items():
        if sha((POLY/path).read_bytes().replace(b'\r\n',b'\n'))!=expected:
            raise PlanRejected('dependency_changed','changed PolyBench dependency: '+path)
    import json
    return sha(json.dumps({'context':asdict(context),'dependencies':DEPENDENCIES},sort_keys=True).encode())

def _walk(node):
    yield node
    for child in node.get_children(): yield from _walk(child)

def _parse(source,context,name):
    setup_clang()
    # Closed compile context, independently of computational recognition.
    clean=re.sub(r'/\*.*?\*/|//[^\r\n]*',lambda m:'\n'*m.group().count('\n'),source,flags=re.S)
    directives=[re.sub(r'\s+','',line) for line in clean.splitlines() if line.lstrip().startswith('#')]
    allowed=['#include<stdio.h>','#include<unistd.h>','#include<string.h>','#include<math.h>',
             '#include<polybench.h>','#include"gramschmidt.h"','#pragmascop','#pragmaendscop']
    allowed+=['#include<stddef.h>','#include<stdlib.h>']
    if any(d not in allowed for d in directives) or '\\\n' in clean or '\\\r\n' in clean:
        raise PlanRejected('preprocessor','only release includes and scop pragmas are supported')
    tu=clang.Index.create().parse(name,args=context.flags(),unsaved_files=[(name,source)])
    errors=[str(d) for d in tu.diagnostics if d.severity>=clang.Diagnostic.Error]
    if errors: raise PlanRejected('parse_failed',errors[0])
    return tu

def _tokens(tu,name,source):
    file=tu.get_file(name)
    extent=clang.SourceRange.from_locations(clang.SourceLocation.from_offset(tu,file,0),
        clang.SourceLocation.from_offset(tu,file,len(source.encode())))
    return tuple(t.spelling for t in tu.get_tokens(extent=extent) if t.kind!=clang.TokenKind.COMMENT)

def discover_gramschmidt_plan(source,context=GSContext()):
    identity=context_identity(context)
    name=str(POLY/'linear-algebra/solvers/gramschmidt/isac_input.c')
    shape=discover_shape(_parse(source,context,name),source,context)
    return GSPlan(TEMPLATE,sha(source.encode()),identity,shape.function.extent.start.offset,shape.column_loop.extent.start.offset,shape.column_loop.extent.end.offset)

def analyze_gramschmidt(source,context=GSContext()):
    context_identity(context)
    name=str(POLY/'linear-algebra/solvers/gramschmidt/isac_input.c')
    return discover_shape(_parse(source,context,name),source,context)

def inspect_gramschmidt(source,context=GSContext()):
    """Candidate discovery and legality are distinct, with explicit rejection."""
    found=[]
    try:
        context_identity(context)
        name=str(POLY/'linear-algebra/solvers/gramschmidt/isac_input.c')
        tu=_parse(source,context,name);found=[f.spelling for f in find_functions(tu)]
        shape=discover_shape(tu,source,context)
        return {'found':True,'candidate_functions':found,'legal':True,'function':shape.function.spelling,
            'layout':shape.layout,'roles':shape.matrices,'rows':shape.rows.spelling,'columns':shape.columns.spelling,'strides':shape.strides}
    except PlanRejected as exc:
        return {'found':bool(found),'candidate_functions':found,'legal':False,'reason_code':exc.code,'reason':str(exc)}

def parse_gramschmidt_plan(payload):
    if type(payload) is not dict or set(payload)!=set(GSPlan.__dataclass_fields__): raise PlanRejected('plan','exact Gram-Schmidt plan schema required')
    if payload['template_id']!=TEMPLATE: raise PlanRejected('template','unsupported Gram-Schmidt template')
    if any(type(payload[k]) is not str or not re.fullmatch('[0-9a-f]{64}',payload[k]) for k in ('source_sha256','context_sha256')):
        raise PlanRejected('plan','invalid hashes')
    if any(type(payload[k]) is not int or payload[k]<0 for k in ('function_offset','loop_offset','end_offset')):
        raise PlanRejected('plan','invalid source offsets')
    return GSPlan(**payload)

def build_gramschmidt_candidate(source,plan,context=GSContext()):
    plan=parse_gramschmidt_plan(asdict(plan))
    expected=discover_gramschmidt_plan(source,context)
    if plan!=expected: raise PlanRejected('stale_plan','source, context or selected region changed')
    shape=analyze_gramschmidt(source,context)
    raw=source.encode();original=raw[plan.loop_offset:plan.end_offset].decode()
    rows,cols=shape.row_expression,shape.column_expression
    a,r,q=(shape.matrices[k] for k in ('A','R','Q'))
    pitches={role:str(context.n_capacity+context.padding) if shape.layout=='2d' else shape.strides[role] for role in ('A','R','Q')}
    # Once per whole function; original scalar loop handles every overlap.
    guard=f'''
  int isac_gs_fast=0;
#if defined(__AVX2__) && !defined(ISAC_GS_FORCE_FALLBACK)
  if({rows}>0 && {cols}>0 && {rows}<={context.m_capacity} && {cols}<={context.n_capacity}
     && {pitches['A']}>={cols} && {pitches['R']}>={cols} && {pitches['Q']}>={cols}
     && {pitches['A']}<=8192 && {pitches['R']}<=8192 && {pitches['Q']}<=8192) {{
    size_t isac_gs_sa=(size_t){pitches['A']}*sizeof({context.scalar_type}),isac_gs_sr=(size_t){pitches['R']}*sizeof({context.scalar_type}),isac_gs_sq=(size_t){pitches['Q']}*sizeof({context.scalar_type});
    if(isac_gs_sa<=SIZE_MAX/(size_t){rows} && isac_gs_sq<=SIZE_MAX/(size_t){rows} && isac_gs_sr<=SIZE_MAX/(size_t){cols}) {{
      uintptr_t isac_gs_a=(uintptr_t){a},isac_gs_r=(uintptr_t){r},isac_gs_q=(uintptr_t){q};
      size_t isac_gs_ba=(size_t){rows}*isac_gs_sa,isac_gs_br=(size_t){cols}*isac_gs_sr,isac_gs_bq=(size_t){rows}*isac_gs_sq;
      isac_gs_fast=isac_gs_ba<=UINTPTR_MAX-isac_gs_a && isac_gs_br<=UINTPTR_MAX-isac_gs_r && isac_gs_bq<=UINTPTR_MAX-isac_gs_q
        && (isac_gs_a+isac_gs_ba<=isac_gs_r || isac_gs_r+isac_gs_br<=isac_gs_a)
        && (isac_gs_a+isac_gs_ba<=isac_gs_q || isac_gs_q+isac_gs_bq<=isac_gs_a)
        && (isac_gs_r+isac_gs_br<=isac_gs_q || isac_gs_q+isac_gs_bq<=isac_gs_r);
    }}
  }}
#endif
#ifdef ISAC_GS_VERIFY
  if(isac_gs_fast) ++isac_gs_fast_hits; else ++isac_gs_fallback_hits;
#endif
'''
    dtype=context.scalar_type;w=4 if dtype=='double' else 8;suffix='pd' if w==4 else 'ps';vec='__m256d' if w==4 else '__m256'
    def cell(role,i,j):
        name=shape.matrices[role]
        return f'{name}[{i}][{j}]' if shape.layout=='2d' else f'{name}[({i})*({pitches[role]})+({j})]'
    # Own loop declarations support both declaration and assignment-style input.
    j,k='isac_gs_j',shape.outer_variable
    aq=cell('A','isac_gs_i',j);qq=cell('Q','isac_gs_i',k);rr=cell('R',k,j)
    replacement=f'''{{
#if defined(__AVX2__)
        if(isac_gs_fast) {{
          int {j};
          for({j}={k}+1; {j}<={cols}-{w}; {j}+={w}) {{
            {vec} isac_gs_dot=_mm256_setzero_{suffix}();
            for(int isac_gs_i=0;isac_gs_i<{rows};++isac_gs_i) {{
              {vec} isac_gs_qk=_mm256_set1_{suffix}({qq});
              isac_gs_dot=_mm256_add_{suffix}(isac_gs_dot,_mm256_mul_{suffix}(isac_gs_qk,_mm256_loadu_{suffix}(&{aq})));
            }}
            _mm256_storeu_{suffix}(&{rr},isac_gs_dot);
            for(int isac_gs_i=0;isac_gs_i<{rows};++isac_gs_i) {{
              {vec} isac_gs_qk=_mm256_set1_{suffix}({qq});
              _mm256_storeu_{suffix}(&{aq},_mm256_sub_{suffix}(_mm256_loadu_{suffix}(&{aq}),_mm256_mul_{suffix}(isac_gs_qk,isac_gs_dot)));
            }}
          }}
          for(;{j}<{cols};++{j}) {{
            {rr}=0;
            for(int isac_gs_i=0;isac_gs_i<{rows};++isac_gs_i) {rr}+={qq}*{aq};
            for(int isac_gs_i=0;isac_gs_i<{rows};++isac_gs_i) {aq}={aq}-{qq}*{rr};
          }}
        }} else
#endif
        {original}
      }}'''
    modified=raw[:plan.loop_offset]+replacement.encode()+raw[plan.end_offset:]
    brace=modified.index(b'{',plan.function_offset)
    modified=modified[:brace+1]+guard.encode()+modified[brace+1:]
    return '#include <immintrin.h>\n#include <stdint.h>\n'+modified.decode()
