"""Source syntax selects exploration hints, never proves independence."""
from .candidate_patch import function_contract


def transformation_families(source, numerical_contract=None):
    """Source-conditioned actions, not benchmark recipes or legality proofs.

    Descriptors state the proof obligations the generated code still has to
    satisfy. Names, historical acceptance and held-out outcomes are not inputs.
    """
    from collections import Counter

    from .generation_context import arithmetic_policy

    policy = arithmetic_policy(numerical_contract)
    _, function, _ = function_contract(source)
    nodes = list(function.walk_preorder())
    loops = [n for n in nodes if n.kind.name in {"FOR_STMT", "WHILE_STMT", "DO_STMT"}]
    arrays = sum(n.kind.name == "ARRAY_SUBSCRIPT_EXPR" for n in nodes)
    control = any(n.kind.name in {"IF_STMT", "CONDITIONAL_OPERATOR", "GOTO_STMT"}
                  for n in nodes)
    loop_bodies = [list(loop.get_children())[-1] for loop in loops]
    body_nodes = [node for body in loop_bodies for node in body.walk_preorder()]
    numeric_writes = 0
    integer_state_updates = False
    indirect_access = False
    for node in body_nodes:
        parts = list(node.get_children())
        if node.kind.name == "ARRAY_SUBSCRIPT_EXPR" and len(parts) == 2:
            indirect_access |= any(
                child.kind.name == "ARRAY_SUBSCRIPT_EXPR"
                for child in parts[1].walk_preorder()
            )
        if node.kind.name not in {
            "BINARY_OPERATOR", "COMPOUND_ASSIGNMENT_OPERATOR", "UNARY_OPERATOR"
        } or not parts:
            continue
        lhs = parts[0]
        dtype = lhs.type.get_canonical().spelling
        if node.kind.name == "UNARY_OPERATOR":
            updates = any(t.spelling in {"++", "--"} for t in node.get_tokens())
        else:
            if len(parts) != 2:
                continue
            operator = "".join(t.spelling for t in node.get_tokens()
                               if parts[0].extent.end.offset <= t.extent.start.offset
                               < parts[1].extent.start.offset)
            updates = operator in {"=", "+=", "-=", "*=", "/=", "&=", "|=", "^="}
        if updates:
            numeric_writes += dtype in {"float", "double", "long double"}
            integer_state_updates |= dtype in {
                "int", "unsigned int", "long", "unsigned long", "long long",
                "unsigned long long", "short", "unsigned short",
            }
    recurrence = False
    fp_expressions = Counter()
    for node in nodes:
        parts = list(node.get_children())
        dtype = node.type.get_canonical().spelling
        if node.kind.name == "BINARY_OPERATOR" and dtype in {"float", "double"}:
            fp_expressions[tuple(t.spelling for t in node.get_tokens())] += 1
        if node.kind.name not in {"COMPOUND_ASSIGNMENT_OPERATOR", "BINARY_OPERATOR"}:
            continue
        if len(parts) != 2:
            continue
        lhs = parts[0]
        while lhs.kind.name in {"UNEXPOSED_EXPR", "PAREN_EXPR"}:
            children = list(lhs.get_children())
            if len(children) != 1:
                break
            lhs = children[0]
        if lhs.kind.name != "DECL_REF_EXPR" or lhs.type.get_canonical().spelling not in {
            "float", "double"
        }:
            continue
        operator = "".join(t.spelling for t in node.get_tokens()
                           if parts[0].extent.end.offset <= t.extent.start.offset
                           < parts[1].extent.start.offset)
        if node.kind.name == "COMPOUND_ASSIGNMENT_OPERATOR":
            recurrence = True
        elif operator == "=" and lhs.referenced:
            recurrence |= any(n.kind.name == "DECL_REF_EXPR" and n.referenced
                              and n.referenced.get_usr() == lhs.referenced.get_usr()
                              for n in parts[1].walk_preorder())

    families = []

    def add(identity, instruction, obligations):
        families.append({
            "id": identity, "instruction": instruction,
            "requires_proof": obligations,
            "arithmetic_mode": policy["mode"],
            "applicability": "source syntax only; independence is not established",
        })

    if recurrence and policy["allows_reassociation"]:
        add("guarded_reassociation",
            "Explore a grouped or lane-partitioned FP recurrence under the frozen "
            "tolerance. Establish special-value behavior and use a legal fallback "
            "when its arithmetic cannot meet ARITHMETIC_POLICY.",
            ["strict-oracle tolerance and exact special values",
             "unchanged memory dependencies, observations and termination"])
    elif recurrence:
        add("ordered_term_pack",
            "Keep the FP recurrence in its scalar SOURCE order. Pack only useful "
            "independent term computations, never identical recurrence lanes.",
            ["exact typed operation tree and accumulation order",
             "independent terms actually used by the source recurrence"])
    if loops and numeric_writes >= 2:
        add("loop_fission",
            "Explore separation of independent statement streams, keeping any "
            "scalar recurrence ordered. A split must preserve every read/write "
            "dependence across iterations and the original alias contract.",
            ["complete cross-statement and cross-iteration dependence analysis",
             "same loop coverage, source effects and numerical contract"])
    if loops and arrays:
        add("prefix_peeling",
            "Explore a bounded scalar prefix or boundary region followed by "
            "useful packed work. Derive the split from SOURCE bounds, including "
            "empty and short inputs; a peeled copy alone is not substantive SIMD.",
            ["each original iteration executes once with no speculative access",
             "correct ordered boundary state and exact indices"])
    if integer_state_updates:
        add("index_recurrence",
            "Explore deriving integer index state from legal induction values "
            "to expose useful independent work. Preserve nonzero starts, casts, "
            "overflow domain and every original effective address.",
            ["integer arithmetic and final state equivalence on valid SOURCE inputs",
             "unchanged addresses, bounds and memory dependences"])
    if indirect_access:
        add("indexed_lanes",
            "Explore useful indexed lane work with proven valid addresses. "
            "Gather does not prove independence; scatter needs conflict handling "
            "or a SOURCE-order fallback for duplicate destination indices.",
            ["index range and duplicate-index semantics",
             "alias, read/write order and unused-lane safety"])
    if control:
        add("control_regions",
            "Explore loop-invariant dispatch or an ordered partition into homogeneous "
            "iteration regions. Preserve every branch's original writes and predicates.",
            ["same iteration coverage and dependent update order",
             "same first-hit, early-exit and unordered comparison behavior"])
        add("lane_predication",
            "Explore independent lane masks with useful packed comparisons or "
            "arithmetic. Preserve inactive destinations and all else computations.",
            ["no speculative invalid memory access",
             "unchanged NaN comparisons and inactive writes"])
        if integer_state_updates and arrays:
            add("stable_lane_packing",
                "Explore stable packing or prefix-counted lane positions only "
                "when SOURCE preserves item order. Keep the same predicate, "
                "destination count, inactive storage and dependent selection state.",
                ["stable item order and exact integer prefix/count state",
                 "no output overflow, invalid speculative load or altered first hit"])
    if len(loops) > 1:
        add("layout_schedule",
            "Explore legal blocking, contiguous inner work or invariant reuse without "
            "changing the public buffer layout. Retain every real memory dependence.",
            ["source addresses, extents and alias contract",
             "legal iteration schedule under ARITHMETIC_POLICY"])
    if arrays >= 3 or any(count > 1 for count in fp_expressions.values()):
        add("memory_reuse",
            "Reuse repeated numerical expressions or genuinely redundant memory work "
            "only when preceding writes cannot invalidate it. One-use aliases fail "
            "the substantive transformation objective.",
            ["no load moved across an aliasing write",
             "a real reuse opportunity, not renamed scalar expressions"])
    if loops and arrays and not recurrence:
        add("independent_pack",
            "Map independently legal source computations to used packed lanes; "
            "establish addresses, bounds and tails from SOURCE before each access.",
            ["independence or a valid original-order alias fallback",
             "useful packed computation, not vector load/unpack bookkeeping"])
    if not families:
        add("dependency_preserving_schedule",
            "Inspect independent work around the original ordered computations. "
            "If no useful legal SIMD region exists, do not disguise a source copy "
            "as a transformation.",
            ["useful independent computation must be demonstrated",
             "original calls, state and observable order remain intact"])
    return families


