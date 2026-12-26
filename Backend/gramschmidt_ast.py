"""Semantic, fail-closed C99 modified Gram-Schmidt recognizer.

Development fixtures are PolyBench and small unit examples. Evaluation sources
are kept separately: no source/release digest participates in this recognizer.
"""
from dataclasses import dataclass
import re
import clang.cindex as c
from .checked_transformations import PlanRejected

K=c.CursorKind
T=c.TypeKind

def reject(code,detail): raise PlanRejected(code,detail)
def children(node): return list(node.get_children())
def unwrap(node):
    while node.kind in (K.UNEXPOSED_EXPR,K.PAREN_EXPR):
        ch=children(node)
        if len(ch)!=1: break
        node=ch[0]
    return node
def walk(node):
    yield node
    for ch in children(node): yield from walk(ch)
def uid(node): return node.get_usr()
def op(node,raw):
    ch=children(node)
    if len(ch)!=2: reject('expression','binary expression required')
    text=raw[ch[0].extent.end.offset:ch[1].extent.start.offset].decode()
    text=re.sub(r'/\*.*?\*/|//[^\n]*','',text,flags=re.S).strip()
    if text not in ('=','+=','-=','+','-','*','/','<','<=','>','>='): reject('expression','ambiguous operator or macro in computation')
    return text
def poly(expr):
    """Small integer polynomial; used ONLY for index/bound arithmetic."""
    if expr[0]=='num':
        if expr[1]!=int(expr[1]) or abs(expr[1])>8192: reject('index','small integer constants required')
        return {():int(expr[1])} if expr[1] else {}
    if expr[0]=='ref': return {(expr[1],):1}
    if expr[0] not in ('+','-','*'): reject('index','pure int +, - and * required')
    a,b=poly(expr[1]),poly(expr[2]);out=dict(a)
    if expr[0]=='*':
        out={}
        for x,v in a.items():
            for y,w in b.items():
                key=tuple(sorted(x+y));out[key]=out.get(key,0)+v*w
    else:
        for x,v in b.items(): out[x]=out.get(x,0)+(v if expr[0]=='+' else -v)
    return {k:v for k,v in out.items() if v}
def eq(a,b): return poly(a)==poly(b)
def same(a,b):
    if a[0]=='cell' and b[0]=='cell':
        return a[1]==b[1] and (a[2] is None and b[2] is None or a[2] is not None and b[2] is not None and eq(a[2],b[2])) and eq(a[3],b[3])
    return a==b
def interval(expr):
    if expr[0]=='num': return (expr[1],expr[1])
    if expr[0]=='ref': return (0,8192)
    lo,hi=interval(expr[1]);ll,hh=interval(expr[2])
    if expr[0]=='+': result=(lo+ll,hi+hh)
    elif expr[0]=='-': result=(lo-hh,hi-ll)
    elif expr[0]=='*':
        vals=[lo*ll,lo*hh,hi*ll,hi*hh];result=(min(vals),max(vals))
    else: reject('index','unsupported integer index operation')
    if result[0]<-2147483648 or result[1]>2147483647: reject('index_overflow','integer intermediate cannot be proved safe within guarded domain')
    return result
ZERO=('num',0)
ONE=('num',1)
def refexpr(node): return ('ref',uid(node))

@dataclass
class Shape:
    function: object
    column_loop: object
    matrices: dict
    strides: dict
    layout: str
    rows: object
    columns: object
    row_expression: str
    column_expression: str
    column_variable: str
    outer_variable: str
    parameters: tuple
    scalar_type: str

