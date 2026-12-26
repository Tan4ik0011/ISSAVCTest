"""Conservative screening of changes to loop code; not a semantic proof."""
from .candidate_patch import function_contract, function_digest


def _loop_expressions(code, *, integer_algebra=False):
    """Ignore induction names and read-only integer aliases, never array loads.

    This is a conservative content filter, not equivalence verification. It does
    not simplify arithmetic, reassociate FP, expand calls or substitute memory.
    """
    import clang.cindex as c
    _, function, _ = function_contract(code)
    nodes = list(function.walk_preorder())
    loop_kinds = {c.CursorKind.FOR_STMT, c.CursorKind.WHILE_STMT, c.CursorKind.DO_STMT}
    loops = [n for n in nodes if n.kind in loop_kinds]
    mutated = set()
    for node in nodes:
        children = list(node.get_children())
        operator = [t.spelling for t in node.get_tokens()]
        writes = node.kind == c.CursorKind.COMPOUND_ASSIGNMENT_OPERATOR or (
            node.kind == c.CursorKind.BINARY_OPERATOR and children and len(children)==2 and
            any(t.spelling=='=' for t in node.get_tokens()
                if children[0].extent.end.offset <= t.extent.start.offset < children[1].extent.start.offset))
        address_or_update = node.kind == c.CursorKind.UNARY_OPERATOR and any(t in {'++','--','&'} for t in operator)
        if writes or address_or_update:
            operand = children[0] if children else node
            while operand.kind in {c.CursorKind.UNEXPOSED_EXPR,c.CursorKind.PAREN_EXPR}:
                parts=list(operand.get_children())
                if len(parts)!=1:break
                operand=parts[0]
            # Writing a[i+k] changes an element, not the scalar index k or
            # the base pointer a. Only a direct lvalue can invalidate an alias.
            if operand.kind==c.CursorKind.DECL_REF_EXPR and operand.referenced:
                mutated.add(operand.referenced.get_usr())
    integers = {'int','unsigned int','long','unsigned long','long long','unsigned long long','short','unsigned short'}
    immutable = {p.get_usr() for p in function.get_arguments()
                 if p.type.get_canonical().spelling in integers and p.get_usr() not in mutated}
    aliases = {}
    def unwrap(node):
        while node.kind in {c.CursorKind.UNEXPOSED_EXPR,c.CursorKind.PAREN_EXPR}:
            children = list(node.get_children())
            if len(children)!=1 or node.type.get_canonical().spelling.removeprefix('const ')!=children[0].type.get_canonical().spelling.removeprefix('const '):
                break
            node=children[0]
        return node
    def pure(node):
        node=unwrap(node)
        if node.kind == c.CursorKind.INTEGER_LITERAL:return True
        if node.kind == c.CursorKind.DECL_REF_EXPR:
            return bool(node.referenced and node.referenced.get_usr() in immutable)
        if node.kind == c.CursorKind.BINARY_OPERATOR:
            children=list(node.get_children())
            ops=[t.spelling for t in node.get_tokens() if len(children)==2
                 and children[0].extent.end.offset <= t.extent.start.offset < children[1].extent.start.offset]
            return len(ops)==1 and ops[0] in {'+','-','*','/','%','<<','>>','&','|','^'} and all(pure(n) for n in children)
        return False
    body=next(n for n in function.get_children() if n.kind == c.CursorKind.COMPOUND_STMT)
    for statement in body.get_children():
        if statement.kind != c.CursorKind.DECL_STMT:continue
        declarations=list(statement.get_children())
        if len(declarations)!=1:continue
        declaration=declarations[0]; initializers=list(declaration.get_children())
        if declaration.kind!=c.CursorKind.VAR_DECL or len(initializers)!=1:continue
        initializer=initializers[0]; key=declaration.get_usr()
        dtype=declaration.type.get_canonical().spelling.removeprefix('const ')
        if dtype not in integers or dtype!=initializer.type.get_canonical().spelling or key in mutated:continue
        if pure(initializer):
            aliases[key]=initializer; immutable.add(key)
    induction={}
    for number, loop in enumerate(loops):
        if loop.kind==c.CursorKind.FOR_STMT:
            children=list(loop.get_children())
            if children and children[0].kind==c.CursorKind.DECL_STMT:
                for declaration in children[0].get_children():
                    if declaration.kind==c.CursorKind.VAR_DECL:
                        induction[declaration.get_usr()]=('induction',number,declaration.type.get_canonical().spelling)
    def polynomial(node):
        """Bounded integer syntax fingerprint, never FP or an equivalence gate.

        Division is an opaque atom: truncation is not replaced by rational
        arithmetic. Unknown/mutable scalars, memory, casts and calls stay opaque
        to this filter. Signed overflow is not used to approve any candidate.
        """
        node=unwrap(node)
        dtype=node.type.get_canonical().spelling.removeprefix('const ')
        if dtype not in integers:return None
        if node.kind==c.CursorKind.INTEGER_LITERAL:
            spelling=''.join(t.spelling for t in node.get_tokens()).rstrip('uUlL')
            try:value=int(spelling,0) if spelling.startswith(('0x','0X','0b','0B')) else int(spelling,8 if len(spelling)>1 and spelling.startswith('0') else 10)
            except ValueError:return None
            return {():value} if value else {}
        if node.kind==c.CursorKind.DECL_REF_EXPR and node.referenced:
            key=node.referenced.get_usr()
            if key in aliases:return polynomial(aliases[key])
            if key not in induction and key not in immutable:return None
            return {(repr(induction.get(key,('parameter',node.referenced.spelling,dtype))),):1}
        children=list(node.get_children())
        if node.kind!=c.CursorKind.BINARY_OPERATOR or len(children)!=2:return None
        operators=[t.spelling for t in node.get_tokens()
            if children[0].extent.end.offset<=t.extent.start.offset<children[1].extent.start.offset]
        if len(operators)!=1 or operators[0] not in {'+','-','*','/','%'}:return None
        left,right=(polynomial(child) for child in children)
        if left is None or right is None:return None
        op=operators[0]
        if op in {'/','%'}:
            atom=repr((op,dtype,tuple(sorted(left.items())),tuple(sorted(right.items()))))
            return {(atom,):1}
        result=dict(left) if op in {'+','-'} else {}
        if op in {'+','-'}:
            for term,value in right.items():result[term]=result.get(term,0)+(value if op=='+' else -value)
        else:
            if len(left)*len(right)>64:return None
            for a,av in left.items():
                for b,bv in right.items():
                    term=tuple(sorted((*a,*b)))
                    if len(term)>8:return None
                    result[term]=result.get(term,0)+av*bv
        result={term:value for term,value in result.items() if value}
        return result if len(result)<=64 else None
    def expression(node):
        node=unwrap(node)
        dtype=node.type.get_canonical().spelling
        if integer_algebra:
            normalized=polynomial(node)
            if normalized is not None:return ('integer_syntax',dtype,tuple(sorted(normalized.items())))
        if node.kind==c.CursorKind.DECL_REF_EXPR and node.referenced:
            key=node.referenced.get_usr()
            if key in aliases:return expression(aliases[key])
            return (node.kind.name,dtype,induction.get(key,node.referenced.spelling))
        children=list(node.get_children())
        if node.kind==c.CursorKind.VAR_DECL:
            return (node.kind.name,dtype,induction.get(node.get_usr(),node.spelling),tuple(expression(n) for n in children))
        operators=()
        if node.kind in {c.CursorKind.BINARY_OPERATOR,c.CursorKind.COMPOUND_ASSIGNMENT_OPERATOR} and len(children)==2:
            operators=tuple(t.spelling for t in node.get_tokens()
                if children[0].extent.end.offset <= t.extent.start.offset < children[1].extent.start.offset)
        elif node.kind==c.CursorKind.UNARY_OPERATOR and len(children)==1:
            operators=tuple(t.spelling for t in node.get_tokens()
                if t.extent.end.offset <= children[0].extent.start.offset or t.extent.start.offset >= children[0].extent.end.offset)
        elif not children:
            operators=tuple(t.spelling for t in node.get_tokens() if t.kind!=c.TokenKind.COMMENT)
        return (node.kind.name,dtype,operators,tuple(expression(n) for n in children))
    return [expression(loop) for loop in loops]