def exploration_hints(source):
    _, function, _ = function_contract(source)
    flags = set()

    def visit(node, depth=0):
        kind = node.kind.name
        children = list(node.get_children())
        if kind in {'FOR_STMT', 'WHILE_STMT', 'DO_STMT'}:
            if depth:
                flags.add('nested_layout')
            depth += 1
        if depth and kind == 'IF_STMT':
            flags.add('predication')
        if depth and kind == 'COMPOUND_ASSIGNMENT_OPERATOR' and children:
            lhs = children[0]
            while lhs.kind.name in {'UNEXPOSED_EXPR', 'PAREN_EXPR'}:
                parts = list(lhs.get_children())
                if len(parts) != 1:
                    break
                lhs = parts[0]
            if lhs.kind.name == 'DECL_REF_EXPR' and lhs.type.get_canonical().spelling in {'float', 'double'}:
                flags.add('ordered_reduction')
        if kind == 'ARRAY_SUBSCRIPT_EXPR' and len(children) == 2:
            if any(n.kind.name == 'ARRAY_SUBSCRIPT_EXPR' for n in children[1].walk_preorder()):
                flags.add('indirect_access')
        for child in children:
            visit(child, depth)

    visit(function)
    choices = (
        ('ordered_reduction', 'Keep scalar accumulation in SOURCE order. Pack only independent term computations; identical broadcast recurrence lanes are not useful SIMD.'),
        ('predication', 'Explore independent branch masks. Preserve complete else cases, NaN comparisons, signed zero and untouched inactive destinations.'),
        ('nested_layout', 'Explore contiguous inner work or invariant reuse only when dependences permit. Retain exact FP grouping and dependent iteration order.'),
        ('indirect_access', 'Explore independent indexed work only with proved bounds and alias legality. Retain dependent updates and a correct scalar fallback.'),
    )
    return [choice for choice in choices if choice[0] in flags]


