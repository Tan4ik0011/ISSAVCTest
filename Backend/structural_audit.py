"""Fail-closed symbolic traces for a small, declared class of transformations.

This audits existing candidate code; it never generates or repairs code. Other
algorithms remain reviewable and are never accepted on a model's own verdict.
"""
from .candidate_patch import function_contract, digest, validate_candidate, harness_contract


class Unsupported(ValueError):pass


class UnsupportedInduction(Unsupported):
    pass


class UnsupportedBinding(Unsupported):
    pass


def _check_domain_bindings(function, size):
    """Keep size and memory names bound to the declared harness objects."""
    memory_types = {'POINTER', 'CONSTANTARRAY', 'INCOMPLETEARRAY', 'VARIABLEARRAY'}
    reserved = {size}
    reserved.update(
        parameter.spelling for parameter in function.get_arguments()
        if parameter.type.get_canonical().kind.name in memory_types
    )
    nodes = list(function.walk_preorder())
    for node in nodes:
        declaration = node.referenced if node.kind.name == 'DECL_REF_EXPR' else None
        if (
            declaration and declaration.kind.name == 'VAR_DECL'
            and declaration.semantic_parent.kind.name == 'TRANSLATION_UNIT'
            and declaration.type.get_canonical().kind.name in memory_types
        ):
            reserved.add(declaration.spelling)
    for node in nodes:
        if node.kind.name == 'VAR_DECL' and node.spelling in reserved:
            raise UnsupportedBinding(
                'Shadowed size or pointer domain binding: ' + node.spelling
            )


def _op(node,children):
    return ''.join(t.spelling for t in node.get_tokens()
        if children[0].extent.end.offset<=t.extent.start.offset<children[1].extent.start.offset)


def _unwrap(node):
    arithmetic = {
        'BOOL', 'CHAR_U', 'UCHAR', 'CHAR16', 'CHAR32', 'USHORT', 'UINT', 'ULONG',
        'ULONGLONG', 'UINT128', 'CHAR_S', 'SCHAR', 'WCHAR', 'SHORT', 'INT',
        'LONG', 'LONGLONG', 'INT128', 'FLOAT', 'DOUBLE', 'LONGDOUBLE',
    }
    while node.kind.name in {'UNEXPOSED_EXPR', 'PAREN_EXPR'}:
        children = list(node.get_children())
        if len(children) != 1:
            break
        target = node.type.get_canonical()
        operand = children[0].type.get_canonical()
        # libclang represents integral narrowing and float-to-int conversion
        # with the same UNEXPOSED_EXPR wrapper as ordinary lvalue reads. Only
        # same-type scalar wrappers are transparent to an exact trace.
        if (
            node.kind.name == 'UNEXPOSED_EXPR'
            and target.kind.name in arithmetic
            and target.spelling != operand.spelling
        ):
            break
        node = children[0]
    return node


def _affine(node):
    node=_unwrap(node);kind=node.kind.name;children=list(node.get_children())
    if kind=='INTEGER_LITERAL':return ({},int(''.join(t.spelling for t in node.get_tokens()).rstrip('uUlL'),0))
    if kind=='DECL_REF_EXPR':return ({node.spelling:1},0)
    if kind=='BINARY_OPERATOR' and len(children)==2:
        op=_op(node,children)
        if op not in {'+','-'}:raise Unsupported('Non-affine address or guard')
        left,lv=_affine(children[0]);right,rv=_affine(children[1]);sign=1 if op=='+' else -1
        result=dict(left)
        for key,value in right.items():result[key]=result.get(key,0)+sign*value
        return ({k:v for k,v in result.items() if v},lv+sign*rv)
    raise Unsupported('Unsupported address or guard')


