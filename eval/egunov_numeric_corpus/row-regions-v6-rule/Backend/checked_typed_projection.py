"""Checked dot -> scale -> store -> update region, retaining typed AST semantics.

V1 remains frozen for historical reproduction. This rule has no filename or
known-release predicates; a plan binds bytes, compile context and ordered IR.
"""
from dataclasses import asdict,replace
import hashlib
from .checked_gramschmidt import GSContext,context_identity,_parse
from .checked_projection_region import RegionRecognizer,RegionPlan,parse_projection_plan,RegionBinding
from .gramschmidt_ast import K,T,children,walk,uid,unwrap,op,poly,eq,ZERO,ONE,reject
from .typed_projection_ir import Expression as E,Operation,TypedProjectionIR,identity,nodes,generate_typed_region

TEMPLATE='projection_region.typed.v2'
CTYPES={T.FLOAT:'float',T.DOUBLE:'double',T.INT:'int'}
def base(expr):
    while expr.kind in ('cast','group'):expr=expr.args[0]
    return expr
def references(expr):return {n.value for n in nodes(expr) if n.kind=='variable'}
def cast(expr,dtype,reason):return expr if expr.ctype==dtype else E('cast',dtype,args=(expr,),conversion=reason)
def index_same(left,right):
    def old(expr):
        if expr[0]=='constant':return ('num',expr[1])
        if expr[0] in ('axis','parameter'):return ('ref',expr[0]+':'+expr[1])
        return (expr[0],old(expr[1]),old(expr[2]))
    return eq(old(left),old(right))