class Recognizer:
    def __init__(self,fn,raw,context):
        self.fn,self.raw,self.context=fn,raw,context
        self.params={uid(p):p for p in fn.get_arguments()}
        self.aliases={};self.matrix_types={};self.strides={};self.layout=None
        self.bound_source={};self.locals=set();self.local_types={}
        for p in self.params.values():
            typ=p.type.get_canonical()
            if typ.is_volatile_qualified() or typ.is_restrict_qualified(): reject('type','volatile/restrict parameters unsupported for alias-safe fallback')
            if typ.kind==T.INT: continue
            if typ.is_const_qualified(): reject('type','const matrix pointer parameter unsupported')
            if typ.kind in (T.CONSTANTARRAY,T.VARIABLEARRAY): row=typ.get_array_element_type()
            elif typ.kind==T.POINTER: row=typ.get_pointee().get_canonical()
            else: reject('signature','int bounds/strides and three matrix parameters required')
            if row.kind==T.CONSTANTARRAY:
                layout='2d';pitch=row.get_array_size();el=row.get_array_element_type().get_canonical()
                if pitch!=context.n_capacity+context.padding: reject('layout','2D row extent must match explicit compile context')
            elif row.kind in (T.FLOAT,T.DOUBLE): layout='flat';pitch=None;el=row
            else: reject('layout','only fixed 2D rows or flat pointers with explicit int stride')
            expected=T.DOUBLE if context.scalar_type=='double' else T.FLOAT
            if el.kind!=expected or el.is_volatile_qualified() or el.is_const_qualified(): reject('type','all matrices must have the context float/double type')
            if self.layout and self.layout!=layout: reject('layout','mixed storage forms unsupported')
            self.layout=layout;self.matrix_types[uid(p)]=p
        if len(self.matrix_types)!=3: reject('signature','three distinct matrix declarations required')
        if fn.result_type.kind!=T.VOID: reject('signature','void kernel required')
        if any(n.kind.name.endswith('_ATTR') for n in walk(fn)): reject('context','function attributes unsupported')
    def text(self,n): return self.raw[n.extent.start.offset:n.extent.end.offset].decode()
    def expr(self,node,depth=0):
        if depth>20: reject('expression','expression nesting limit exceeded')
        node=unwrap(node);ch=children(node)
        if node.kind==K.DECL_REF_EXPR:
            decl=node.referenced;key=uid(decl)
            if decl.type.is_volatile_qualified(): reject('type','volatile reference')
            if key in self.aliases: return self.aliases[key]
            if key not in self.params and key not in self.locals: reject('effects','global or unproved local reference')
            return ('ref',key)
        if node.kind in (K.INTEGER_LITERAL,K.FLOATING_LITERAL):
            txt=self.text(node).strip()
            if not txt:
                match=re.match(rb'SCALAR_VAL\(\s*([0-9.eE+\-fF]+)\s*\)',self.raw[node.extent.start.offset:])
                if match: txt=match[1].decode()
            # Only this audited literal macro from pinned PolyBench headers.
            match=re.fullmatch(r'SCALAR_VAL\(([^()]*)\)',txt)
            if match: txt=match[1]
            if not re.fullmatch(r'(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[fF]?',txt):
                reject('literal','unrecognized numeric literal expansion')
            return ('num',float(txt.rstrip('fF')))
        if node.kind==K.CSTYLE_CAST_EXPR:
            value=[x for x in ch if x.kind!=K.TYPE_REF]
            if len(value)==1 and unwrap(value[0]).kind in (K.INTEGER_LITERAL,K.FLOATING_LITERAL): return self.expr(value[0],depth+1)
            reject('type','only literal casts allowed')
        if node.kind==K.ARRAY_SUBSCRIPT_EXPR and len(ch)==2:
            base=unwrap(ch[0])
            if self.layout=='2d':
                bc=children(base)
                if base.kind!=K.ARRAY_SUBSCRIPT_EXPR or len(bc)!=2: reject('index','two direct array indices required')
                p=unwrap(bc[0]);row=self.expr(bc[1],depth+1);col=self.expr(ch[1],depth+1)
            else:
                p=base;row=None;col=self.expr(ch[1],depth+1)
            if p.kind!=K.DECL_REF_EXPR or uid(p.referenced) not in self.matrix_types: reject('index','matrix must be a direct parameter')
            key=uid(p.referenced)
            return ('cell',key,row,col)
        if node.kind==K.BINARY_OPERATOR and len(ch)==2:
            operator=op(node,self.raw)
            if operator not in ('+','-','*','/'): reject('expression','unsupported computation operator')
            return (operator,self.expr(ch[0],depth+1),self.expr(ch[1],depth+1))
        if node.kind==K.UNARY_OPERATOR and len(ch)==1:
            toks=[t.spelling for t in node.get_tokens()]
            if toks and toks[0]=='+': return self.expr(ch[0],depth+1)
            if toks and toks[0]=='-': return ('-',ZERO,self.expr(ch[0],depth+1))
        if node.kind==K.CALL_EXPR:
            callee=node.referenced
            args=list(node.get_arguments())
            if callee and callee.spelling in ('sqrt','sqrtf') and not callee.is_definition() and len(args)==1:
                loc=callee.location.file
                if loc and loc.name!=self.fn.location.file.name:
                    expected='sqrt' if self.context.scalar_type=='double' else 'sqrtf'
                    # PolyBench SQRT_FUN is sqrtf for float, sqrt for double.
                    if callee.spelling!=expected: reject('type','sqrt precision differs from matrix precision')
                    return ('sqrt',self.expr(args[0],depth+1))
            reject('effects','unknown call or local replacement of sqrt')
        reject('effects','unsupported AST expression: '+node.kind.name)
    def statements(self,node):
        return children(node) if node.kind==K.COMPOUND_STMT else [node]
    def declare(self,stmt,allow_zero=False):
        if stmt.kind!=K.DECL_STMT: reject('declaration','local declaration required')
        result=[]
        for decl in children(stmt):
            if decl.kind!=K.VAR_DECL or decl.type.is_volatile_qualified(): reject('declaration','plain local variables required')
            if decl.storage_class.name not in ('NONE','AUTO','REGISTER'): reject('storage_duration','static/extern local state is outside the independently initialized computation class')
            key=uid(decl);self.locals.add(key);self.local_types[key]=decl.type.get_canonical().kind
            init=[n for n in children(decl) if n.kind!=K.TYPE_REF]
            if len(init)>1: reject('declaration','simple scalar initializer required')
            if init:
                ex=self.expr(init[0])
                if decl.type.get_canonical().kind==T.INT:
                    poly(ex)
                    if any(sym not in self.params or self.params[sym].type.kind!=T.INT for term in poly(ex) for sym in term): reject('bounds','local bounds must use immutable int parameters')
                    self.aliases[key]=ex
                elif allow_zero and ex==ZERO and decl.type.get_canonical().kind==(T.DOUBLE if self.context.scalar_type=='double' else T.FLOAT): result.append(refexpr(decl))
                else: reject('declaration','only immutable integer bounds or zero accumulator initializers supported')
            elif decl.type.get_canonical().kind not in (T.INT,T.FLOAT,T.DOUBLE): reject('declaration','unsupported local type')
        return result
    def assignment(self,node):
        node=unwrap(node);ch=children(node)
        if node.kind not in (K.BINARY_OPERATOR,K.COMPOUND_ASSIGNMENT_OPERATOR) or len(ch)!=2: reject('effects','assignment required; other effects unsupported')
        operator=op(node,self.raw)
        if operator not in ('=','+=','-='): reject('effects','unsupported assignment')
        lhs,rhs=self.expr(ch[0]),self.expr(ch[1])
        if lhs[0]=='ref' and lhs[1] in self.aliases: reject('bounds','local bound is mutated')
        if lhs[0]=='ref' and lhs[1] in self.params: reject('bounds','parameter mutation unsupported')
        if operator!='=': rhs=(operator[0],lhs,rhs)
        return lhs,rhs
    def loop(self,node,start):
        ch=children(node)
        if node.kind!=K.FOR_STMT or len(ch)!=4: reject('loop','canonical forward for loop required')
        init,cond,inc,body=ch
        if init.kind==K.DECL_STMT:
            ds=children(init)
            if len(ds)!=1 or ds[0].type.kind!=T.INT: reject('loop','one int induction required')
            d=ds[0];self.locals.add(uid(d));vals=children(d)
            if len(vals)!=1: reject('loop','initialized induction required')
            var=refexpr(d);initial=self.expr(vals[0])
        else: var,initial=self.assignment(init)
        if var[0]!='ref' or var[1] in self.params or var[1] in self.aliases: reject('loop','local induction required')
        if not eq(initial,start): reject('loop','unexpected loop start')
        cc=children(cond)
        if cond.kind!=K.BINARY_OPERATOR or len(cc)!=2: reject('loop','simple loop condition required')
        cop=op(cond,self.raw);left,right=self.expr(cc[0]),self.expr(cc[1])
        if cop in ('>','>='): left,right=right,left;cop='<' if cop=='>' else '<='
        if left!=var or cop not in ('<','<='): reject('loop','forward induction bound required')
        bound=right if cop=='<' else ('+',right,ONE)
        po=poly(bound)
        if len(po)!=1 or next(iter(po.values()))!=1 or len(next(iter(po.keys())))!=1: reject('bounds','loop extent must be an immutable int bound')
        key=next(iter(po.keys()))[0]
        if key not in self.params or self.params[key].type.kind!=T.INT: reject('bounds','loop bound must resolve to int parameter')
        self.bound_source.setdefault(key,self.text(cc[1] if cop=='<' and left==self.expr(cc[0]) else cc[0]))
        inc=unwrap(inc);ic=children(inc)
        if inc.kind==K.UNARY_OPERATOR and len(ic)==1 and self.expr(ic[0])==var and any(t.spelling=='++' for t in inc.get_tokens()): pass
        else:
            a,b=self.assignment(inc)
            if a!=var or not eq(b,('+',var,ONE)): reject('loop','unit increment required')
        induction=next(n for n in walk(init) if n.kind==K.DECL_REF_EXPR).referenced if init.kind!=K.DECL_STMT else d
        if induction.type.kind!=T.INT: reject('loop','int induction required')
        return var,key,self.statements(body),induction.spelling
    def cell(self,ex,row,col,matrix=None):
        if ex[0]!='cell' or (matrix is not None and ex[1]!=matrix): reject('dependencies','unexpected matrix role')
        key=ex[1]
        interval(ex[3])
        if ex[2] is not None: interval(ex[2])
        if self.layout=='2d':
            if not eq(ex[2],row) or not eq(ex[3],col): reject('index','matrix indices do not match phase roles')
        else:
            p=poly(ex[3]);r=poly(row);co=poly(col)
            if len(r)!=1 or len(next(iter(r)))!=1: reject('index','direct row induction required')
            rkey=next(iter(r))[0];rest=dict(p)
            for term,v in co.items(): rest[term]=rest.get(term,0)-v
            rest={t:v for t,v in rest.items() if v}
            if len(rest)!=1: reject('index','flat index must equal row*stride+column')
            term,value=next(iter(rest.items()))
            if value!=1 or len(term)!=2 or rkey not in term: reject('index','flat index must equal row*stride+column')
            stride=list(term);stride.remove(rkey);stride=stride[0]
            if stride not in self.params or self.params[stride].type.kind!=T.INT: reject('layout','explicit immutable int stride parameter required')
            if key in self.strides and self.strides[key]!=stride: reject('layout','inconsistent matrix row strides')
            self.strides[key]=stride
        return key
    def product(self,ex):
        if ex[0]!='*': reject('dependencies','two-factor product required')
        return ex[1],ex[2]
    def accumulate(self,stmt,acc):
        lhs,rhs=self.assignment(stmt)
        if not same(lhs,acc) or rhs[0]!='+': reject('dependencies','sum accumulation required')
        if same(rhs[1],acc): return rhs[2]
        if same(rhs[2],acc): return rhs[1]
        reject('dependencies','sum must read its own prior value')
    def analyze(self):
        bodies=[n for n in children(self.fn) if n.kind==K.COMPOUND_STMT]
        if len(bodies)!=1: reject('function','function body required')
        statements=children(bodies[0]);pos=0
        while pos<len(statements) and statements[pos].kind==K.DECL_STMT:
            self.declare(statements[pos]);pos+=1
        if len(statements)!=pos+1: reject('effects','only declarations and one complete outer loop supported')
        outer=statements[pos];k,n,phases,kname=self.loop(outer,ZERO)
        if len(phases)!=5: reject('phases','expected norm, norm loop, diagonal R, Q normalization, projection loop')
        if phases[0].kind==K.DECL_STMT:
            accs=self.declare(phases[0],allow_zero=True)
            if len(accs)!=1: reject('norm','one zero norm accumulator required')
            norm=accs[0]
        else:
            norm,z=self.assignment(phases[0])
            if norm[0]!='ref' or norm[1] not in self.locals or z!=ZERO: reject('norm','zero local norm accumulator required')
        if self.local_types.get(norm[1])!=(T.DOUBLE if self.context.scalar_type=='double' else T.FLOAT): reject('type','norm accumulator precision must match matrices')
        i,m,nb,_=self.loop(phases[1],ZERO)
        if len(nb)!=1: reject('effects','norm loop has extra effects')
        p,q=self.product(self.accumulate(nb[0],norm));a=self.cell(p,i,k);self.cell(q,i,k,a)
        diag,sq=self.assignment(phases[2]);r=self.cell(diag,k,k)
        if sq!=('sqrt',norm): reject('norm','diagonal R must store sqrt of completed norm')
        i2,m2,qb,_=self.loop(phases[3],ZERO)
        if m2!=m or len(qb)!=1: reject('phases','normalization extent or effects differ')
        target,value=self.assignment(qb[0]);qrole=self.cell(target,i2,k)
        if value[0]!='/': reject('normalization','column normalization division required')
        self.cell(value[1],i2,k,a);self.cell(value[2],k,k,r)
        j,n2,projection,jname=self.loop(phases[4],('+',k,ONE))
        if n2!=n or m==n or len({a,r,qrole})!=3: reject('dependencies','distinct bounds and matrix roles required')
        if len(projection) not in (3,4): reject('phases','projection requires zero, dot, optional R write, update')
        local=len(projection)==4
        if local:
            accs=self.declare(projection[0],allow_zero=True)
            if len(accs)!=1: reject('dot','one local zero dot accumulator required')
            dot=accs[0]
        else:
            dot,z=self.assignment(projection[0]);self.cell(dot,k,j,r)
            if z!=ZERO: reject('dot','dot must start at zero')
        ii,mm,db,_=self.loop(projection[1],ZERO)
        if mm!=m or len(db)!=1: reject('effects','dot extent or extra effects')
        xp,yp=self.product(self.accumulate(db[0],dot))
        if xp[0]=='cell' and xp[1]==a: xp,yp=yp,xp
        self.cell(xp,ii,k,qrole);self.cell(yp,ii,j,a)
        if local:
            dest,val=self.assignment(projection[2]);self.cell(dest,k,j,r)
            if val!=dot: reject('dependencies','R write must follow completed dot')
        iii,mmm,ub,_=self.loop(projection[-1],ZERO)
        if mmm!=m or len(ub)!=1: reject('effects','update extent or extra effects')
        dest,val=self.assignment(ub[0]);self.cell(dest,iii,j,a)
        if val[0]!='-' or not same(val[1],dest): reject('update','A update must subtract projection from itself')
        xp,yp=self.product(val[2])
        if xp[0]=='cell' and xp[1]==r: xp,yp=yp,xp
        self.cell(xp,iii,k,qrole);self.cell(yp,k,j,r)
        used={m,n,*self.matrix_types,*self.strides.values()}
        if self.layout=='flat' and len(set(self.strides.values()))!=1: reject('layout','initial flat class requires one common explicit stride for A/R/Q')
        if used!=set(self.params): reject('signature','unused or unproved extra parameters')
        if any(uid(p) in self.strides.values() for p in (self.params[m],self.params[n])): reject('layout','stride must be explicit, separate from dimensions')
        # Reject collision with owned generator names before creating any code.
        if any(node.spelling.startswith('isac_gs_') for node in walk(self.fn)): reject('context','reserved generator identifier collision')
        return Shape(self.fn,phases[4],{'A':self.params[a].spelling,'R':self.params[r].spelling,'Q':self.params[qrole].spelling},
            {role:self.params[self.strides[key]].spelling for role,key in [('A',a),('R',r),('Q',qrole)]} if self.layout=='flat' else {},
            self.layout,self.params[m],self.params[n],self.params[m].spelling,self.params[n].spelling,jname,kname,
            tuple(self.params.values()),self.context.scalar_type)