def _header(loop,size,external=None,*,start=0):
    parts=list(loop.get_children())
    if loop.kind.name!='FOR_STMT' or len(parts) not in {3,4}:raise Unsupported('Only counted for loops supported')
    initial=parts[0] if len(parts)==4 else None
    if initial:
        declarations=list(initial.get_children())
        if initial.kind.name!='DECL_STMT' or len(declarations)!=1:raise Unsupported('Unsupported induction initializer')
        declaration=declarations[0];values=list(declaration.get_children())
        if declaration.type.get_canonical().spelling != 'int':
            raise UnsupportedInduction(
                'Unsupported induction type: the declared size-domain audit '
                'requires int without narrowing or unsigned wrap'
            )
        if len(values) != 1 or _affine(values[0]) != ({}, start):
            raise Unsupported('Unsupported induction start')
        _guard_interval(values[0], {})
        variable=declaration.spelling
    else:variable=external
    if not variable:raise Unsupported('Missing induction variable')
    condition,increment,body=parts[-3:]
    terms=list(condition.get_children())
    if condition.kind.name!='BINARY_OPERATOR' or len(terms)!=2:raise Unsupported('Unsupported loop condition')
    op=_op(condition,terms);left,lv=_affine(terms[0]);right,rv=_affine(terms[1])
    diff=dict(left)
    for key,value in right.items():diff[key]=diff.get(key,0)-value
    if {k:v for k,v in diff.items() if v}!={variable:1,size:-1} or op not in {'<','<='}:
        raise Unsupported('Unsupported counted loop bound')
    capacity=lv-rv+(1 if op=='<' else 0)
    inc=list(increment.get_children());tokens=[t.spelling for t in increment.get_tokens()]
    if inc and _unwrap(inc[0]).type.get_canonical().spelling != 'int':
        raise UnsupportedInduction(
            'Unsupported induction type: the declared size-domain audit '
            'requires int without narrowing or unsigned wrap'
        )
    if increment.kind.name=='UNARY_OPERATOR' and '++' in tokens and len(inc)==1 and _unwrap(inc[0]).spelling==variable:
        step=1
    elif increment.kind.name=='COMPOUND_ASSIGNMENT_OPERATOR' and len(inc)==2 and _op(increment,inc)=='+=' and _unwrap(inc[0]).spelling==variable:
        terms,step=_affine(inc[1])
        if terms:raise Unsupported('Dynamic loop step')
        _guard_interval(inc[1], {})
    else:raise Unsupported('Unsupported induction update')
    if not 1<=step<=16:raise Unsupported('Unsupported loop width')
    return variable,step,capacity,body,initial is not None


def _constant(node,bindings):
    node=_unwrap(node);dtype=node.type.get_canonical().spelling;parts=list(node.get_children())
    if node.kind.name=='UNEXPOSED_EXPR' and len(parts)==1 and dtype in {'float','double'}:
        return ('convert',dtype,_constant(parts[0],bindings))
    if node.kind.name in {'FLOATING_LITERAL','INTEGER_LITERAL'}:
        return ('constant',dtype,tuple(t.spelling for t in node.get_tokens()))
    if node.kind.name=='DECL_REF_EXPR' and node.spelling in bindings:return bindings[node.spelling]
    if node.kind.name=='DECL_REF_EXPR' and node.referenced and node.referenced.kind.name=='PARM_DECL' and dtype in {'float','double'}:
        return ('parameter',dtype,node.spelling)
    if node.kind.name=='CSTYLE_CAST_EXPR' and dtype in {'float','double'}:
        operands=[n for n in parts if n.kind.name!='TYPE_REF']
        if len(operands)==1:return ('convert',dtype,_constant(operands[0],bindings))
    if node.kind.name=='BINARY_OPERATOR' and len(parts)==2 and dtype in {'float','double'} and _op(node,parts) in {'+','-','*','/'}:
        return ('operation',dtype,_op(node,parts),*(_constant(n,bindings) for n in parts))
    raise Unsupported('Nonconstant or unsupported scalar prefix')


def _prefix_bindings(nodes):
    bindings={}
    for node in nodes:
        children=list(node.get_children())
        if node.kind.name!='DECL_STMT' or len(children)!=1:raise Unsupported('Nondeclaration source prefix')
        declaration=children[0]
        values=[n for n in declaration.get_children() if n.kind.name!='TYPE_REF']
        if declaration.type.get_canonical().spelling not in {'float','double'} or len(values)!=1:
            raise Unsupported('Unsupported scalar prefix type')
        if declaration.spelling in bindings:raise Unsupported('Shadowed scalar prefix')
        bindings[declaration.spelling]=_constant(values[0],bindings)
    return bindings


def _guard_interval(node,variables):
    """Bound every intermediate int operation, including implicit conversions."""
    kind=node.kind.name;dtype=node.type.get_canonical().spelling;parts=list(node.get_children())
    if dtype!='int':raise Unsupported('Unsupported guard arithmetic type')
    if kind in {'UNEXPOSED_EXPR','PAREN_EXPR'} and len(parts)==1:
        return _guard_interval(parts[0],variables)
    if kind=='INTEGER_LITERAL':
        _,value=_affine(node);bounds=(value,value)
    elif kind=='DECL_REF_EXPR' and node.spelling in variables:bounds=variables[node.spelling]
    elif kind=='BINARY_OPERATOR' and len(parts)==2:
        left=_guard_interval(parts[0],variables);right=_guard_interval(parts[1],variables);op=_op(node,parts)
        if op=='+':bounds=(left[0]+right[0],left[1]+right[1])
        elif op=='-':bounds=(left[0]-right[1],left[1]-right[0])
        else:raise Unsupported('Unsupported guard operation')
    else:raise Unsupported('Unbounded guard arithmetic')
    if bounds[0]<-2147483648 or bounds[1]>2147483647:
        raise Unsupported('Loop guard arithmetic may overflow in the declared size domain')
    return bounds