class TypedRecognizer(RegionRecognizer):
    def index(self,expr,axes):
        if expr[0]=='num':return ('constant',int(expr[1]))
        if expr[0]=='ref':
            if expr[1] in axes:return ('axis',axes[expr[1]])
            if expr[1] not in self.params:reject('index','index must resolve to parameter or induction')
            return ('parameter',self.params[expr[1]].spelling)
        return (expr[0],self.index(expr[1],axes),self.index(expr[2],axes))
    def typed(self,node,axes=None,depth=0):
        if depth>30:reject('expression_depth','typed expression nesting limit exceeded')
        axes=axes or {};kind=node.kind;ch=children(node);typ=node.type.get_canonical()
        if typ.kind not in CTYPES:reject('expression_type','typed numeric expression must be int, float or double')
        dtype=CTYPES[typ.kind]
        if kind in (K.UNEXPOSED_EXPR,K.PAREN_EXPR):
            if len(ch)!=1:reject('expression','single expression wrapper required')
            expr=self.typed(ch[0],axes,depth+1)
            if kind==K.PAREN_EXPR:expr=E('group',expr.ctype,args=(expr,))
            return cast(expr,dtype,'implicit_AST_conversion')
        if kind==K.CSTYLE_CAST_EXPR:
            values=[x for x in ch if x.kind!=K.TYPE_REF]
            if len(values)!=1:reject('cast','one typed cast operand required')
            expr=self.typed(values[0],axes,depth+1)
            if dtype=='int' and expr.ctype!='int':reject('cast','FP-to-int conversions are outside this first typed class')
            return E('cast',dtype,args=(expr,),conversion='explicit_C_cast')
        if kind in (K.INTEGER_LITERAL,K.FLOATING_LITERAL):
            import re
            value=self.text(node).strip()
            if not re.fullmatch(r'(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[fF]?',value):reject('literal','typed literal must have a direct audited numeric spelling')
            return E('literal',dtype,value)
        if kind==K.DECL_REF_EXPR:
            key=uid(node.referenced)
            if key in axes:reject('induction_value','induction-dependent FP values need lane-wise lowering; only memory indices use induction in this first class')
            if key not in self.params and key not in self.locals:reject('effects','global or unproved typed reference')
            if node.referenced.type.is_volatile_qualified():reject('type','volatile scalar unsupported')
            return E('variable',dtype,node.referenced.spelling)
        if kind==K.ARRAY_SUBSCRIPT_EXPR:
            ex=self.expr(node)
            return E('memory',dtype,(self.params.get(ex[1]) or self.declarations[ex[1]]).spelling,index=self.index(ex[3],axes))
        if kind==K.BINARY_OPERATOR and len(ch)==2:
            operator=op(node,self.raw)
            if operator not in ('+','-','*','/'):reject('typed_operator','only pure arithmetic in typed expressions')
            return E(operator,dtype,args=tuple(self.typed(x,axes,depth+1) for x in ch))
        if kind==K.UNARY_OPERATOR and len(ch)==1:
            tokens=list(node.get_tokens())
            if not tokens or tokens[0].spelling not in ('+','-'):reject('effects','increment/address/effect in FP expression')
            return E('unary'+tokens[0].spelling,dtype,args=(self.typed(ch[0],axes,depth+1),))
        if kind==K.CALL_EXPR:reject('unknown_call','unknown call in typed computation')
        reject('typed_expression','unsupported typed AST expression: '+kind.name)
    def assign(self,stmt,phase,axes=None):
        declaration=stmt.kind==K.DECL_STMT
        if declaration:
            ds=children(stmt)
            if len(ds)!=1:reject('intermediate_declaration','one intermediate declaration per operation required')
            decl=ds[0];key=uid(decl);typ=decl.type.get_canonical()
            if decl.storage_class.name not in ('NONE','AUTO','REGISTER'):reject('storage_duration','dot/scaling intermediates must have automatic per-iteration storage; static/extern state is not independent')
            if any(d.spelling==decl.spelling and k!=key for k,d in {**self.params,**self.declarations}.items()):reject('shadowing','FP intermediate shadowing is outside first typed class')
            if typ.kind not in (T.FLOAT,T.DOUBLE) or typ.is_volatile_qualified():reject('type','intermediate must be plain float/double')
            initial=[x for x in children(decl) if x.kind!=K.TYPE_REF]
            if len(initial)!=1:reject('uninitialized_intermediate','intermediate needs a single initializer')
            self.locals.add(key);self.local_types[key]=typ.kind;self.declarations[key]=decl
            target=E('variable',CTYPES[typ.kind],decl.spelling);expression=self.typed(initial[0],axes)
            if target.value in references(expression):reject('uninitialized_intermediate','initializer reads its own intermediate')
        else:
            stmt=unwrap(stmt);ch=children(stmt)
            if stmt.kind not in (K.BINARY_OPERATOR,K.COMPOUND_ASSIGNMENT_OPERATOR) or len(ch)!=2:reject('effect','only typed assignments in this phase')
            operator=op(stmt,self.raw)
            if operator not in ('=','+=','-='):reject('assignment','only =, += and -= are supported')
            target=self.typed(ch[0],axes);expression=self.typed(ch[1],axes)
            if target.kind=='variable':
                decl=unwrap(ch[0]).referenced;key=uid(decl)
                if key not in self.declarations or target.ctype not in ('float','double'):reject('scalar_write','only private FP local assignments supported')
            elif target.kind!='memory':reject('target','unproved typed assignment destination')
            if operator!='=':
                common='double' if 'double' in (target.ctype,expression.ctype) else 'float' if 'float' in (target.ctype,expression.ctype) else 'int'
                expression=E(operator[0],common,args=(cast(target,common,'usual_arithmetic_conversion'),cast(expression,common,'usual_arithmetic_conversion')))
        converted=cast(expression,target.ctype,'assignment_conversion')
        return Operation(phase,target,converted,declaration,'assignment_conversion' if expression.ctype!=target.ctype else '')
    def context_declare(self,stmt):
        # Preserve int/pointer binding analysis; record full typed FP initializers.
        for decl in children(stmt):
            if decl.storage_class.name not in ('NONE','AUTO','REGISTER'):reject('storage_duration','persistent context state is outside the first typed class')
            if decl.type.get_canonical().kind not in (T.FLOAT,T.DOUBLE):
                super().context_declare(stmt);return
        for decl in children(stmt):
            key=uid(decl);initial=[x for x in children(decl) if x.kind!=K.TYPE_REF]
            if len(initial)!=1 or decl.type.is_volatile_qualified():reject('context_declaration','one pure initialized FP local required')
            self.locals.add(key);self.local_types[key]=decl.type.get_canonical().kind;self.declarations[key]=decl
            expression=self.typed(initial[0])
            if decl.spelling in references(expression):reject('uninitialized_context','initializer reads uninitialized local')
            self.typed_effects(expression)
    def typed_effects(self,expr,mode='read'):
        for n in nodes(expr):
            if n.kind=='variable':self.effects[self.phase][mode].add(n.value)
            if n.kind=='memory':
                key=next(key for key,d in {**self.params,**self.declarations}.items() if d.spelling==n.value and key in self.ptrs)
                self.effects[self.phase][mode].add(self.params[self.ptrs[key][0]].spelling)
    def validate_context(self,stmt,depth=0):
        if stmt.kind in (K.BINARY_OPERATOR,K.COMPOUND_ASSIGNMENT_OPERATOR):
            operation=self.assign(stmt,'context');self.typed_effects(operation.target,'write');self.typed_effects(operation.expression);return
        super().validate_context(stmt,depth)
    def core(self,loop):
        for node in walk(loop):
            if node.kind in (K.IF_STMT,K.SWITCH_STMT,K.CONDITIONAL_OPERATOR):reject('conditional_region','conditions inside dot/scale/store/update are not supported')
            if node.kind in (K.BREAK_STMT,K.CONTINUE_STMT,K.GOTO_STMT,K.RETURN_STMT):reject('control_exit','early exit inside computation region')
            if node.kind==K.CALL_EXPR:reject('unknown_call','call inside computation region')
        parts=children(loop)
        if len(parts)!=4 or parts[0].kind!=K.DECL_STMT:reject('loop_live_out','column induction must be local to its loop')
        vals=children(children(parts[0])[0])
        if len(vals)!=1:reject('loop','initialized column induction required')
        lo=self.pure_int(self.expr(vals[0]));j,n,body,_=self.loop(loop,lo)
        if len(body)<5 or body[1].kind!=K.FOR_STMT or body[-1].kind!=K.FOR_STMT:reject('phase_order','only dot -> explicit scaling -> coefficient store -> update is supported')
        axes={j[1]:'column'};seed=self.assign(body[0],'dot_seed',axes)
        if seed.target.kind!='variable' or any(x.kind=='memory' for x in nodes(seed.expression)):reject('dot_seed','dot initializer must be a pure private scalar value')
        i,m,dot,_=self.loop(body[1],ZERO)
        if len(dot)!=1:reject('dot_effect','dot loop has one typed accumulator assignment')
        pp=children(body[1])
        if pp[0].kind!=K.DECL_STMT:reject('loop_live_out','dot induction must be declared inside loop')
        dot_op=self.assign(dot[0],'dot',{**axes,i[1]:'row'})
        value=base(dot_op.expression)
        if dot_op.target!=seed.target or value.kind!='+':reject('dot_shape','dot must accumulate one two-read product')
        left,right=map(base,value.args)
        if right==seed.target:left,right=right,left
        if left!=seed.target or right.kind!='*':reject('dot_shape','dot must add its own accumulator and product')
        x,y=map(base,right.args)
        if x.kind!='memory' or y.kind!='memory':reject('dot_shape','dot requires exactly two memory reads')
        def access(expr):
            node=next((node for node in walk(dot[0]) if node.kind==K.ARRAY_SUBSCRIPT_EXPR and self.text(unwrap(children(node)[0]))==expr.value),None)
            if node is None:reject('memory','cannot bind typed memory leaf')
            return self.expr(node)
        xx,yy=access(x),access(y)
        def stride(ex):
            rest=poly(ex[3]).copy()
            for term,v in poly(j).items():rest[term]=rest.get(term,0)-v
            rest={term:v for term,v in rest.items() if v}
            if len(rest)!=1:return None
            term,v=next(iter(rest.items()))
            if v!=1 or len(term)!=2 or i[1] not in term:return None
            keys=list(term);keys.remove(i[1]);key=keys[0]
            return ('ref',key) if key in self.params and self.params[key].type.get_canonical().kind==T.INT else None
        ld=stride(xx)
        if ld is None:xx,yy=yy,xx;ld=stride(xx)
        if ld is None:reject('matrix_layout','matrix index must be row*explicit_stride+column')
        if eq(yy[3],i):vs=ONE
        elif eq(yy[3],('*',i,ld)):vs=ld
        else:reject('vector_layout','vector step must be one or matrix stride')
        a,v=xx[1],yy[1];operations=[seed,dot_op];derived={seed.target.value};scaled=set()
        def scale_shape(expr):
            stripped=base(expr)
            if stripped.kind=='variable' and stripped.value in derived:return 1,False
            if not references(expr)&derived:return 0,False
            if stripped.kind not in ('*','/'):reject('scale_shape','scaling must preserve a single dot-derived multiplicative chain')
            lc,lm=scale_shape(stripped.args[0]);rc,rm=scale_shape(stripped.args[1])
            if lc+rc!=1 or stripped.kind=='/' and rc:reject('scale_shape','nonlinear/inverse-dot scaling is outside first class')
            return lc+rc,True
        for stmt in body[2:-2]:
            operation=self.assign(stmt,'scale',axes)
            if operation.target.kind!='variable' or any(x.kind=='memory' for x in nodes(operation.expression)):reject('scale_effect','scaling can only assign pure private scalar intermediates')
            count,multiplied=scale_shape(operation.expression)
            if count!=1:reject('scale_dependency','scaling must depend on the completed dot')
            depended=references(operation.expression)&scaled
            if multiplied or depended:scaled.add(operation.target.value)
            derived.add(operation.target.value);operations.append(operation)
        if not scaled:reject('missing_scale','an explicit dot scaling operation before the store is required')
        stored=self.assign(body[-2],'coefficient_store',axes)
        if stored.target.kind!='memory' or not index_same(stored.target.index,self.index(j,axes)) or base(stored.expression).kind!='variable' or base(stored.expression).value not in derived:reject('coefficient_store','store must follow scaling and copy one completed scalar value, with explicit conversions')
        coef=next(key for key,d in {**self.params,**self.declarations}.items() if d.spelling==stored.target.value and key in self.ptrs)
        ii,mm,update,_=self.loop(body[-1],ZERO)
        if mm!=m or len(update)!=1 or children(body[-1])[0].kind!=K.DECL_STMT:reject('update_effect','update needs same row extent and one assignment with local induction')
        upd=self.assign(update[0],'update',{**axes,ii[1]:'row'});target=upd.target;rhs=base(upd.expression)
        ai=self.index(('+',('*',ii,ld),j),{**axes,ii[1]:'row'});vi=self.index(('*',ii,vs),{**axes,ii[1]:'row'})
        aname=(self.params.get(a) or self.declarations[a]).spelling
        if target.kind!='memory' or target.value!=aname or not index_same(target.index,ai):reject('update_index','matrix update index differs from the dot column/row')
        prior=base(rhs.args[0]) if rhs.kind=='-' else None
        if rhs.kind!='-' or prior.kind!='memory' or prior.value!=target.value or not index_same(prior.index,target.index):reject('update_shape','update must subtract from its own matrix element')
        term=base(rhs.args[1])
        if term.kind!='*':reject('update_shape','update requires coefficient times shared vector')
        x,y=map(base,term.args)
        if x.kind=='memory' and x.value==(self.params.get(v) or self.declarations[v]).spelling:x,y=y,x
        vecname=(self.params.get(v) or self.declarations[v]).spelling
        if y.kind!='memory' or y.value!=vecname or not index_same(y.index,vi):reject('update_vector','update vector or row index differs from dot role')
        if x.kind=='variable':
            if x.value not in scaled:reject('update_coefficient','update must use a completed scaled value')
        elif x.kind=='memory':
            if x.value!=stored.target.value or not index_same(x.index,self.index(j,axes)):reject('update_coefficient','update must read the coefficient stored for this column')
        else:reject('update_coefficient','update requires a scaled scalar or the coefficient just stored')
        operations += [stored,upd]
        roles=[self.view(a,ld),self.view(v,vs),self.view(coef,ONE)]
        if len({role.base_parameter for role in roles})!=3:reject('alias_binding','three separate base parameters required; runtime intersections use fallback')
        for key in (a,coef):
            decl=self.params.get(key) or self.declarations[key]
            if decl.type.get_canonical().get_pointee().is_const_qualified():reject('type','matrix/coefficient destinations must be writable')
        written={o.target.value for o in operations if o.target.kind=='variable'};defined=set()
        for operation in operations:
            read=references(operation.expression)&written
            if not read<=defined:reject('loop_carried_scalar','scalar value from a previous column enters this column; independent SIMD columns cannot be proved')
            if operation.target.kind=='variable':defined.add(operation.target.value)
        # Reject varying integer arithmetic/conversions, including hidden implicit nodes.
        for operation in operations:
            for node in nodes(operation.expression):
                if node.ctype=='int' and (references(node)&written or any(x.kind=='memory' for x in nodes(node))):reject('integer_varying','varying integer conversions outside first typed class')
        external=tuple(sorted(name for name in written if any(d.spelling==name and d.extent.start.offset<loop.extent.start.offset for d in self.declarations.values())))
        ins={n.value for o in operations for n in nodes(o.expression) if n.kind=='variable' and n.value not in written}
        def bindings(expr):
            if expr[0]=='parameter':ins.add(expr[1])
            elif expr[0] in ('+','-','*'):bindings(expr[1]);bindings(expr[2])
        ranges=[self.to_ir(('ref',m)),self.to_ir(lo),self.to_ir(('ref',n))]
        for expression in ranges:bindings(expression)
        for role in roles:ins.add(role.base_parameter);bindings(role.offset);bindings(role.row_stride)
        return TypedProjectionIR(self.context.scalar_type,*roles,*ranges,tuple(operations),external,tuple(sorted(ins)),tuple(sorted({roles[0].base_parameter,roles[2].base_parameter,*external})))