def _semantic_computation(code):
    """Bounded cosmetic fingerprint, never a transformation correctness proof.

    Keep control structure, typed operation grouping and every memory access.
    Normalize only exact constants, immediate scalar initialization, immutable
    direct pointer copies, and pure scalar helpers with one return expression.
    Unknown syntax or side effects disable this additional content filter.
    """
    import struct
    from fractions import Fraction

    from .structural_audit import _op, _unwrap

    class UnsupportedCosmeticError(ValueError):
        pass

    _, function, _ = function_contract(code)
    nodes = list(function.walk_preorder())
    floating = {'float', 'double'}
    aliases = {}
    mutated = set()
    for node in nodes:
        children = list(node.get_children())
        writes = node.kind.name == 'COMPOUND_ASSIGNMENT_OPERATOR' or (
            node.kind.name == 'BINARY_OPERATOR'
            and len(children) == 2 and _op(node, children) == '='
        )
        address = node.kind.name == 'UNARY_OPERATOR' and any(
            token.spelling in {'++', '--', '&'} for token in node.get_tokens()
        )
        if (writes or address) and children:
            target = _unwrap(children[0])
            if target.kind.name == 'DECL_REF_EXPR' and target.referenced:
                mutated.add(target.referenced.get_usr())
    for node in nodes:
        if node.kind.name != 'VAR_DECL' or node.type.kind.name != 'POINTER':
            continue
        values = [part for part in node.get_children() if part.kind.name != 'TYPE_REF']
        if len(values) != 1 or node.get_usr() in mutated:
            continue
        value = _unwrap(values[0])
        if (
            value.kind.name == 'DECL_REF_EXPR' and value.referenced
            and value.type.get_canonical() == node.type.get_canonical()
            and value.referenced.get_usr() not in mutated
        ):
            aliases[node.get_usr()] = value
    local_ids = {
        node.get_usr(): index for index, node in enumerate(
            node for node in nodes
            if node.kind.name == 'VAR_DECL' and node.get_usr() not in aliases
        )
    }

    def converted(dtype, value):
        if value[0] == 'constant' and dtype in floating:
            number = float.fromhex(value[2]) if value[1] in floating else value[2]
            try:
                if dtype == 'float':
                    number = struct.unpack('f', struct.pack('f', number))[0]
                return ('constant', dtype, float(number).hex())
            except (OverflowError, ValueError):
                pass
        return value if value[1] == dtype else ('convert', dtype, value)

    def literal(node):
        dtype = node.type.get_canonical().spelling
        tokens = tuple(token.spelling for token in node.get_tokens())
        text = ''.join(tokens)
        try:
            if node.kind.name == 'INTEGER_LITERAL':
                text = text.rstrip('uUlL')
                base = 8 if len(text) > 1 and text.startswith('0') else 10
                value = int(text, 0 if text.startswith(('0x', '0X', '0b', '0B')) else base)
                return ('constant', dtype, value)
            if dtype in floating:
                text = text.rstrip('fFlL')
                if text.lower().startswith('0x'):
                    mantissa, exponent = text.lower().split('p')
                    whole, _, fraction = mantissa[2:].partition('.')
                    power = int(exponent) - 4 * len(fraction)
                    exact = Fraction(int(whole + fraction, 16)) * Fraction(2) ** power
                    value = float.fromhex(text)
                else:
                    exact = Fraction(text)
                    value = float(text)
                if dtype == 'float':
                    value = struct.unpack('f', struct.pack('f', value))[0]
                # Do not infer decimal rounding through Python double rounding.
                if Fraction(value) == exact:
                    return ('constant', dtype, value.hex())
        except (ValueError, OverflowError):
            pass
        return ('literal', dtype, tokens)

    def pure_lvalue(node):
        node = _unwrap(node)
        if node.type.is_volatile_qualified():
            return False
        if node.kind.name == 'DECL_REF_EXPR':
            return True
        if node.kind.name == 'ARRAY_SUBSCRIPT_EXPR':
            base, index = node.get_children()
            base = _unwrap(base)
            return base.kind.name == 'DECL_REF_EXPR' and pure_index(index)
        return False

    def pure_index(node):
        node = _unwrap(node)
        children = list(node.get_children())
        if node.type.is_volatile_qualified():
            return False
        if node.kind.name in {'INTEGER_LITERAL', 'DECL_REF_EXPR'}:
            return True
        return (
            node.kind.name == 'BINARY_OPERATOR' and len(children) == 2
            and _op(node, children) in {'+', '-', '*', '/', '%'}
            and all(pure_index(child) for child in children)
        )

    def pure_argument(node):
        node = _unwrap(node)
        children = list(node.get_children())
        if node.type.is_volatile_qualified():
            return False
        if node.kind.name in {'INTEGER_LITERAL', 'FLOATING_LITERAL', 'DECL_REF_EXPR'}:
            return True
        if node.kind.name == 'ARRAY_SUBSCRIPT_EXPR':
            return pure_lvalue(node)
        if node.kind.name == 'BINARY_OPERATOR' and len(children) == 2:
            return _op(node, children) in {'+', '-', '*', '/'} and all(
                pure_argument(child) for child in children
            )
        if node.kind.name in {'UNEXPOSED_EXPR', 'PAREN_EXPR', 'CSTYLE_CAST_EXPR'}:
            values = [child for child in children if child.kind.name != 'TYPE_REF']
            return len(values) == 1 and pure_argument(values[0])
        if node.kind.name == 'UNARY_OPERATOR' and len(children) == 1:
            tokens = tuple(token.spelling for token in node.get_tokens())
            return tokens[0] in {'+', '-', '!'} and pure_argument(children[0])
        if node.kind.name == 'CALL_EXPR' and node.referenced:
            body = next((part for part in node.referenced.get_children()
                         if part.kind.name == 'COMPOUND_STMT'), None)
            statements = list(body.get_children()) if body else []
            if len(statements) != 1 or statements[0].kind.name != 'RETURN_STMT':
                return False
            returns = list(statements[0].get_children())
            # No nested/recursive call expansion in the purity predicate.
            return (
                len(returns) == 1
                and not any(part.kind.name == 'CALL_EXPR'
                            for part in returns[0].walk_preorder())
                and pure_argument(returns[0])
                and all(pure_argument(argument) for argument in node.get_arguments())
            )
        return False

    def expression(node, substitutions=None, depth=0):
        if depth > 40 or node.type.is_volatile_qualified():
            raise UnsupportedCosmeticError
        substitutions = substitutions or {}
        kind = node.kind.name
        dtype = node.type.get_canonical().spelling
        children = list(node.get_children())
        if kind in {'UNEXPOSED_EXPR', 'PAREN_EXPR'} and len(children) == 1:
            return converted(dtype, expression(children[0], substitutions, depth + 1))
        if kind in {'CSTYLE_CAST_EXPR', 'CXX_STATIC_CAST_EXPR'}:
            values = [part for part in children if part.kind.name != 'TYPE_REF']
            if len(values) != 1:
                raise UnsupportedCosmeticError
            return converted(dtype, expression(values[0], substitutions, depth + 1))
        if kind in {'FLOATING_LITERAL', 'INTEGER_LITERAL'}:
            return literal(node)
        if kind == 'DECL_REF_EXPR' and node.referenced:
            key = node.referenced.get_usr()
            if key in substitutions:
                return substitutions[key]
            if key in aliases:
                return expression(aliases[key], substitutions, depth + 1)
            identity = ('local', local_ids[key]) if key in local_ids else node.spelling
            return ('reference', dtype, identity)
        if kind == 'ARRAY_SUBSCRIPT_EXPR' and len(children) == 2:
            return (kind, dtype, *(expression(part, substitutions, depth + 1)
                                   for part in children))
        if kind == 'BINARY_OPERATOR' and len(children) == 2:
            operation = _op(node, children)
            if operation in {'=', '+=', '-=', '*=', '/='}:
                raise UnsupportedCosmeticError
            return ('operation', dtype, operation,
                    *(expression(part, substitutions, depth + 1) for part in children))
        if kind == 'UNARY_OPERATOR' and len(children) == 1:
            tokens = tuple(token.spelling for token in node.get_tokens())
            if tokens[0] in {'++', '--'} or tokens[-1] in {'++', '--'}:
                return ('update', dtype, tokens[0], expression(children[0], substitutions))
            if tokens[0] in {'+', '-', '!'}:
                return ('unary', dtype, tokens[0], expression(children[0], substitutions))
        if kind == 'CALL_EXPR' and node.referenced:
            helper = node.referenced
            parameters = list(helper.get_arguments())
            arguments = list(node.get_arguments())
            body = next((part for part in helper.get_children()
                         if part.kind.name == 'COMPOUND_STMT'), None)
            statements = list(body.get_children()) if body else []
            references = [part.referenced for part in helper.walk_preorder()
                          if part.kind.name == 'DECL_REF_EXPR']
            parameter_ids = {parameter.get_usr() for parameter in parameters}
            if (
                dtype not in floating or len(parameters) != len(arguments)
                or len(statements) != 1 or statements[0].kind.name != 'RETURN_STMT'
                or any(ref is None or ref.get_usr() not in parameter_ids
                       for ref in references)
                or any(parameter.type.get_canonical().spelling not in floating
                       for parameter in parameters)
            ):
                raise UnsupportedCosmeticError
            returns = list(statements[0].get_children())
            if (
                len(returns) != 1 or not pure_argument(returns[0])
                or not all(pure_argument(argument) for argument in arguments)
            ):
                raise UnsupportedCosmeticError
            bound = {
                parameter.get_usr(): converted(
                    parameter.type.get_canonical().spelling,
                    expression(argument, substitutions, depth + 1),
                )
                for parameter, argument in zip(parameters, arguments, strict=True)
            }
            return converted(dtype, expression(returns[0], bound, depth + 1))
        raise UnsupportedCosmeticError

    def assignment(node):
        children = list(node.get_children())
        lhs, rhs = children
        operation = _op(node, children)
        left = expression(lhs)
        right = expression(rhs)
        dtype = lhs.type.get_canonical().spelling
        if operation in {'+=', '-=', '*=', '/='}:
            if dtype not in floating or rhs.type.get_canonical().spelling != dtype:
                raise UnsupportedCosmeticError
            if not pure_lvalue(lhs) or not pure_argument(rhs):
                raise UnsupportedCosmeticError
            right = ('operation', dtype, operation[0], left, right)
        elif operation != '=':
            raise UnsupportedCosmeticError
        return ('assign', left, converted(dtype, right))

    def declaration(node, initializer=None):
        dtype = node.type.get_canonical().spelling
        values = [part for part in node.get_children() if part.kind.name != 'TYPE_REF']
        if len(values) > 1:
            raise UnsupportedCosmeticError
        value = initializer
        if value is None and values:
            value = expression(values[0])
        return ('declare', dtype, local_ids[node.get_usr()], value)

    def sequence(statements):
        output = []
        index = 0
        while index < len(statements):
            node = statements[index]
            declarations = (
                list(node.get_children()) if node.kind.name == 'DECL_STMT' else []
            )
            if len(declarations) == 1 and declarations[0].get_usr() in aliases:
                index += 1
                continue
            if len(declarations) == 1 and index + 1 < len(statements):
                var = declarations[0]
                following = statements[index + 1]
                parts = list(following.get_children())
                values = [part for part in var.get_children()
                          if part.kind.name != 'TYPE_REF']
                if (
                    not values and var.type.get_canonical().spelling in floating
                    and following.kind.name == 'BINARY_OPERATOR' and len(parts) == 2
                    and _op(following, parts) == '='
                    and _unwrap(parts[0]).referenced
                    and _unwrap(parts[0]).referenced.get_usr() == var.get_usr()
                ):
                    output.append((declaration(var, assignment(following)[2]),))
                    index += 2
                    continue
            output.append(statement(node))
            index += 1
        return tuple(output)

    def statement(node):
        kind = node.kind.name
        children = list(node.get_children())
        if kind == 'COMPOUND_STMT':
            return ('block', sequence(children))
        if kind == 'DECL_STMT':
            return tuple(declaration(var) for var in children)
        if kind in {'BINARY_OPERATOR', 'COMPOUND_ASSIGNMENT_OPERATOR'}:
            return assignment(node)
        if kind == 'FOR_STMT' and children:
            header = tuple(statement(part) if part.kind.name.endswith('_STMT')
                           else expression(part) for part in children[:-1])
            return (kind, (*header, statement(children[-1])))
        if kind == 'IF_STMT' and len(children) in {2, 3}:
            return (kind, (expression(children[0]),
                           *(statement(part) for part in children[1:])))
        if kind == 'RETURN_STMT':
            return ('return', tuple(expression(part) for part in children))
        if kind == 'UNARY_OPERATOR':
            return expression(node)
        raise UnsupportedCosmeticError

    try:
        body = next(part for part in function.get_children()
                    if part.kind.name == 'COMPOUND_STMT')
        return statement(body)
    except (UnsupportedCosmeticError, ValueError, StopIteration, IndexError, KeyError):
        return None