def _pointer_interval(node, variables, allocation_bound):
    """Check each pointer-offset step before affine cancellation hides it."""
    node = _unwrap(node)
    parts = list(node.get_children())
    memory_types = {'POINTER', 'CONSTANTARRAY', 'INCOMPLETEARRAY', 'VARIABLEARRAY'}
    if (
        node.kind.name == 'DECL_REF_EXPR'
        and node.type.get_canonical().kind.name in memory_types
    ):
        return 0, 0
    if node.kind.name != 'BINARY_OPERATOR' or len(parts) != 2:
        raise Unsupported('Unsupported SIMD pointer arithmetic')
    op = _op(node, parts)
    if op not in {'+', '-'}:
        raise Unsupported('Unsupported SIMD pointer arithmetic')
    left, right = parts
    if left.type.get_canonical().kind.name in memory_types:
        base = _pointer_interval(left, variables, allocation_bound)
        offset = _guard_interval(right, variables)
        bounds = (
            (base[0] + offset[0], base[1] + offset[1])
            if op == '+' else (base[0] - offset[1], base[1] - offset[0])
        )
    elif op == '+' and right.type.get_canonical().kind.name in memory_types:
        offset = _guard_interval(left, variables)
        base = _pointer_interval(right, variables, allocation_bound)
        bounds = base[0] + offset[0], base[1] + offset[1]
    else:
        raise Unsupported('Unsupported SIMD pointer arithmetic')
    if bounds[0] < 0 or bounds[1] > allocation_bound:
        raise Unsupported('SIMD pointer arithmetic may escape the allocation domain')
    return bounds


