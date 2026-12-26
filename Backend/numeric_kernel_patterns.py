"""Typed prospective phases in C/C++ loops, without rewrite authorization.

Recognition deliberately precedes memory/dependence/observer proofs. No corpus
names, line numbers or source hashes participate in pattern matching.
"""
from pathlib import Path
import hashlib
import clang.cindex as c
from .analyzer import setup_clang
from .numeric_discovery import FUNCTIONS, LOOPS, _qualified, _unwrap, _op

K = c.CursorKind
FP = {c.TypeKind.FLOAT, c.TypeKind.DOUBLE}


class Unsupported(ValueError):
    pass


def discover_kernel_patterns(path, context, *, function_usrs=None):
    setup_clang()
    path = Path(path).resolve()
    raw = path.read_bytes()
    language = 'c' if path.suffix.lower() in {'.c','.h'} else 'c++'
    flags = context.clang_arguments()
    for arg in flags:
        if arg.startswith('-std=c'):language = 'c++' if arg.startswith('-std=c++') else 'c'
    for index,arg in enumerate(flags):
        if arg=='-x' and index+1<len(flags):language=flags[index+1]
        elif arg.startswith('-x') and len(arg)>2:language=arg[2:]
    unit = c.Index.create().parse(str(path), args=flags)
    errors = [str(d) for d in unit.diagnostics if d.severity >= c.Diagnostic.Error]
    if errors:
        return {'patterns': [], 'errors': errors[:3], 'recognition_only': True}
    patterns = []

    def text(n):
        return raw[n.extent.start.offset:n.extent.end.offset].decode('utf-8')

    def key(n):
        n = _unwrap(n)
        return (n.kind.name, n.referenced.get_usr() if n.kind == K.DECL_REF_EXPR and n.referenced else '',
                tuple(key(ch) for ch in n.get_children()), _op(n, raw) if n.kind == K.BINARY_OPERATOR else '')

    def expr(n, temporaries):
        n = _unwrap(n)
        if n.type.get_canonical().is_volatile_qualified():
            raise Unsupported('volatile')
        children = list(n.get_children())
        if n.kind == K.DECL_REF_EXPR and n.referenced:
            usr = n.referenced.get_usr()
            if usr in temporaries:
                return temporaries[usr]
            return {'op': 'value', 'name': n.spelling, 'reference': text(n), 'usr': usr, 'type': n.type.get_canonical().spelling,
                    'declaration_type':n.referenced.type.get_canonical().spelling,
                    'storage': n.referenced.storage_class.name,
                    'addressable': not (language in {'c','c-header'} and n.referenced.storage_class == c.StorageClass.REGISTER),
                    'automatic': n.referenced.kind == K.PARM_DECL or (n.referenced.kind == K.VAR_DECL and n.referenced.semantic_parent.kind in FUNCTIONS and n.referenced.storage_class not in {c.StorageClass.STATIC,c.StorageClass.EXTERN})}
        if n.kind in {K.INTEGER_LITERAL, K.FLOATING_LITERAL}:
            return {'op': 'constant', 'source': text(n), 'type': n.type.get_canonical().spelling}
        if n.kind == K.ARRAY_SUBSCRIPT_EXPR and len(children) == 2:
            return {'op': 'load', 'layout': 'builtin', 'base': expr(children[0], temporaries),
                    'index': expr(children[1], temporaries), 'type': n.type.get_canonical().spelling}
        if n.kind == K.CALL_EXPR and n.referenced and n.referenced.spelling == 'operator[]':
            usr = n.referenced.get_usr()
            args = list(n.get_arguments())
            # Only model genuine system-library primitive container access.
            if (len(args) != 2 or not c.conf.lib.clang_Location_isInSystemHeader(n.referenced.location)
                    or not usr.startswith(('c:@N@std@S@vector>', 'c:@N@std@S@array>'))):
                raise Unsupported('unproved accessor')
            return {'op': 'load', 'layout': 'std_vector' if '@vector>' in usr else 'std_array',
                    'base': expr(args[0], temporaries), 'index': expr(args[1], temporaries),
                    'type': n.type.get_canonical().spelling, 'accessor_usr': usr}
        if n.kind == K.BINARY_OPERATOR and len(children) == 2 and _op(n, raw) in {'+', '-', '*', '/', '<', '<=', '>', '>=', '!=', '=='}:
            return {'op': _op(n, raw), 'args': [expr(ch, temporaries) for ch in children], 'type': n.type.get_canonical().spelling}
        if n.kind == K.UNARY_OPERATOR and len(children) == 1:
            tokens = [t.spelling for t in n.get_tokens()]
            if tokens and tokens[0] in {'+', '-'}:
                return {'op': 'unary' + tokens[0], 'args': [expr(children[0], temporaries)], 'type': n.type.get_canonical().spelling}
        raise Unsupported(n.kind.name)

    def nodes(e):
        yield e
        for a in e.get('args', []):
            yield from nodes(a)
        for field in ('base', 'index'):
            if field in e:
                yield from nodes(e[field])

    def uses(e, usr):
        return any(n.get('usr') == usr for n in nodes(e))

    def memory_degree(e):
        if e['op'] == 'load':
            return 1
        args = e.get('args', [])
        if e['op'] == '*':
            return sum(memory_degree(a) for a in args)
        if e['op'] == '/' and memory_degree(args[1]):
            raise Unsupported('data-dependent divisor')
        return max((memory_degree(a) for a in args), default=0)

    def recognize(loop, fn, parents):
        children = list(loop.get_children())
        if len(children) != 4 or children[0].kind not in {K.DECL_STMT, K.BINARY_OPERATOR}:
            raise Unsupported('noncanonical for')
        init, cond, inc, body = children
        if init.kind == K.DECL_STMT:
            decls = list(init.get_children())
            if len(decls) != 1:
                raise Unsupported('induction declaration')
            ind = decls[0]
        else:
            lhs = _unwrap(next(init.get_children()))
            if _op(init, raw) != '=' or lhs.kind != K.DECL_REF_EXPR:
                raise Unsupported('induction initialization')
            ind = lhs.referenced
        if ind.type.get_canonical().kind not in {c.TypeKind.INT, c.TypeKind.UINT, c.TypeKind.LONG, c.TypeKind.ULONG}:
            raise Unsupported('integer induction required')
        condition = expr(cond, {})
        if condition['op'] not in {'<', '<=', '>', '>='} or condition['args'][0].get('usr') != ind.get_usr():
            raise Unsupported('bounded induction required')
        compact = ''.join(t.spelling for t in inc.get_tokens())
        if compact not in {ind.spelling + '++', '++' + ind.spelling, ind.spelling + '--', '--' + ind.spelling}:
            raise Unsupported('unit step required')
        class TemporaryBindings(dict):
            def __init__(self):
                super().__init__()
                self.used = set()
                self.definition_masks = {}
                self.active_masks = ()

            def __getitem__(self, usr):
                if self.definition_masks[usr] != self.active_masks:
                    raise Unsupported('temporary evaluation crosses a conditional boundary')
                self.used.add(usr)
                return super().__getitem__(usr)

        temporaries = TemporaryBindings()
        phases = []
        auxiliary = []
        guards = []

        def statements(n, masks=()):
            temporaries.active_masks = masks
            if n.kind == K.COMPOUND_STMT:
                for ch in n.get_children():
                    statements(ch, masks)
                return
            if n.kind == K.IF_STMT:
                parts = list(n.get_children())
                if len(parts) != 2:
                    raise Unsupported('else/control flow')
                mask = expr(parts[0], temporaries)
                if mask['op'] != '!=' or any(x['op'] == 'load' for x in nodes(mask)):
                    raise Unsupported('only scalar diagonal exclusion recognized')
                guards.append(mask)
                statements(parts[1], (*masks, mask))
                return
            if n.kind == K.DECL_STMT:
                for decl in n.get_children():
                    initial = [ch for ch in decl.get_children() if ch.kind not in {K.TYPE_REF, K.NAMESPACE_REF}]
                    if (decl.type.get_canonical().kind not in FP or decl.type.get_canonical().is_volatile_qualified()
                            or decl.storage_class in {c.StorageClass.STATIC, c.StorageClass.EXTERN} or len(initial) != 1):
                        raise Unsupported('automatic FP temporary required')
                    value=expr(initial[0], temporaries)
                    if value.get('type') != decl.type.get_canonical().spelling:
                        value={'op':'convert','args':[value],'type':decl.type.get_canonical().spelling}
                    temporaries[decl.get_usr()] = value
                    temporaries.definition_masks[decl.get_usr()] = masks
                return
            n = _unwrap(n)
            parts = list(n.get_children())
            if n.kind == K.UNARY_OPERATOR and len(parts) == 1:
                operand = _unwrap(parts[0])
                tokens = [t.spelling for t in n.get_tokens()]
                if (operand.kind == K.DECL_REF_EXPR and operand.referenced.get_usr() != ind.get_usr()
                        and operand.type.get_canonical().kind in {c.TypeKind.INT, c.TypeKind.UINT, c.TypeKind.LONG, c.TypeKind.ULONG}
                        and any(t in {'++', '--'} for t in tokens)):
                    auxiliary.append(text(n))
                    return
            if n.kind not in {K.BINARY_OPERATOR, K.COMPOUND_ASSIGNMENT_OPERATOR} or len(parts) != 2:
                raise Unsupported('non-arithmetic statement')
            lhs, rhs = parts
            if lhs.type.get_canonical().kind not in FP:
                raise Unsupported('FP destination required')
            destination = _unwrap(lhs)
            if destination.kind == K.DECL_REF_EXPR and destination.referenced.get_usr() in temporaries:
                raise Unsupported('assignment to a substituted loop temporary')
            target = expr(lhs, temporaries)
            value = expr(rhs, temporaries)
            op = _op(n, raw)
            recurrent = False
            if op in {'+=', '-='}:
                recurrent = True
                value = {'op': op[0], 'args': [value]}
            elif op == '=':
                rn = _unwrap(rhs)
                rp = list(rn.get_children())
                if rn.kind == K.BINARY_OPERATOR and _op(rn, raw) in {'+', '-'} and len(rp) == 2 and key(lhs) == key(rp[0]):
                    recurrent = True
                    value = {'op': _op(rn, raw), 'args': [expr(rp[1], temporaries)]}
            else:
                raise Unsupported('assignment operator')
            varying = uses(target, ind.get_usr())
            loads = [x for x in nodes(value) if x['op'] == 'load']
            if not loads:
                raise Unsupported('FP data access required')
            if not varying and recurrent:
                phase = 'reduction'
                if target['op'] == 'value' and uses(value, target['usr']):
                    raise Unsupported('non-additive recurrence')
            elif varying and target['op'] == 'load':
                phase = 'update'
                if memory_degree(value) > 1:
                    raise Unsupported('nonlinear update')
            else:
                raise Unsupported('unsupported recurrence')
            phases.append({'phase': phase, 'target': target, 'expression': value,
                           'recurrent': recurrent,
                           'scalar_type': lhs.type.get_canonical().spelling, 'masks': list(masks),
                           'source': text(n), 'seed': 'existing destination value at loop entry'})

        statements(body)
        if set(temporaries) - temporaries.used:
            raise Unsupported('unused FP temporary may affect floating-point state')
        if not phases:
            raise Unsupported('no phases')
        if any(p['phase'] == 'update' for p in phases) and any(p['phase'] == 'reduction' for p in phases):
            raise Unsupported('mixed reduction/write dependence requires separate analysis')
        flat = [x for p in phases for x in nodes(p['expression'])]
        if phases[0]['phase'] == 'update':
            family = 'update'
        elif any(x['op'] == '*' and len(x.get('args', [])) == 2 and x['args'][0] == x['args'][1]
                 and x['args'][0]['op'] == '-' and len(x['args'][0].get('args', [])) == 2 for x in flat):
            family = 'variance'
        elif len(phases) > 2:
            family = 'moments'
        elif len(phases) > 1:
            family = 'multiple_dot'
        else:
            family = 'dot'
        accesses = [x for p in phases for e in (p['target'], p['expression']) for x in nodes(e) if x['op'] == 'load']
        layouts = sorted({x['layout'] for x in accesses})
        nested = any(x.get('base', {}).get('op') == 'load' for x in accesses)
        blockers = ['memory_bounds_and_strides', 'alias_and_loop_dependencies', 'floating_point_tolerance',
                    'whole_operation_observer', 'beyond_llc_measurement']
        if auxiliary:
            blockers.append('coupled_auxiliary_induction')
        if nested:
            blockers.append('nested_row_or_column_layout')
        if family == 'variance':
            blockers.append('original_program_qualification')
        targets = {p['target']['usr'] for p in phases if p['target']['op'] == 'value'}
        if any(any(uses(p['expression'], usr) for usr in targets) for p in phases):
            blockers.append('coupled_reduction_accumulators')
        interval = raw[loop.extent.start.offset:loop.extent.end.offset]
        fn_body=next((ch for ch in fn.get_children() if ch.kind==K.COMPOUND_STMT),None)
        top=list(fn_body.get_children()) if fn_body else []
        def descendants(n):
            yield n
            for ch in n.get_children():yield from descendants(ch)
        fn_nodes=list(descendants(fn_body)) if fn_body else []
        target_usrs={p['target']['usr'] for p in phases if p['target']['op']=='value'}
        escaped=set()
        for node in fn_nodes:
            sub=list(node.get_children())
            if node.kind==K.VAR_DECL and node.type.get_canonical().kind in {c.TypeKind.LVALUEREFERENCE,c.TypeKind.RVALUEREFERENCE}:
                escaped.update(x.referenced.get_usr() for x in descendants(node) if x.kind==K.DECL_REF_EXPR and x.referenced and x.referenced.get_usr() in target_usrs)
            if node.kind==K.CALL_EXPR and node.referenced:
                for arg,param in zip(node.get_arguments(),node.referenced.get_arguments()):
                    if param.type.get_canonical().kind in {c.TypeKind.LVALUEREFERENCE,c.TypeKind.RVALUEREFERENCE}:
                        escaped.update(x.referenced.get_usr() for x in descendants(arg) if x.kind==K.DECL_REF_EXPR and x.referenced and x.referenced.get_usr() in target_usrs)
            if node.kind==K.LAMBDA_EXPR:
                escaped.update(x.referenced.get_usr() for x in descendants(node) if x.kind==K.DECL_REF_EXPR and x.referenced and x.referenced.get_usr() in target_usrs)
        params={a.get_usr() for a in fn.get_arguments()}
        mutable_params=set()
        for node in fn_nodes:
            ch=list(node.get_children())
            if node.kind in {K.BINARY_OPERATOR,K.COMPOUND_ASSIGNMENT_OPERATOR} and len(ch)==2 and (node.kind==K.COMPOUND_ASSIGNMENT_OPERATOR or _op(node,raw)=='='):
                lhs=_unwrap(ch[0])
                if lhs.kind==K.DECL_REF_EXPR and lhs.referenced and lhs.referenced.get_usr() in params:mutable_params.add(lhs.referenced.get_usr())
            if node.kind==K.UNARY_OPERATOR and ch:
                operand=_unwrap(ch[0]);tokens={t.spelling for t in node.get_tokens()}
                if operand.kind==K.DECL_REF_EXPR and operand.referenced and operand.referenced.get_usr() in params and tokens.intersection({'&','++','--'}):mutable_params.add(operand.referenced.get_usr())
            if node.kind==K.VAR_DECL and node.type.get_canonical().kind in {c.TypeKind.LVALUEREFERENCE,c.TypeKind.RVALUEREFERENCE}:
                mutable_params.update(x.referenced.get_usr() for x in descendants(node) if x.kind==K.DECL_REF_EXPR and x.referenced and x.referenced.get_usr() in params)
            if node.kind==K.CALL_EXPR and node.referenced:
                for arg,param in zip(node.get_arguments(),node.referenced.get_arguments()):
                    if param.type.get_canonical().kind in {c.TypeKind.LVALUEREFERENCE,c.TypeKind.RVALUEREFERENCE}:
                        mutable_params.update(x.referenced.get_usr() for x in descendants(arg) if x.kind==K.DECL_REF_EXPR and x.referenced and x.referenced.get_usr() in params)
        patterns.append({'function': _qualified(fn), 'function_usr': fn.get_usr(), 'line': loop.location.line,
                         'loop_offset': loop.extent.start.offset, 'end_offset': loop.extent.end.offset,
                         'source_sha256': hashlib.sha256(interval).hexdigest(), 'family': family,
                         'body_source': text(body),
                         'escaped_reduction_targets':sorted(escaped),
                         'mutable_parameters':sorted(mutable_params),
                         'function_offset':fn.location.offset,
                         'unconditional_top_level_loops':[ch.extent.start.offset for ch in top if ch.kind==K.FOR_STMT],
                         'straightline_function_body':bool(top) and all(ch.kind in {K.DECL_STMT,K.FOR_STMT,K.RETURN_STMT} for ch in top) and all(ch.kind!=K.RETURN_STMT for ch in top[:-1]),
                         'range': {'initialization': text(init), 'condition': condition, 'increment': text(inc),
                                   'induction': ind.spelling, 'induction_usr': ind.get_usr(), 'induction_type': ind.type.get_canonical().spelling,
                                   'declared': init.kind == K.DECL_STMT,
                                   'start': expr(list(ind.get_children())[-1],{}) if init.kind==K.DECL_STMT else expr(list(init.get_children())[1],{})},
                         'phases': phases, 'memory_layouts': layouts, 'auxiliary_inductions': auxiliary,
                         'surrounding_loops': parents, 'preserve_outer_order': bool(parents),
                         'variants_to_investigate': ['N1', 'N4', 'MVV'],
                         'mvv_requires': 'stable shared input across rows and amortized packing; otherwise refresh and charge preparation',
                         'status': 'recognized_requires_proof', 'rewrite_authorized': False,
                         'proof_obligations': blockers})

    def walk(n, fn=None, parents=()):
        if n.location.file and Path(str(n.location.file)).resolve() != path:
            return
        if n.kind in FUNCTIONS:
            fn, parents = n, ()
        if n.kind == K.FOR_STMT and fn and (function_usrs is None or fn.get_usr() in function_usrs):
            try:
                if raw[n.extent.start.offset:n.extent.start.offset + 3] != b'for':
                    raise Unsupported('macro')
                recognize(n, fn, parents)
            except Unsupported:
                pass
        child_parents = (*parents, n.extent.start.offset) if n.kind in LOOPS else parents
        for ch in n.get_children():
            walk(ch, fn, child_parents)

    walk(unit.cursor)
    return {'patterns': patterns, 'errors': [], 'recognition_only': True,
            'scope': 'selected function and same-file call closure when provided; surrounding code retained'}


def selected_function_scope(inventory, fn):
    scope = {fn['usr']}
    if fn.get('program_harness'):
        known = {f['usr']: f for f in inventory['function_records']}
        queue = list(scope)
        while queue:
            for callee in known.get(queue.pop(), {}).get('callees', []):
                if callee in known and callee not in scope:
                    scope.add(callee)
                    queue.append(callee)
    return scope
