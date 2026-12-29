"""Checked projection/update region inside a bounded larger C99 function.

Whole-function context is classified; only the proven column loop is spliced.
The previously frozen Gram-Schmidt recognizer and its evaluation stay intact.
"""
from dataclasses import dataclass,asdict
import hashlib,json,re
import clang.cindex as c
from .checked_gramschmidt import GSContext,context_identity,_parse
from .gramschmidt_ast import Recognizer,K,T,unwrap,children,walk,uid,op,poly,eq,same,ZERO,ONE,refexpr,interval,reject
from .projection_ir import MemoryView,ProjectionIR,identity,generate_region

TEMPLATE='projection_region.columns.v1'

@dataclass(frozen=True)
class RegionPlan:
    template_id:str
    source_sha256:str
    context_sha256:str
    ir_sha256:str
    function_offset:int
    start_offset:int
    end_offset:int

@dataclass
class RegionBinding:
    ir:ProjectionIR
    function:object
    loop:object
    parameters:tuple
    before_reads:tuple
    before_writes:tuple
    after_reads:tuple
    after_writes:tuple
    pointer_bindings:tuple

class RegionRecognizer(Recognizer):
    def __init__(self,fn,raw,context):
        self.fn,self.raw,self.context=fn,raw,context
        self.params={uid(p):p for p in fn.get_arguments()}
        self.aliases={};self.locals=set();self.local_types={};self.ptrs={};self.matrix_types={}
        self.strides={};self.layout='flat';self.bound_source={};self.declarations={}
        self.effects={'before':{'read':set(),'write':set()},'after':{'read':set(),'write':set()}}
        self.phase='before';self.bindings=[]
        if fn.result_type.kind!=T.VOID or fn.type.is_function_variadic():reject('signature','region class requires nonvariadic void function')
        for p in self.params.values():
            typ=p.type.get_canonical()
            if typ.is_volatile_qualified() or typ.is_restrict_qualified():reject('type','volatile/restrict parameters unsupported')
            if typ.kind==T.POINTER:
                el=typ.get_pointee().get_canonical()
                if el.kind!=(T.DOUBLE if context.scalar_type=='double' else T.FLOAT) or el.is_volatile_qualified():reject('type','flat pointers must use context precision')
                self.ptrs[uid(p)]=(uid(p),ZERO);self.matrix_types[uid(p)]=p
            elif typ.kind not in (T.INT,T.FLOAT,T.DOUBLE):reject('type','only flat float/double pointers and scalar int/float/double parameters')
        if not 3<=len(self.ptrs)<=4:reject('signature','initial region class supports three core pointers and at most one auxiliary context pointer')
        if any(n.kind.name.endswith('_ATTR') or n.spelling.startswith('isac_pr_') for n in walk(fn)):reject('context','unsupported attribute or reserved identifier')
    def expr(self,node,depth=0):
        n=unwrap(node);ch=children(n)
        if n.kind==K.CALL_EXPR:reject('unknown_call','calls are outside the proven context/region contract')
        if n.kind==K.ARRAY_SUBSCRIPT_EXPR and len(ch)==2:
            base=unwrap(ch[0])
            if base.kind!=K.DECL_REF_EXPR or uid(base.referenced) not in self.ptrs:reject('memory','only direct parameters or proven local pointer views')
            key=uid(base.referenced);index=self.expr(ch[1],depth+1);poly(index);interval(index)
            return ('cell',key,None,index)
        return super().expr(n,depth)
    def pure_int(self,expr):
        poly(expr);interval(expr)
        for term in poly(expr):
            for key in term:
                if key not in self.params or self.params[key].type.get_canonical().kind!=T.INT:reject('bindings','offset/bound must depend on immutable int parameters')
        return expr
    def pointer(self,node):
        n=unwrap(node);ch=children(n)
        if n.kind==K.DECL_REF_EXPR and uid(n.referenced) in self.ptrs:return self.ptrs[uid(n.referenced)]
        if n.kind==K.UNARY_OPERATOR and len(ch)==1 and self.text(n).lstrip().startswith('&'):
            access=self.expr(ch[0])
            if access[0]!='cell':reject('pointer_binding','address-of view must select a proven array element')
            base,offset=self.ptrs[access[1]]
            return base,('+',offset,self.pure_int(access[3]))
        if n.kind==K.BINARY_OPERATOR and len(ch)==2 and op(n,self.raw)=='+':
            left,right=ch
            if unwrap(right).type.get_canonical().kind==T.POINTER:left,right=right,left
            base,offset=self.pointer(left);extra=self.pure_int(self.expr(right))
            return base,('+',offset,extra)
        reject('pointer_binding','pointer view requires base pointer plus pure int offset')
    def effects_expr(self,ex,mode='read'):
        if ex[0]=='cell':
            base,offset=self.ptrs[ex[1]]
            self.effects[self.phase][mode].add(self.params[base].spelling)
            self.effects_expr(ex[3])
        elif ex[0]=='ref':
            key=ex[1];decl=self.params.get(key) or self.declarations.get(key)
            if decl:self.effects[self.phase][mode].add(decl.spelling)
        elif ex[0] in ('+','-','*','/'):
            self.effects_expr(ex[1]);self.effects_expr(ex[2])
    def context_declare(self,stmt):
        for decl in children(stmt):
            if decl.storage_class.name not in ('NONE','AUTO','REGISTER'):reject('storage_duration','static/extern context state is outside the proven automatic-local class')
            typ=decl.type.get_canonical();initial=[x for x in children(decl) if x.kind!=K.TYPE_REF]
            if decl.kind!=K.VAR_DECL or typ.is_volatile_qualified() or typ.is_restrict_qualified() or len(initial)!=1:reject('context_declaration','context variables need one pure initializer')
            key=uid(decl);self.locals.add(key);self.local_types[key]=typ.kind;self.declarations[key]=decl
            if typ.kind==T.POINTER:
                elem=typ.get_pointee().get_canonical()
                if elem.kind!=(T.DOUBLE if self.context.scalar_type=='double' else T.FLOAT) or elem.is_volatile_qualified():reject('type','pointer view precision mismatch')
                base,offset=self.pointer(initial[0]);self.ptrs[key]=(base,offset);self.matrix_types[key]=decl
                self.bindings.append((decl.spelling,self.params[base].spelling,self.to_ir(offset)))
            elif typ.kind==T.INT:
                ex=self.pure_int(self.expr(initial[0]));self.aliases[key]=ex
                self.effects_expr(ex)
            elif typ.kind==(T.DOUBLE if self.context.scalar_type=='double' else T.FLOAT):
                ex=self.expr(initial[0])
                def contains_own(value):
                    return value==('ref',key) or value[0] in ('+','-','*','/') and (contains_own(value[1]) or contains_own(value[2]))
                if contains_own(ex):reject('uninitialized_context','context initializer reads its own uninitialized local')
                self.effects_expr(ex)
            else:reject('type','context local scalar must be int or matrix precision')
    def validate_context(self,stmt,depth=0):
        if stmt.kind==K.DECL_STMT:self.context_declare(stmt);return
        if stmt.kind==K.FOR_STMT:
            if depth>=2:reject('context_loop','at most two nested bounded context loops')
            parts=children(stmt)
            if len(parts)!=4 or parts[0].kind!=K.DECL_STMT:reject('context_loop','context loop must declare its own int induction')
            initial=children(children(parts[0])[0])
            if len(initial)!=1:reject('context_loop','simple initialized induction required')
            start=self.pure_int(self.expr(initial[0]))
            _,_,body,_=self.loop(stmt,start)
            for s in body:self.validate_context(s,depth+1)
            return
        if stmt.kind==K.RETURN_STMT and not children(stmt) and self.phase=='after' and depth==0:return
        if stmt.kind in (K.IF_STMT,K.SWITCH_STMT,K.CONDITIONAL_OPERATOR):reject('conditional_context','conditional execution is not supported in this context class')
        if stmt.kind==K.CALL_EXPR:reject('unknown_call','context call has unproved effects')
        if stmt.kind in (K.RETURN_STMT,K.BREAK_STMT,K.CONTINUE_STMT,K.GOTO_STMT):reject('control_exit','early/control-flow exit from region context unsupported')
        lhs,rhs=self.assignment(stmt)
        if lhs[0]=='ref':
            if lhs[1] not in self.local_types or self.local_types[lhs[1]] not in (T.DOUBLE,T.FLOAT):reject('context_write','context can assign only local FP scalars or proven memory views')
        elif lhs[0]!='cell':reject('context_write','unproved context target')
        self.effects_expr(lhs,'write');self.effects_expr(rhs)
    def to_ir(self,expr):
        if expr[0]=='num':return ('constant',int(expr[1]))
        if expr[0]=='ref':
            if expr[1] not in self.params:reject('ir_binding','IR value must resolve to immutable parameter')
            return ('parameter',self.params[expr[1]].spelling)
        if expr[0] in ('+','-','*'):return (expr[0],self.to_ir(expr[1]),self.to_ir(expr[2]))
        reject('ir_binding','unsupported integer IR expression')
    def view(self,key,stride):
        base,offset=self.ptrs[key]
        declaration=self.params.get(key) or self.declarations[key]
        return MemoryView(declaration.spelling,self.params[base].spelling,self.to_ir(offset),self.context.scalar_type,self.to_ir(stride))
    def same_access(self,node,memory,index):
        if node[0]!='cell' or node[1]!=memory or not eq(node[3],index):reject('dependencies','memory access differs from proven phase role')
    def core(self,loop):
        parts=children(loop)
        if len(parts)!=4 or parts[0].kind!=K.DECL_STMT:reject('loop_live_out','core must declare its column induction; externally live induction unsupported')
        vals=children(children(parts[0])[0])
        if len(vals)!=1:reject('loop','initialized column induction required')
        lo=self.pure_int(self.expr(vals[0]));j,n,body,_=self.loop(loop,lo)
        if len(body) not in (4,5):reject('projection_phases','expected zero, dot, coefficient store, update and optional ordered coefficient consumer')
        local=body[0].kind==K.DECL_STMT
        if local:
            accs=super().declare(body[0],allow_zero=True)
            if len(accs)!=1:reject('coefficient','one zero accumulator required')
            acc=accs[0]
        else:
            acc,value=self.assignment(body[0])
            if value!=ZERO or acc[0]!='ref' or acc[1] not in self.local_types:reject('coefficient','zero local accumulator required')
        if self.local_types.get(acc[1])!=(T.DOUBLE if self.context.scalar_type=='double' else T.FLOAT):reject('type','coefficient precision must match memory')
        for phase in (body[1],body[3]):
            pp=children(phase)
            if len(pp)!=4 or pp[0].kind!=K.DECL_STMT:reject('loop_live_out','row induction must be declared inside its loop')
        i,m,dot,_=self.loop(body[1],ZERO)
        if len(dot)!=1:reject('dot_effect','dot loop may only accumulate its product')
        x,y=self.product(self.accumulate(dot[0],acc))
        if x[0]!='cell' or y[0]!='cell':reject('dot','product requires two proven memory reads')
        jp=poly(j);ip=poly(i)
        def matrix_stride(ex):
            rest=poly(ex[3]).copy()
            for term,val in jp.items():rest[term]=rest.get(term,0)-val
            rest={k:v for k,v in rest.items() if v}
            if len(rest)!=1:return None
            term,value=next(iter(rest.items()))
            if value!=1 or len(term)!=2 or i[1] not in term:return None
            keys=list(term);keys.remove(i[1]);key=keys[0]
            if key not in self.params or self.params[key].type.get_canonical().kind!=T.INT:return None
            return ('ref',key)
        ld=matrix_stride(x)
        if ld is None:x,y=y,x;ld=matrix_stride(x)
        if ld is None:reject('matrix_layout','matrix access must equal row*explicit_stride+column')
        a=x[1];v=y[1]
        if eq(y[3],i):vs=ONE
        elif eq(y[3],('*',i,ld)):vs=ld
        else:reject('vector_layout','shared vector must use row or row*matrix_stride')
        dest,value=self.assignment(body[2])
        if dest[0]!='cell' or not eq(dest[3],j) or value!=acc:reject('coefficient_order','coefficient array store must follow the completed dot')
        coef=dest[1]
        if len({a,v,coef})!=3:reject('memory_roles','matrix, vector and coefficient bindings must be distinct')
        for key in (a,coef):
            decl=self.params.get(key) or self.declarations[key]
            if decl.type.get_canonical().get_pointee().is_const_qualified():reject('type','matrix and coefficient outputs must be writable')
        ii,mm,update,_=self.loop(body[3],ZERO)
        if mm!=m or len(update)!=1:reject('update_effect','update must have the dot extent and one store')
        target,value=self.assignment(update[0]);expected=('+',('*',ii,ld),j)
        self.same_access(target,a,expected)
        if value[0]!='-' or not same(value[1],target):reject('update','update must subtract projection from its own prior element')
        x,y=self.product(value[2])
        if x[0]=='cell' and x[1]==v:x,y=y,x
        self.same_access(y,v,('*',ii,vs))
        if x!=acc:self.same_access(x,coef,j)
        consumer=''
        if len(body)==5:
            target,value=self.assignment(body[4])
            if target[0]!='ref' or target[1]==acc[1] or target[1] not in self.declarations or self.declarations[target[1]].extent.start.offset>=loop.extent.start.offset:reject('consumer','ordered consumer must be a prior local FP accumulator')
            if self.local_types[target[1]]!=(T.DOUBLE if self.context.scalar_type=='double' else T.FLOAT):reject('consumer','ordered consumer precision mismatch')
            if value[0]!='+' or value[1]!=target:reject('consumer','only sum += completed coefficient is supported after update')
            if value[2]!=acc:self.same_access(value[2],coef,j)
            consumer=self.declarations[target[1]].spelling
        live=''
        if not local:live=self.declarations[acc[1]].spelling
        roles=[self.view(a,ld),self.view(v,vs),self.view(coef,ONE)]
        if len({view.base_parameter for view in roles})!=3:reject('alias_binding','core views must originate in three separate pointer parameters; runtime overlap is guarded')
        if any(view.base_parameter==other.base_parameter and view.offset==other.offset for idx,view in enumerate(roles) for other in roles[idx+1:]):reject('alias_binding','identical static pointer views cannot establish independent roles')
        return ProjectionIR(self.context.scalar_type,*roles,self.to_ir(('ref',m)),self.to_ir(lo),self.to_ir(('ref',n)),
            coefficient_live_out=live,ordered_coefficient_consumer=consumer,
            live_ins=tuple(sorted({view.base_parameter for view in roles}|{self.params[m].spelling,self.params[n].spelling})),
            live_outs=tuple(sorted({roles[0].base_parameter,roles[2].base_parameter,*([live] if live else []),*([consumer] if consumer else [])})))
    def analyze_region(self):
        body=next((n for n in children(self.fn) if n.kind==K.COMPOUND_STMT),None)
        if body is None:reject('function','definition body required')
        found=[];failures=[]
        for index,stmt in enumerate(children(body)):
            if stmt.kind==K.FOR_STMT and sum(n.kind==K.FOR_STMT for n in walk(stmt))>=3:
                saved=(dict(self.aliases),set(self.locals),dict(self.local_types),dict(self.declarations))
                try:
                    ir=self.core(stmt);found.append((ir,stmt));self.phase='after';continue
                except ValueError as exc:
                    failures.append(exc);self.aliases,self.locals,self.local_types,self.declarations=saved
            if stmt.kind==K.RETURN_STMT and index!=len(children(body))-1:reject('control_exit','return before end of context unsupported')
            try:self.validate_context(stmt)
            except ValueError:
                if not found and failures:raise failures[-1]
                raise
        if len(found)!=1:raise (failures[0] if failures and not found else ValueError('exactly one projection region required'))
        ir,loop=found[0]
        return RegionBinding(ir,self.fn,loop,tuple(self.params.values()),
            tuple(sorted(self.effects['before']['read'])),tuple(sorted(self.effects['before']['write'])),
            tuple(sorted(self.effects['after']['read'])),tuple(sorted(self.effects['after']['write'])),tuple(self.bindings))