def _trace(body,variable,offset=0,bindings=None,state=None,schedule=None,
           *,constant_indices=False,intervals=None):
    """Expand lanes into exact FP-expression trees and ordered memory writes."""
    env=dict(bindings or {});immutable=set(env);memory=state if state is not None else {};writes=[];packed=False
    if intervals is None:
        intervals = {} if constant_indices else {variable: (0, 2147483646)}
    if variable in env:
        raise UnsupportedBinding('Induction shadows a source-prefix binding: ' + variable)
    # Local bindings belong to declarations, not spellings. Nested C++ blocks
    # may shadow a name while references after the block still use the outer
    # declaration; assignments in a nested block can also update that outer
    # declaration. libclang's declaration identities preserve both cases.
    local_values = {}
    def address(node):
        node=_unwrap(node)
        if node.kind.name=='ARRAY_SUBSCRIPT_EXPR':
            parts=list(node.get_children());base=_unwrap(parts[0]);terms,value=_affine(parts[1])
            expected_terms = {} if constant_indices else {variable:1}
            if base.kind.name != 'DECL_REF_EXPR' or terms != expected_terms:
                raise Unsupported('Non-pointwise array access')
            _guard_interval(parts[1], intervals)
            return base.spelling,value+offset
        allocation_bound = max((upper for _, upper in intervals.values()), default=0)
        _pointer_interval(node, intervals, allocation_bound)
        terms,value=_affine(node)
        bases=[key for key in terms if key!=variable]
        if len(bases)!=1 or terms!={bases[0]:1,variable:1}:raise Unsupported('Unsupported SIMD pointer')
        return bases[0],value+offset
    def load(addr,dtype):
        if schedule is not None:schedule.append(('read',addr))
        return memory.get(addr,('load',dtype,*addr))
    def expr(node):
        nonlocal packed
        node=_unwrap(node);kind=node.kind.name;parts=list(node.get_children());dtype=node.type.get_canonical().spelling
        if kind == 'DECL_REF_EXPR' and node.referenced:
            key = node.referenced.get_usr()
            if key in local_values:
                return local_values[key]
        if kind=='DECL_REF_EXPR' and node.spelling in env:return env[node.spelling]
        if kind=='UNEXPOSED_EXPR' and len(parts)==1 and dtype in {'float','double'}:
            return ('convert',dtype,expr(parts[0]))
        if kind=='DECL_REF_EXPR' and node.referenced and node.referenced.kind.name=='PARM_DECL' and dtype in {'float','double'}:
            return ('parameter',dtype,node.spelling)
        if kind=='CSTYLE_CAST_EXPR' and dtype in {'float','double'}:
            operands=[n for n in parts if n.kind.name!='TYPE_REF']
            if len(operands)==1:return ('convert',dtype,expr(operands[0]))
        if kind=='ARRAY_SUBSCRIPT_EXPR':return load(address(node),dtype)
        if kind in {'FLOATING_LITERAL','INTEGER_LITERAL'}:
            return ('constant',dtype,tuple(t.spelling for t in node.get_tokens()))
        if kind=='BINARY_OPERATOR' and len(parts)==2 and _op(node,parts) in {'+','-','*','/'} and dtype in {'float','double'}:
            return ('operation',dtype,_op(node,parts),expr(parts[0]),expr(parts[1]))
        if kind=='CALL_EXPR':
            name=node.spelling;args=list(node.get_arguments())
            import re
            match=re.fullmatch(r'_mm(256)?_(loadu?|add|sub|mul|div|set1)_(ps|pd)',name)
            if not match:raise Unsupported('Unsupported SIMD operation or call')
            packed=True;operation=match[2];dtype='float' if match[3]=='ps' else 'double'
            width=(8 if match[1] else 4) if dtype=='float' else (4 if match[1] else 2)
            if operation.startswith('load'):
                base,index=address(args[0]);return ('vector',tuple(load((base,index+lane),dtype) for lane in range(width)))
            if operation=='set1':return ('vector',(expr(args[0]),)*width)
            a,b=(expr(arg) for arg in args)
            if a[0]!='vector' or b[0]!='vector' or len(a[1])!=width or len(b[1])!=width:raise Unsupported('Inconsistent SIMD lanes')
            symbol={'add':'+','sub':'-','mul':'*','div':'/'}[operation]
            return ('vector',tuple(('operation',dtype,symbol,x,y) for x,y in zip(a[1],b[1])))
        raise Unsupported('Unsupported numerical expression')
    def store(addr,value):
        if value[0]=='vector':raise Unsupported('Vector stored through scalar assignment')
        writes.append((addr,value));memory[addr]=value
        if schedule is not None:schedule.append(('write',addr))
    def statement(node):
        nonlocal packed
        kind=node.kind.name;parts=list(node.get_children())
        if kind in {'COMPOUND_STMT','DECL_STMT'}:
            for child in parts:statement(child)
        elif kind=='VAR_DECL':
            parts=[child for child in parts if child.kind.name not in {'TYPE_REF','TEMPLATE_REF','NAMESPACE_REF'}]
            if node.spelling == variable:
                raise UnsupportedBinding('Shadowed induction binding: ' + variable)
            if len(parts)!=1:raise Unsupported('Uninitialized local state')
            if node.spelling in immutable:raise Unsupported('Shadowed immutable scalar')
            value = expr(parts[0])
            declared = node.type.get_canonical()
            vector_type = (
                declared.kind.name in {'VECTOR', 'EXTVECTOR'}
                or declared.spelling in {'__m128', '__m128d', '__m256', '__m256d'}
            )
            if declared.spelling not in {'float', 'double'} and not (
                vector_type and value[0] == 'vector'
            ):
                raise Unsupported('Unsupported typed local numerical state')
            local_values[node.get_usr()] = value
        elif kind in {'BINARY_OPERATOR','COMPOUND_ASSIGNMENT_OPERATOR'} and len(parts)==2:
            op=_op(node,parts);lhs=_unwrap(parts[0]);value=expr(parts[1])
            if lhs.kind.name=='DECL_REF_EXPR' and lhs.spelling in immutable:
                raise Unsupported('Loop mutates a source prefix scalar')
            key = (
                lhs.referenced.get_usr()
                if lhs.kind.name == 'DECL_REF_EXPR' and lhs.referenced else None
            )
            if key in local_values and op == '=':
                local_values[key] = value
            elif lhs.kind.name=='ARRAY_SUBSCRIPT_EXPR' and op in {'=','+=','-=','*=','/='}:
                addr=address(lhs)
                if op!='=':value=('operation',lhs.type.get_canonical().spelling,op[0],load(addr,lhs.type.get_canonical().spelling),value)
                store(addr,value)
            else:raise Unsupported('Unsupported observable assignment')
        elif kind=='CALL_EXPR':
            import re
            match=re.fullmatch(r'_mm(256)?_storeu?_(ps|pd)',node.spelling)
            if not match:raise Unsupported('Unsupported statement call')
            args=list(node.get_arguments());base,index=address(args[0]);value=expr(args[1]);packed=True
            width=(8 if match[1] else 4) if match[2]=='ps' else (4 if match[1] else 2)
            if value[0]!='vector' or len(value[1])!=width:raise Unsupported('Inconsistent SIMD store')
            for lane,rhs in enumerate(value[1]):store((base,index+lane),rhs)
        else:raise Unsupported('Unsupported control flow or statement')
    if isinstance(body, list):
        for node in body:
            statement(node)
    else:
        statement(body)
    return writes,packed


