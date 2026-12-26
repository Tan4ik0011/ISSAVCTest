"""Concrete address coincidences in original affine access summaries.

Diagnostics only: no candidate rewriting and no general independence claim.
Conditional stores are treated as potential dependencies, not proved executions.
"""
import ast


def integer_expression(value, parameters):
    if type(value) is int:
        return value
    if not isinstance(value, str) or len(value) > 200:
        return None
    def visit(node):
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return node.value
        if isinstance(node, ast.Name):
            number = parameters.get(node.id)
            if isinstance(number, str) and number.lstrip("-+").isdigit():
                return int(number)
            return number if type(number) is int else None
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            operand = visit(node.operand)
            return None if operand is None else (-operand if isinstance(node.op, ast.USub) else operand)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult)):
            left, right = visit(node.left), visit(node.right)
            if left is None or right is None:
                return None
            if isinstance(node.op, ast.Add): return left + right
            if isinstance(node.op, ast.Sub): return left - right
            return left * right
        return None
    try:
        return visit(ast.parse(value, mode="eval").body)
    except (SyntaxError, ValueError, RecursionError):
        return None


def source_alias_witnesses(loops, replay, *, maximum=4):
    parameters = replay.get("parameters") or {}
    pointers = replay.get("pointers") or {}
    results, seen = [], set()
    for loop in loops:
        step = loop.get("step")
        if type(step) is not int or step <= 0:
            continue
        # index_ir bounds describe ARRAY indices; use actual loop bounds for
        # iteration feasibility. They differ for accesses such as a[i-2].
        lower_bound, upper_bound = loop.get("lower") or {}, loop.get("upper") or {}
        if lower_bound.get("is_inclusive") is not True:
            continue
        iteration_lower = integer_expression(lower_bound.get("expr"), parameters)
        iteration_upper = integer_expression(upper_bound.get("expr"), parameters)
        if iteration_lower is None or iteration_upper is None:
            continue
        iteration_upper -= 0 if upper_bound.get("is_inclusive") is True else 1
        accesses = []
        for access in loop.get("accesses", []):
            pointer = pointers.get(access.get("variable")) or {}
            index = access.get("index_ir") or {}
            if not (pointer.get("buffer_id") and type(pointer.get("offset_elements")) is int
                    and index.get("affine") and index.get("range_proven")):
                continue
            coefficient = integer_expression(index.get("coefficient"), parameters)
            base = integer_expression(index.get("symbolic_base") or 0, parameters)
            lower, upper = iteration_lower, iteration_upper
            if index.get("induction_variable") != loop.get("induction"):
                continue
            if None in (coefficient, base, lower, upper) or coefficient == 0 or lower > upper:
                continue
            accesses.append((access, pointer, coefficient, base, lower, upper, index.get("induction_variable")))
        for write in accesses:
            if write[0].get("access") not in {"WRITE", "READ_WRITE"}:
                continue
            for read in accesses:
                if read[0].get("access") not in {"READ", "READ_WRITE"}:
                    continue
                wa, wp, wc, wb, wl, wu, wi = write
                ra, rp, rc, rb, rl, ru, ri = read
                if (wp["buffer_id"] != rp["buffer_id"] or wa.get("dtype") != ra.get("dtype")
                        or wi != ri or not wi or wc != rc):
                    continue
                numerator = wp["offset_elements"] + wb - rp["offset_elements"] - rb
                if numerator % wc:
                    continue
                delta = numerator // wc
                if delta <= 0 or delta % step:
                    continue
                first = max(wl, rl - delta)
                first = wl + ((first - wl + step - 1) // step) * step
                following = first + delta
                if first > wu or not rl <= following <= ru or (following - rl) % step:
                    continue
                write_index, read_index = wc * first + wb, rc * following + rb
                backing_index = wp["offset_elements"] + write_index
                buffer = (replay.get("buffers") or {}).get(wp["buffer_id"]) or {}
                length = buffer.get("length_elements")
                if backing_index < 0 or (type(length) is int and backing_index >= length):
                    continue
                key = (loop.get("id"), wa["variable"], ra["variable"], delta, write_index, read_index)
                if key in seen:
                    continue
                seen.add(key)
                results.append({"loop_id": loop.get("id"), "induction": wi,
                    "carried_distance_iterations": delta // step,
                    "write": {"parameter": wa["variable"], "index": write_index, "iteration": first},
                    "later_read": {"parameter": ra["variable"], "index": read_index, "iteration": following},
                    "backing_buffer": wp["buffer_id"], "backing_index": backing_index,
                    "fact": f"The SOURCE write to {wa['variable']}[{write_index}] and later read from {ra['variable']}[{read_index}] have the same address under the recorded pointer relationship. If both accesses execute, preserve this ordered dependency. Batch loads before these stores need separate alias handling or an original scalar path.",
                    "scope": "Concrete address equality from original affine summaries and recorded pointers; conditional stores imply a potential dependency, not a proved executed store."})
                if len(results) >= maximum:
                    return results
    return results
