"""Literal source effects for a bounded checklist, never a transformation recipe."""
from .candidate_patch import function_contract,digest
import json


def source_obligations(source):
    _,function,_=function_contract(source)
    raw=source.encode();writes=[];returns=[];guards=[];exits=[];headers=[];calls=[];types={};updates=[]
    def text(node):
        return raw[node.extent.start.offset:node.extent.end.offset].decode()
    def expression(node,depth=0):
        """Literal typed AST grouping; opaque leaves are never algebraically simplified."""
        kind=node.kind.name;children=list(node.get_children());dtype=node.type.get_canonical().spelling
        if depth>=8:
            literal=text(node)
            return ['opaque_partial' if len(literal)>160 else 'opaque',dtype,literal[:160]]
        if kind in {'UNEXPOSED_EXPR','PAREN_EXPR'} and len(children)==1:
            child=children[0];value=expression(child,depth+1)
            return value if child.type.get_canonical().spelling==dtype else ['convert',dtype,value]
        if kind in {'CSTYLE_CAST_EXPR','CXX_STATIC_CAST_EXPR'}:
            operands=[c for c in children if c.kind.name not in {'TYPE_REF','NAMESPACE_REF','TEMPLATE_REF'}]
            if len(operands)==1:return ['cast',dtype,expression(operands[0],depth+1)]
        if kind=='BINARY_OPERATOR' and len(children)==2:
            op=''.join(t.spelling for t in node.get_tokens()
                if children[0].extent.end.offset<=t.extent.start.offset<children[1].extent.start.offset)
            return [op,dtype,expression(children[0],depth+1),expression(children[1],depth+1)]
        if kind=='CALL_EXPR':return ['call',dtype,node.spelling,[expression(a,depth+1) for a in node.get_arguments()]]
        if kind in {'ARRAY_SUBSCRIPT_EXPR','DECL_REF_EXPR','INTEGER_LITERAL','FLOATING_LITERAL'}:
            return [dtype,text(node)[:160]]
        literal=text(node)
        return ['opaque_partial' if len(literal)>160 else 'opaque',dtype,literal[:160]]
    def visit(node):
        kind=node.kind.name;children=list(node.get_children())
        if kind in {'BINARY_OPERATOR','COMPOUND_ASSIGNMENT_OPERATOR'} and len(children)==2:
            operator=''.join(t.spelling for t in node.get_tokens()
                if children[0].extent.end.offset<=t.extent.start.offset<children[1].extent.start.offset)
            if operator in {'=','+=','-=','*=','/=','&=','|=','^=','<<=','>>='}:
                writes.append(text(node)[:400])
                dtype=children[0].type.get_canonical().spelling
                if dtype in {'float','double','long double'}:
                    rhs=children[1];tree=expression(rhs)
                    if len(json.dumps(tree,separators=(',',':')).encode())>700:
                        literal=text(rhs)
                        tree=['opaque_partial' if len(literal)>400 else 'opaque',
                              rhs.type.get_canonical().spelling,literal[:400]]
                    updates.append({'lhs':text(children[0])[:160],'lhs_type':dtype,
                        'assignment_operator':operator,'reads_previous_lhs':operator!='=',
                        'rhs_tree':tree})
        elif kind=='UNARY_OPERATOR' and any(t.spelling in {'++','--'} for t in node.get_tokens()):
            writes.append(text(node)[:400])
        if kind=='RETURN_STMT':returns.append(text(node)[:400])
        if kind=='IF_STMT' and children:guards.append(text(children[0])[:400])
        if kind in {'GOTO_STMT','BREAK_STMT','CONTINUE_STMT'}:exits.append(text(node)[:200])
        if kind=='FOR_STMT' and children:
            body=children[-1]
            headers.append(raw[node.extent.start.offset:body.extent.start.offset].decode()[:400])
        if kind=='CALL_EXPR':calls.append(text(node)[:400])
        if kind=='ARRAY_SUBSCRIPT_EXPR':
            dtype=node.type.get_canonical().spelling
            if dtype in {'float','double','int','long double'}:types[text(node)[:160]]=dtype
        for child in children:visit(child)
    visit(function)
    def bounded(values):return list(dict.fromkeys(values))[:12]
    return {'policy':'typed_source_effects_v2','source_sha256':digest(source),
        'writes_and_updates':bounded(writes),'return_statements':bounded(returns),
        'control_predicates':bounded(guards),'early_exits':bounded(exits),
        'loop_headers':bounded(headers),'calls':bounded(calls),
        'access_types':dict(list(types.items())[:12]),'numerical_assignments':updates[:12],
        'tree_scope':'Literal AST grouping, at most 700 encoded bytes per RHS tree; larger expressions are opaque source excerpts, marked partial when truncated. Complete SOURCE is never truncated.',
        'compound_assignment_rule':'Compound op= reads the old lhs and combines it with the ENTIRE rhs value, with C++ usual conversions and final lhs conversion. Keep RHS grouping; never replace += by = or reassociate lhs into a nested RHS.',
        'provenance':'Literal statements from the SOURCE function AST; no candidate or held-out data.',
        'limit':'At most twelve distinct items per category; complete SOURCE remains the semantic reference.',
        'obligation':'Preserve all original observable effects, return values, state, control selection and exact FP expression trees. Equivalent implementations may restructure these statements; this checklist is not a dependence proof.'}