def _family_certificate(source, source_nodes, candidate_nodes, size, contract, original):
    """Exact traces for bounded fission/peeling, with no algorithm-name dispatch."""
    source_loops = [node for node in source_nodes if node.kind.name == 'FOR_STMT']
    candidate_loops = [node for node in candidate_nodes if node.kind.name == 'FOR_STMT']
    if len(source_loops) != 1 or not 1 <= len(candidate_loops) <= 4:
        return None
    source_loop = source_loops[0]
    try:
        svar, step, capacity, source_body, _ = _header(source_loop, size)
    except Unsupported:
        return None
    if step != 1 or capacity != 1:
        return None
    first = candidate_loops[0]
    parts = list(first.get_children())
    if not parts or parts[0].kind.name != 'DECL_STMT':
        return None
    declarations = list(parts[0].get_children())
    if len(declarations) != 1:
        return None
    initializers = [node for node in declarations[0].get_children()
                    if node.kind.name != 'TYPE_REF']
    if len(initializers) != 1:
        return None
    try:
        terms, start = _affine(initializers[0])
    except Unsupported:
        return None
    if terms:
        return None
    fission = len(candidate_loops) >= 2 and start == 0
    peeling = len(candidate_loops) == 1 and 1 <= start <= 16
    if not fission and not peeling:
        return None
    # Existing vector/unrolled organization belongs to the older certificate.
    if fission:
        try:
            _, first_step, first_capacity, _, _ = _header(first, size)
        except Unsupported:
            return None
        if first_step != 1 or first_capacity != 1:
            return None
    size_argument = next((parameter for parameter in source.get_arguments()
                          if parameter.spelling == size), None)
    if size_argument is None or size_argument.type.get_canonical().spelling != 'int':
        raise Unsupported('Family certificate requires an int size parameter')
    tsvc = contract.get('kind') == 'tsvc_context'
    minimum = 0
    if tsvc:
        from .tsvc_context import contract as declared_contract
        from .tsvc_context import source_case
        pinned = declared_contract(original)
        if not pinned or pinned['case_id'] != contract.get('case_id'):
            raise Unsupported('Unbound TSVC alias/domain contract')
        minimum = source_case(original)['minimum_n']
    bound = 32000 if tsvc else 2147483647
    prefix = source_nodes[:source_nodes.index(source_loop)]
    suffix = source_nodes[source_nodes.index(source_loop) + 1:]
    bindings = _prefix_bindings(prefix)

    def tokens(nodes):
        return [tuple(token.spelling for token in node.get_tokens()) for node in nodes]

    def checked_header(loop, initial=0):
        var, stride, cap, body, declared = _header(loop, size, start=initial)
        if not declared or stride != 1 or cap != 1:
            raise Unsupported('Family loop must cover its exact scalar iteration range')
        intervals = {size: (0, bound), var: (0, bound)}
        condition = list(loop.get_children())[-3]
        for operand in condition.get_children():
            _guard_interval(operand, intervals)
        return var, body

    checked_header(source_loop)
    source_schedule = []
    expected, packed = _trace(
        source_body, svar, bindings=bindings, schedule=source_schedule,
        intervals={svar: (0, bound - 1), size: (0, bound)},
    )
    if packed or not expected:
        raise Unsupported('Family source must have scalar observable array writes')
    if fission:
        if any(candidate_nodes.index(b) != candidate_nodes.index(a) + 1
               for a, b in zip(candidate_loops, candidate_loops[1:], strict=False)):
            raise Unsupported('Fission contains interleaved setup or observations')
        if (
            tokens(candidate_nodes[:candidate_nodes.index(first)]) != tokens(prefix)
            or tokens(candidate_nodes[candidate_nodes.index(candidate_loops[-1]) + 1:])
            != tokens(suffix)
        ):
            raise Unsupported('Fission changes statements outside the loops')
        memory = {}
        actual = []
        schedule = []
        for loop in candidate_loops:
            var, body = checked_header(loop)
            writes, packed = _trace(
                body, var, bindings=bindings, state=memory, schedule=schedule,
                intervals={var: (0, bound - 1), size: (0, bound)},
            )
            if packed:
                raise Unsupported(
                    'Packed fission needs a separate lane-coverage certificate'
                )
            actual.extend(writes)

        def pointwise(value):
            if isinstance(value, tuple):
                if value and value[0] == 'load' and value[-1] != 0:
                    return False
                return all(pointwise(child) for child in value if isinstance(child, tuple))
            return True

        if any(address[1] != 0 or not pointwise(rhs)
               for address, rhs in expected + actual):
            raise Unsupported(
                'Fission has shifted accesses or a cross-iteration dependence'
            )
        bases = {address[0] for _, address in source_schedule + schedule}
        parameters = {parameter.spelling: parameter for parameter in source.get_arguments()}
        known = {'a', 'b', 'c', 'd', 'e', 'x', 'flat_2d_array', 'indx'}
        independent = len(bases) == 1 or (tsvc and bases <= known)
        if not independent:
            independent = bases <= parameters.keys() and all(
                parameters[base].type.is_restrict_qualified() for base in bases
            )
        if not independent:
            raise Unsupported('Fission requires a bound source allocation/alias contract')
        if source_schedule != schedule:
            raise Unsupported('Fission changes the per-element read/write schedule')
        if expected != actual:
            raise Unsupported(
                'Fission changes the typed FP expression or per-element store order'
            )
        return {
            'policy': 'scalar_family_trace_v42', 'decision': 'accepted',
            'family': 'pointwise_fission', 'lane_width': 1,
            'checks': [
                'All scalar phases cover exactly [0,n) with overflow-safe int induction.',
                'Per-element typed FP expressions and ordered stores match the source.',
                'Per-element read/write schedules match without added memory accesses.',
                'Only independent pointwise elements are reordered across phases; '
                'source allocation/restrict promises establish independence.',
                'Setup, observations and return are unchanged.',
            ],
        }
    if not tsvc or minimum < start:
        raise Unsupported('Unconditional peeling requires a pinned positive size minimum')
    var, body = checked_header(first, start)
    candidate_prefix = candidate_nodes[:candidate_nodes.index(first)]
    if tokens(candidate_prefix[:len(prefix)]) != tokens(prefix):
        raise Unsupported('Peeling changes source setup')
    if tokens(candidate_nodes[candidate_nodes.index(first) + 1:]) != tokens(suffix):
        raise Unsupported('Peeling changes observations or return')
    prefix_nodes = candidate_prefix[len(prefix):]
    memory = {}
    source_schedule = []
    prefix_expected = []
    for lane in range(start):
        prefix_expected.extend(_trace(
            source_body, svar, lane, bindings, memory, source_schedule,
            intervals={svar: (0, bound - 1), size: (0, bound)},
        )[0])
    candidate_schedule = []
    actual, packed = _trace(
        prefix_nodes, var, bindings=bindings, schedule=candidate_schedule,
        constant_indices=True, intervals={},
    )
    tail_schedule = []
    tail, tail_packed = _trace(
        body, var, bindings=bindings, schedule=tail_schedule,
        intervals={var: (0, bound - 1), size: (0, bound)},
    )
    if packed or tail_packed or actual != prefix_expected or tail != expected:
        raise Unsupported(
            'Peeled iterations or scalar tail change exact source computation'
        )
    if source_schedule != candidate_schedule:
        raise Unsupported('Peeling moves a read across an observable write')
    unit_schedule = []
    _trace(source_body, svar, bindings=bindings, schedule=unit_schedule)
    if tail_schedule != unit_schedule:
        raise Unsupported('Peeling changes the alias-sensitive tail access order')
    return {
        'policy': 'scalar_family_trace_v42', 'decision': 'accepted',
        'family': 'constant_prefix_peeling',
        'peeled_iterations': start, 'lane_width': 1,
        'checks': [
            'Pinned positive minimum makes every constant prefix iteration valid.',
            'Exact ordered prefix traces and alias-sensitive tail traces match the source.',
            'Prefix [0,k) and scalar tail [k,n) cover the source without gaps or overlap.',
            'Typed FP grouping, setup, observations and return are unchanged.',
        ],
    }