def replicated_scalar_lanes(source, candidate):
    """A narrow rejection: one scalar recurrence copied into equal SIMD lanes.

    Unknown calls, memory operands, distinct-lane construction and multiple source
    recurrences are outside this filter. This is not an equivalence certificate.
    """
    try:
        _, original, _ = function_contract(source)
        _, changed, _ = function_contract(candidate)
        nodes = list(original.walk_preorder())
        if any(n.kind.name in {'ARRAY_SUBSCRIPT_EXPR', 'CALL_EXPR'} for n in nodes):
            return False
        if any(n.kind.name == 'UNARY_OPERATOR' and any(t.spelling in {'*', '&'} for t in n.get_tokens()) for n in nodes):
            return False
        loops = [n for n in nodes if n.kind.name == 'FOR_STMT']
        if len(loops) != 1:
            return False
        body = list(loops[0].get_children())[-1]
        statements = list(body.get_children()) if body.kind.name == 'COMPOUND_STMT' else [body]
        if len(statements) != 1 or statements[0].kind.name != 'COMPOUND_ASSIGNMENT_OPERATOR':
            return False
        lhs = list(statements[0].get_children())[0]
        if lhs.kind.name != 'DECL_REF_EXPR' or lhs.type.get_canonical().spelling not in {'float', 'double'}:
            return False
        allowed = {'_mm_set1_ps', '_mm_setzero_ps', '_mm_add_ps', '_mm_sub_ps', '_mm_mul_ps', '_mm_div_ps', '_mm_cvtss_f32',
                   '_mm256_set1_ps', '_mm256_setzero_ps', '_mm256_add_ps', '_mm256_sub_ps', '_mm256_mul_ps', '_mm256_div_ps', '_mm256_cvtss_f32'}
        cnodes = list(changed.walk_preorder())
        calls = [n.spelling for n in cnodes if n.kind.name == 'CALL_EXPR']
        if not calls or any(name not in allowed for name in calls):
            return False
        if any(n.kind.name == 'ARRAY_SUBSCRIPT_EXPR' for n in cnodes):
            return False
        if any(n.kind.name == 'UNARY_OPERATOR' and any(t.spelling in {'*', '&'} for t in n.get_tokens()) for n in cnodes):
            return False
        # Every vector value starts from a splat; the whitelisted operations
        # preserve equality of lanes, and every extraction observes lane zero.
        return any(name.endswith('cvtss_f32') for name in calls) and any(
            name in allowed and name.endswith(('add_ps', 'sub_ps', 'mul_ps', 'div_ps')) for name in calls)
    except (ValueError, StopIteration, IndexError):
        return False
