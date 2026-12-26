"""Bind scalar arguments to the owned test geometry, never to arbitrary C++ text."""
from __future__ import annotations
import hashlib
import json
import math
from .checked_transformations import PlanRejected

INT_MIN,INT_MAX=-2147483648,2147483647
DOMAINS={'rows':(0,64),'lda':(1,32772),'start':(0,32770),'n':(0,32769)}


def _integer_range(expression,parameters):
    op,*args=expression
    if op=='constant':
        if type(args[0]) is not int: raise PlanRejected('scenario_incompatible','integer binding contains floating arithmetic')
        result=(args[0],args[0])
    elif op=='parameter':
        if args[0] not in parameters: raise PlanRejected('scenario_incompatible','integer binding depends on a floating parameter')
        result=parameters[args[0]]
    else:
        a,b=_integer_range(args[0],parameters)
        if len(args)==1: result=(a,b) if op=='+' else (-b,-a)
        else:
            c,d=_integer_range(args[1],parameters)
            if op=='+': result=(a+c,b+d)
            elif op=='-': result=(a-d,b-c)
            else:
                products=(a*c,a*d,b*c,b*d);result=(min(products),max(products))
    if result[0]<INT_MIN or result[1]>INT_MAX: raise PlanRejected('scenario_incompatible','integer intermediate may overflow in the owned test domain')
    return result


def _affine(expression,fixed):
    op,*args=expression
    if op=='constant': return {},args[0]
    if op=='parameter': return ({},fixed[args[0]]) if args[0] in fixed else ({args[0]:1},0)
    if op in {'+','-'} and len(args)==1:
        terms,constant=_affine(args[0],fixed)
        sign=1 if op=='+' else -1
        return {k:sign*v for k,v in terms.items()},sign*constant
    left,lc=_affine(args[0],fixed);right,rc=_affine(args[1],fixed)
    if op=='*':
        if left and right: raise PlanRejected('scenario_incompatible','nonlinear dimension binding requires a different test domain')
        terms,scale=(left,rc) if left else (right,lc)
        return {k:v*scale for k,v in terms.items() if v*scale!=0},lc*rc
    sign=1 if op=='+' else -1
    terms=dict(left)
    for k,v in right.items(): terms[k]=terms.get(k,0)+sign*v
    return {k:v for k,v in terms.items() if v!=0},lc+sign*rc