def analyze_projection_region(source,context=GSContext()):
    context_identity(context);name='/app/isac_projection_region.c';tu=_parse(source,context,name)
    functions=[f for f in tu.cursor.get_children() if f.kind==K.FUNCTION_DECL and f.is_definition() and f.location.file and f.location.file.name==name]
    if any(n.kind.name.endswith('_ATTR') for fn in functions for n in walk(fn)):reject('context_attribute','translation unit contains unproved function attributes')
    found=[];failures=[]
    for fn in functions:
        if sum(n.kind==K.FOR_STMT for n in walk(fn))<3:continue
        try:found.append(RegionRecognizer(fn,source.encode(),context).analyze_region())
        except ValueError as exc:failures.append(exc)
    if len(found)!=1:
        if failures and not found:raise failures[0]
        reject('region_count','one unambiguous supported projection region required')
    return found[0]

def discover_projection_plan(source,context=GSContext()):
    b=analyze_projection_region(source,context)
    return RegionPlan(TEMPLATE,hashlib.sha256(source.encode()).hexdigest(),context_identity(context),identity(b.ir),b.function.extent.start.offset,b.loop.extent.start.offset,b.loop.extent.end.offset)

def parse_projection_plan(payload):
    if type(payload) is not dict or set(payload)!=set(RegionPlan.__dataclass_fields__):reject('plan','exact region plan schema required')
    if payload['template_id']!=TEMPLATE:reject('plan','unsupported region template')
    for key in ('source_sha256','context_sha256','ir_sha256'):
        if type(payload[key]) is not str or not re.fullmatch('[0-9a-f]{64}',payload[key]):reject('plan','invalid region identity')
    for key in ('function_offset','start_offset','end_offset'):
        if type(payload[key]) is not int or payload[key]<0:reject('plan','invalid region source offsets')
    return RegionPlan(**payload)

def build_projection_candidate(source,plan,context=GSContext()):
    plan=parse_projection_plan(asdict(plan));expected=discover_projection_plan(source,context)
    if expected!=plan:reject('stale_plan','region source, IR or compile context changed')
    b=analyze_projection_region(source,context);raw=source.encode();fallback=raw[plan.start_offset:plan.end_offset].decode()
    replacement=generate_region(b.ir,fallback)
    result=raw[:plan.start_offset]+replacement.encode()+raw[plan.end_offset:]
    return '#include <immintrin.h>\n#include <stdint.h>\n'+result.decode()