def audit(original,candidate,contract=None):
    contract=contract or harness_contract(original)
    result={'policy':'pointwise_trace_v1','source_sha256':digest(original),'candidate_sha256':digest(candidate),
            'decision':'needs_review','formal_proof':False,'extra_model_calls':0}
    try:
        validate_candidate(original,candidate,contract.get('numerical_contract'))
        from .numerical_contract import contract as numeric_contract
        numeric = contract.get('numerical_contract') or numeric_contract('strict')
        result['numerical_contract_sha256'] = numeric['sha256']
        if contract.get('kind')!='tsvc_context' and not (contract.get('size_domain') or '').startswith('non-negative'):
            raise Unsupported('A non-negative size contract is required')
        _,source,_=function_contract(original);_,changed,_=function_contract(candidate)
        size = contract.get('size_parameter', 'n')
        for function in (source, changed):
            _check_domain_bindings(function, size)
        if any(node.type.is_volatile_qualified() for fn in (source,changed) for node in fn.walk_preorder()):
            raise Unsupported('Volatile observation order is outside the certificate')
        sb=next(n for n in source.get_children() if n.kind.name=='COMPOUND_STMT')
        cb=next(n for n in changed.get_children() if n.kind.name=='COMPOUND_STMT')
        s=list(sb.get_children());c=list(cb.get_children())
        sl=[n for n in s if n.kind.name=='FOR_STMT'];cl=[n for n in c if n.kind.name=='FOR_STMT']
        family = _family_certificate(source, s, c, size, contract, original)
        if family is not None:
            result.update(family, scope='Exact source traces in the bound harness domain; '
                          'SIMD emission and speed are separate checks.')
            return result
        size=contract.get('size_parameter','n')
        if len(sl)!=1 or len(cl) not in {1,2}:raise Unsupported('Requires one pointwise source loop and a vector/unrolled loop with optional tail')
        if any(c.index(b)!=c.index(a)+1 for a,b in zip(cl,cl[1:])):
            raise Unsupported('Interleaved setup, return, or observation')
        source_prefix=s[:s.index(sl[0])]
        bindings=_prefix_bindings(source_prefix)
        svar,sstep,scap,sbody,_=_header(sl[0],size)
        if sstep!=1 or scap!=1:raise Unsupported('Unsupported source iteration domain')
        external=None;prefix=[]
        for node in c:
            if node is cl[0]:break
            parts=list(node.get_children())
            if node.kind.name=='DECL_STMT' and len(parts)==1 and parts[0].type.get_canonical().spelling=='int':
                values=list(parts[0].get_children())
                if len(values)==1 and _affine(values[0])==({},0) and external is None:
                    _guard_interval(values[0], {})
                    external=parts[0].spelling;continue
            prefix.append(node)
        var,width,capacity,body,header_declared=_header(cl[0],size,external)
        if width==1:raise Unsupported('No changed iteration organization')
        tsvc=contract.get('kind')=='tsvc_context'
        if tsvc:
            from .tsvc_context import contract as declared_contract
            pinned=declared_contract(original)
            if not pinned or pinned['case_id']!=contract.get('case_id'):raise Unsupported('Unbound TSVC alias/domain contract')
        divisible=tsvc and 40%width==0
        # Both original and candidate guards, including the scalar tail, must
        # preserve their intermediate arithmetic throughout the same domain.
        bound = 32000 if tsvc else 2147483647
        for loop, induction in [(sl[0], svar), *((loop, var) for loop in cl)]:
            variables = {size: (0, bound), induction: (0, bound)}
            condition = list(loop.get_children())[-3]
            for operand in condition.get_children():
                _guard_interval(operand, variables)
        if capacity!=width and not (capacity==1 and divisible and len(cl)==1):raise Unsupported('Vector loop bounds do not establish lane coverage')
        source_intervals = {svar: (0, bound - 1), size: (0, bound)}
        bulk_intervals = {var: (0, bound - width), size: (0, bound)}
        tail_intervals = {var: (0, bound - 1), size: (0, bound)}
        if len(cl)==2:
            tailvar,step,cap,tail,taildeclared=_header(cl[1],size,var)
            if header_declared or taildeclared or tailvar!=var or step!=1 or cap!=1:raise Unsupported('Tail does not continue the same induction variable')
            tail_trace = _trace(tail, var, bindings=bindings, intervals=tail_intervals)[0]
            source_trace = _trace(
                sbody, svar, bindings=bindings, intervals=source_intervals,
            )[0]
            if tail_trace != source_trace:
                raise Unsupported('Scalar tail changes the computation')
        elif not divisible:raise Unsupported('Missing tail for unconstrained sizes')
        def tokens(nodes):return [tuple(t.spelling for t in n.get_tokens()) for n in nodes]
        source_outside=[n for n in s if n not in sl]
        candidate_outside=[n for n in c if n not in cl]
        # Only the single int induction declaration may be new. No new guards,
        # observations, early returns, global state or side effects are hidden.
        candidate_outside=[n for n in candidate_outside if not (n.kind.name=='DECL_STMT' and len(list(n.get_children()))==1 and list(n.get_children())[0].spelling==external)]
        if tokens(prefix)!=tokens(source_prefix) or tokens(source_outside)!=tokens(candidate_outside):raise Unsupported('Statements outside loops differ')
        memory={};source_schedule=[];candidate_schedule=[]
        expected = [
            write for lane in range(width) for write in _trace(
                sbody, svar, lane, bindings, memory, source_schedule,
                intervals=source_intervals,
            )[0]
        ]
        actual, packed = _trace(
            body, var, bindings=bindings, schedule=candidate_schedule,
            intervals=bulk_intervals,
        )
        if not expected:raise Unsupported('No observable pointwise writes')
        if packed:
            if not tsvc:raise Unsupported('SIMD reordering requires the declared disjoint TSVC allocation contract')
            def pointwise(value,lane):
                if isinstance(value,tuple):
                    if value and value[0]=='load' and value[-1]!=lane:return False
                    return all(pointwise(child,lane) for child in value if isinstance(child,tuple))
                return True
            unit = _trace(sbody, svar, bindings=bindings, intervals=source_intervals)[0]
            if any(addr[1]!=0 or not pointwise(rhs,0) for addr,rhs in unit):
                raise Unsupported('Source has shifted accesses or inter-iteration dependencies')
            disjoint={'a','b','c','d','e','x','flat_2d_array','indx'}
            def known(value):
                if isinstance(value,tuple):
                    if value and value[0]=='load' and value[2] not in disjoint:return False
                    return all(known(child) for child in value if isinstance(child,tuple))
                return True
            if any(addr[0] not in disjoint or not known(rhs) for addr,rhs in unit):
                raise Unsupported('Derived pointer aliases require separate review')
            def per_lane(trace):
                lanes=[[] for _ in range(width)]
                for write in trace:
                    if not 0<=write[0][1]<width:raise Unsupported('Write outside vector lanes')
                    lanes[write[0][1]].append(write)
                return lanes
            equal=per_lane(expected)==per_lane(actual)
        else:
            equal=expected==actual
            disjoint={'a','b','c','d','e','x','flat_2d_array','indx'}
            known=tsvc and all(addr[0] in disjoint for _,addr in source_schedule+candidate_schedule)
            if not known:
                def epochs(events):
                    result=[];reads=set()
                    for operation,addr in events:
                        if operation=='read':reads.add(addr)
                        else:
                            result.append((tuple(sorted(reads)),addr));reads=set()
                    if reads:result.append((tuple(sorted(reads)),None))
                    return result
                if epochs(source_schedule)!=epochs(candidate_schedule):
                    raise Unsupported('Read moved across a write without a bound disjoint allocation contract')
        if not equal:raise Unsupported('FP expression, address, or per-lane store order differs')
        result.update(decision='accepted',checks=[
            'Symbolic memory addresses and exact typed FP expression trees match each source iteration.',
            'Counted loop bounds and the continued scalar tail or declared TSVC divisibility cover exactly the source iterations.',
            'Other statements, observations and return are unchanged.',
            'SIMD reordering uses only pointwise accesses in the declared disjoint TSVC environment.' if packed else 'Scalar unrolling retains inter-iteration memory state; unbound aliases retain read epochs around each store.'],
            lane_width=width,scope='Declared harness domain and compiler FP policy; not a general C++ equivalence proof.')
    except (Unsupported,ValueError,StopIteration,IndexError) as exc:
        result['reason']=str(exc)
        if isinstance(exc, (UnsupportedInduction, UnsupportedBinding)):
            result['status'] = 'unsupported'
    return result


def identical_pointwise_iteration(original,candidate):
    """Reject one-use/scoping temporaries only when the exact trace is equal."""
    try:
        _,source,_=function_contract(original);_,changed,_=function_contract(candidate)
        bodies=[next(n for n in f.get_children() if n.kind.name=='COMPOUND_STMT') for f in (source,changed)]
        statements=[list(body.get_children()) for body in bodies]
        loops=[[n for n in nodes if n.kind.name=='FOR_STMT'] for nodes in statements]
        if any(len(group)!=1 for group in loops):return False
        size=harness_contract(original).get('size_parameter','n')
        for function in (source, changed):
            _check_domain_bindings(function, size)
        headers=[_header(group[0],size) for group in loops]
        if any(step!=1 or capacity!=1 for var,step,capacity,body,declared in headers):return False
        outside=[[tuple(t.spelling for t in node.get_tokens()) for node in nodes if node is not loop[0]]
                 for nodes,loop in zip(statements,loops)]
        if outside[0]!=outside[1]:return False
        traces=[_trace(body,var) for var,step,cap,body,declared in headers]
        return bool(traces[0][0]) and not any(packed for trace,packed in traces) and traces[0][0]==traces[1][0]
    except (Unsupported,ValueError,StopIteration,IndexError):return False