def find_functions(tu):
    """Coarse AST candidates; legality is reported separately by discover_shape."""
    return [fn for fn in tu.cursor.get_children() if fn.kind==K.FUNCTION_DECL and fn.is_definition()
        and fn.location.file and fn.location.file.name==tu.spelling
        and sum(n.kind==K.FOR_STMT for n in walk(fn))>=6
        and any(n.kind==K.ARRAY_SUBSCRIPT_EXPR for n in walk(fn))]

def discover_shape(tu,source,context):
    raw=source.encode();matches=[];failures=[]
    for fn in tu.cursor.get_children():
        if fn.kind!=K.FUNCTION_DECL or not fn.is_definition() or not fn.location.file or fn.location.file.name!=tu.spelling: continue
        if any(n.kind.name.endswith('_ATTR') for n in walk(fn)): reject('context','translation unit contains unsupported function attributes')
        # Computational discovery prefilter, independent of function/variable names.
        if fn not in find_functions(tu): continue
        try: matches.append(Recognizer(fn,raw,context).analyze())
        except PlanRejected as exc: failures.append(exc)
    if len(matches)==1: return matches[0]
    if len(matches)>1: reject('function','ambiguous: multiple supported Gram-Schmidt functions')
    if failures: raise failures[0]
    reject('not_found','no full six-loop Gram-Schmidt candidate found')