def transformation_scope(original, candidate, *, reject_replicated=False):
    import clang.cindex as c
    if function_digest(original) == function_digest(candidate):
        return "source_copy"
    if reject_replicated:
        from .transformation_hints import replicated_scalar_lanes
        if replicated_scalar_lanes(original,candidate):
            return 'replicated_scalar_lanes'
    def loops(code):
        _, function, _ = function_contract(code)
        kinds = {c.CursorKind.FOR_STMT, c.CursorKind.WHILE_STMT, c.CursorKind.DO_STMT}
        return [tuple(t.spelling for t in node.get_tokens() if t.kind != c.TokenKind.COMMENT)
                for node in function.walk_preorder() if node.kind in kinds]
    source_loops, candidate_loops = loops(original), loops(candidate)
    if source_loops and source_loops == candidate_loops:
        return "unchanged_loops"
    if source_loops and _loop_expressions(original) == _loop_expressions(candidate):
        return 'unchanged_loop_expressions'
    if source_loops and _loop_expressions(original,integer_algebra=True) == _loop_expressions(candidate,integer_algebra=True):
        return 'unchanged_integer_algebra'
    if source_loops:
        from .structural_audit import identical_pointwise_iteration
        if identical_pointwise_iteration(original,candidate):return 'unchanged_pointwise_dataflow'
    source_computation = _semantic_computation(original)
    if (source_computation is not None
            and source_computation == _semantic_computation(candidate)):
        return 'unchanged_semantic_computation'
    if not source_loops and not candidate_loops:
        from .tsvc_context import split_context
        def statements(code):
            _,function,_=function_contract(code)
            body=next(node for node in function.get_children() if node.kind==c.CursorKind.COMPOUND_STMT)
            result=[]
            for node in body.get_children():
                tokens=tuple(t.spelling for t in node.get_tokens() if t.kind!=c.TokenKind.COMMENT)
                # The TSVC adapter adds a constant observation assignment.
                # Moving that bookkeeping around an unchanged numerical call
                # does not constitute a SIMD transformation. Never rewrite it.
                if split_context(code) and node.kind==c.CursorKind.BINARY_OPERATOR:
                    children=list(node.get_children())
                    if len(children)==2 and children[0].spelling=='tsvc_observed_scalar':
                        rhs=children[1]
                        while rhs.kind==c.CursorKind.UNEXPOSED_EXPR and len(list(rhs.get_children()))==1:
                            rhs=list(rhs.get_children())[0]
                        if rhs.kind in {c.CursorKind.FLOATING_LITERAL,c.CursorKind.INTEGER_LITERAL}:
                            literal=''.join(t.spelling for t in rhs.get_tokens()).rstrip('fFlLuU')
                            try:constant_zero=float(literal)==0
                            except ValueError:constant_zero=False
                            if constant_zero:continue
                result.append(tokens)
            return tuple(result)
        if statements(original)==statements(candidate):
            return "unchanged_numerical_statements"
    # Changed loop tokens require review: this does not establish usefulness,
    # SIMD execution, speedup or equivalence on untested inputs.
    return "changed_loop_code"