def analyze_typed_projection(source,context=GSContext()):
    context_identity(context);name='/app/isac_typed_projection.c';tu=_parse(source,context,name)
    functions=[n for n in tu.cursor.get_children() if n.kind==K.FUNCTION_DECL and n.is_definition() and n.location.file and n.location.file.name==name]
    if any(n.kind.name.endswith('_ATTR') for fn in functions for n in walk(fn)):reject('context_attribute','unproved function attributes in translation unit')
    bindings=[];failures=[]
    for fn in functions:
        if sum(n.kind==K.FOR_STMT for n in walk(fn))<3:continue
        try:bindings.append(TypedRecognizer(fn,source.encode(),context).analyze_region())
        except ValueError as exc:failures.append(exc)
    if len(bindings)!=1:
        if failures and not bindings:raise failures[0]
        reject('region_count','one unambiguous dot-scale-store-update region required')
    return bindings[0]

def discover_typed_plan(source,context=GSContext()):
    b=analyze_typed_projection(source,context)
    return RegionPlan(TEMPLATE,hashlib.sha256(source.encode()).hexdigest(),context_identity(context),identity(b.ir),b.function.extent.start.offset,b.loop.extent.start.offset,b.loop.extent.end.offset)

def build_typed_candidate(source,plan,context=GSContext()):
    # Reuse the exact plan validation schema; only the supported template differs.
    from .checked_projection_region import TEMPLATE as OLD
    checked=parse_projection_plan({**asdict(plan),'template_id':OLD})
    if plan.template_id!=TEMPLATE:reject('plan','typed v2 template required')
    if discover_typed_plan(source,context)!=plan:reject('stale_plan','source, typed IR or compile context changed')
    b=analyze_typed_projection(source,context);raw=source.encode()
    replacement=generate_typed_region(b.ir,raw[plan.start_offset:plan.end_offset].decode())
    return '#include <immintrin.h>\n#include <stdint.h>\n'+(raw[:plan.start_offset]+replacement.encode()+raw[plan.end_offset:]).decode()