def build_row_scenario(shape,source_sha256,scalar_bindings=None):
    if scalar_bindings is None: scalar_bindings={}
    if not isinstance(scalar_bindings,dict): raise PlanRejected('scenario_invalid','scalar_bindings must be a JSON object')
    types=dict(shape.parameter_types)
    fixed={}
    for name,value in scalar_bindings.items():
        if name not in types or types[name]=='pointer' or type(value) not in {int,float} or (type(value) is float and not math.isfinite(value)):
            raise PlanRejected('scenario_invalid','bindings must name scalar parameters and contain finite numbers')
        if types[name]=='int' and (type(value) is not int or abs(value)>1024):
            raise PlanRejected('scenario_invalid','fixed int parameters require integers in [-1024,1024]')
        if types[name]!='int' and abs(value)>1e4: raise PlanRejected('scenario_invalid','fixed floating parameter magnitude must be <=10000')
        fixed[name]=value
    arguments={shape.matrix:'a',shape.vector:'v',**{name:repr(value) for name,value in fixed.items()}}
    intervals={name:(value,value) for name,value in fixed.items() if types[name]=='int'}
    for role,expression in shape.role_expressions:
        terms,constant=_affine(expression,fixed)
        if len(terms)!=1:
            raise PlanRejected('scenario_required',f'{role}: provide fixed values for additional scalar parameters; exactly one varying parameter is required')
        name,coefficient=next(iter(terms.items()))
        if role!='gamma' and (types[name]!='int' or coefficient not in {-1,1} or type(constant) is not int):
            raise PlanRejected('scenario_incompatible',f'{role}: owned geometry requires an independent affine int binding with coefficient +/-1')
        if role=='gamma' and (types[name]!=shape.scalar_type or not math.isfinite(coefficient) or not math.isfinite(constant) or not coefficient):
            raise PlanRejected('scenario_incompatible','gamma requires one varying parameter of the kernel precision')
        expr=role if constant==0 and coefficient==1 else f'(({role} - ({constant!r})) / ({coefficient!r}))'
        if name in arguments and arguments[name]!=expr:
            raise PlanRejected('scenario_incompatible','shared dimension parameters do not span the owned independent test geometry')
        arguments[name]=expr
        if role!='gamma':
            lo,hi=DOMAINS[role]
            interval=sorted(((lo-constant)//coefficient,(hi-constant)//coefficient))
            if interval[0]<INT_MIN or interval[1]>INT_MAX: raise PlanRejected('scenario_incompatible','scenario argument may overflow int')
            intervals[name]=tuple(interval)
    missing=[name for name in shape.parameter_order if name not in arguments]
    if missing: raise PlanRejected('scenario_required','provide fixed scalar values for: '+', '.join(missing))
    for expression in shape.local_integer_expressions: _integer_range(expression,intervals)
    if shape.kernel_ir is not None:
        from .row_kernel_ir import evaluate
        from .row_geometry_selection import geometries
        for rows,n,lda,start,_ in geometries(shape):
            values=dict(fixed)
            for role,expression in shape.role_expressions:
                terms,constant=_affine(expression,fixed)
                name,coefficient=next(iter(terms.items()))
                geometry_value={'rows':rows,'n':n,'lda':lda,'start':start,'gamma':.13/max(1,n)}[role]
                values[name]=(geometry_value-constant)/coefficient
                if types[name]=='int':values[name]=int(values[name])
            ir=shape.kernel_ir
            for expr in (ir.update_start,ir.update_end):_integer_range(expr,intervals)
            update_start,update_end=evaluate(ir.update_start,values),evaluate(ir.update_end,values)
            if update_start<0 or update_end<0:raise PlanRejected('scenario_incompatible','owned update bounds must be nonnegative')
            access_end=max(n,update_end)
            rs,cs,off,vs,vo=[evaluate(e,values) for e in (ir.matrix.row_stride,ir.matrix.column_stride,ir.matrix.offset,ir.vector.column_stride,ir.vector.offset)]
            if min(cs,vs)<=0 or min(rs,off,vo)<0:raise PlanRejected('scenario_incompatible','owned memory views require positive steps and nonnegative offsets')
            if ir.matrix.layout=='row_pointers':rs=max(lda,off+access_end*cs+8)
            extent=off+max(0,rows-1)*rs+max(0,access_end-1)*cs+1
            vector_extent=vo+max(0,access_end-1)*vs+1
            if max(extent,vector_extent)>2147483647 or (extent+vector_extent)*(4 if shape.scalar_type=='float' else 8)>64*1024**2:
                raise PlanRejected('scenario_incompatible','owned layout exceeds the integer or per-input memory budget')
    explicit=bool(fixed) or len(shape.parameter_order)!=7 or any(expr[0]!='parameter' for _,expr in shape.role_expressions)
    contract={'source_sha256':source_sha256,'scalar_bindings':fixed,'parameter_arguments':arguments,
              'geometry':'rows/lda/start/n are the effective dimensions of the selected kernel',
              'integer_domain':{k:list(v) for k,v in DOMAINS.items()},
              'scope':'one explicit scalar scenario; full function timed; input restored outside timer'}
    digest=hashlib.sha256(json.dumps(contract,sort_keys=True,allow_nan=False,separators=(',',':')).encode()).hexdigest()
    return {'explicit':explicit,'contract':contract,'sha256':digest,'args':', '.join(arguments[n] for n in shape.parameter_order)}
