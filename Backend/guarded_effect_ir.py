"""Bounded conditional FP32 effects, independently extracted from pinned TSVC C++.

This certificate is deliberately small: one guarded pointwise update in SOURCE,
one contiguous AVX2 result-blend/store in the candidate. Unsupported syntax is
never silently discarded. Native validation, SIMD emission and timing remain
separate requirements; this is not a general C++ equivalence proof.
"""

from __future__ import annotations

import itertools
import json
import math
import re
import struct

from .candidate_patch import digest, function_contract
from .numerical_contract import compare
from .numerical_contract import contract as numerical_contract
from .tsvc_context import contract as harness_contract
from .tsvc_context import split_context

VERSION = "guarded_effect_ir_v1"
BUFFERS = {"a", "b", "c", "d", "e", "x"}
COMPARISONS = {">": "gt", ">=": "ge", "<": "lt", "<=": "le", "==": "eq", "!=": "ne"}
CMP_CODES = {
    "_CMP_GT_OQ": "gt", "_CMP_GT_OS": "gt", "30": "gt", "14": "gt",
    "_CMP_GE_OQ": "ge", "_CMP_GE_OS": "ge", "29": "ge", "13": "ge",
    "_CMP_LT_OQ": "lt", "_CMP_LT_OS": "lt", "17": "lt", "1": "lt",
    "_CMP_LE_OQ": "le", "_CMP_LE_OS": "le", "18": "le", "2": "le",
    "_CMP_EQ_OQ": "eq", "_CMP_EQ_OS": "eq", "0": "eq", "16": "eq",
    "_CMP_NEQ_UQ": "ne", "_CMP_NEQ_US": "ne", "4": "ne", "20": "ne",
}
TOKEN = re.compile(
    r"\s+|//[^\n]*|/\*[\s\S]*?\*/|(?:\d+\.\d*|\.\d+|\d+)"
    r"(?:[eE][+-]?\d+)?[fF]?|[A-Za-z_]\w*|>=|<=|==|!=|[()+*/\[\],&<>-]"
)


class UnsupportedError(ValueError):
    """No certificate can be established for this syntax or environment."""


def _tokens(text):
    result, position = [], 0
    for match in TOKEN.finditer(text):
        if match.start() != position:
            raise UnsupportedError("Unsupported expression token")
        value = match[0]
        if not value.isspace() and not value.startswith(("//", "/*")):
            result.append(value)
        position = match.end()
    if position != len(text):
        raise UnsupportedError("Unsupported expression suffix")
    return result


def _children(node):
    return [child for child in node.get_children() if child.kind.name not in {
        "TYPE_REF", "NAMESPACE_REF", "TEMPLATE_REF",
    }]


def _unwrap(node):
    while node.kind.name in {"UNEXPOSED_EXPR", "PAREN_EXPR"}:
        children = _children(node)
        if len(children) != 1:
            break
        # Never erase a narrowing/converting expression over nonliteral data.
        if (node.type.get_canonical().spelling
                != children[0].type.get_canonical().spelling
                and children[0].kind.name not in {"FLOATING_LITERAL", "INTEGER_LITERAL"}):
            break
        node = children[0]
    return node


def _operator(node):
    children = _children(node)
    if len(children) != 2:
        raise UnsupportedError("Expected binary operation")
    return "".join(token.spelling for token in node.get_tokens()
                   if children[0].extent.end.offset <= token.extent.start.offset
                   < children[1].extent.start.offset)


def _fp32(value):
    try:
        return struct.unpack(">f", struct.pack(">f", value))[0]
    except OverflowError:
        return math.copysign(math.inf, value)


def _constant(token):
    return ["fp32", struct.pack(">f", _fp32(float(str(token).rstrip("fF")))).hex()]


class Expression:
    """Restricted source-token grammar with declaration-bound, checked locals."""

    def __init__(self, text, environment, induction, scale):
        self.tokens = _tokens(text)
        self.position = 0
        self.environment = environment
        self.induction = induction
        self.scale = scale

    def take(self, expected=None):
        if self.position >= len(self.tokens):
            raise UnsupportedError("Incomplete expression")
        token = self.tokens[self.position]
        self.position += 1
        if expected is not None and token != expected:
            raise UnsupportedError("Unexpected expression token")
        return token

    def peek(self):
        return self.tokens[self.position] if self.position < len(self.tokens) else ""

    def parse(self):
        result = self.expression()
        if self.position != len(self.tokens):
            raise UnsupportedError("Unconsumed expression operation")
        return result

    def expression(self, minimum=0):
        token = self.take()
        if token == "(":
            # Numeric literal conversion to the sole supported FP type.
            if self.peek() in {"float", "real_t"}:
                self.take()
                self.take(")")
                result = self.expression(50)
                if result[0] != "fp32":
                    raise UnsupportedError("Only literal FP32 casts supported")
            else:
                result = self.expression()
                self.take(")")
        elif token in {"-", "+"}:
            result = self.expression(50)
            if result[0] not in {"fp32", "integer"}:
                raise UnsupportedError("Unsupported unary operation")
            if token == "-":
                result = (_constant(-_evaluate(result, {})) if result[0] == "fp32"
                          else ("integer", -result[1]))
        elif token == "&":
            result = self.expression(50)
            if result[0] != "element":
                raise UnsupportedError("Address-of requires a pointwise element")
            result = ("pointer", result[1], result[2], result[3])
        elif re.fullmatch(r"\d+", token):
            result = ("integer", int(token))
        elif re.fullmatch(r"(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?[fF]?", token):
            result = _constant(token)
        elif token in self.environment:
            result = self.environment[token]
        elif token == self.induction:
            result = ("index", 1, 0)
        elif token in CMP_CODES:
            result = ("compare_code", CMP_CODES[token])
        elif self.peek() == "(":
            self.take("(")
            args = []
            if self.peek() != ")":
                while True:
                    args.append(self.expression())
                    if self.peek() != ",":
                        break
                    self.take(",")
            self.take(")")
            result = self.call(token, args)
        else:
            raise UnsupportedError("Unknown declaration or operation: " + token)
        while self.peek() == "[":
            self.take("[")
            index = self.expression()
            self.take("]")
            if result[0] != "pointer" or result[2:] != (0, 0):
                raise UnsupportedError("Unsupported array base")
            coefficient, offset = self.index(index)
            result = ("element", result[1], coefficient, offset)
        precedence = {"==": 10, "!=": 10, ">": 10, "<": 10, ">=": 10,
                      "<=": 10, "+": 20, "-": 20, "*": 30, "/": 30}
        while self.peek() in precedence and precedence[self.peek()] >= minimum:
            operation = self.take()
            right = self.expression(precedence[operation] + 1)
            result = self.binary(operation, result, right)
        return result

    @staticmethod
    def index(value):
        if value[0] == "integer":
            return 0, value[1]
        if value[0] == "index":
            return value[1:]
        raise UnsupportedError("Unsupported index expression")

    def scalar(self, value):
        if value[0] == "element":
            if value[2:] != (self.scale, 0):
                raise UnsupportedError("Access is not the same pointwise element")
            return ["load", value[1]]
        if value[0] == "integer":
            return _constant(value[1])
        if value[0] in {"load", "fp32", "add", "mul", "select"}:
            return value
        raise UnsupportedError("Unsupported scalar value")

    def binary(self, operation, left, right):
        if left[0] == "pointer" and operation in {"+", "-"}:
            coefficient, offset = self.index(right)
            sign = 1 if operation == "+" else -1
            if left[2:] != (0, 0) or coefficient != self.scale or offset != 0:
                raise UnsupportedError(
                    "Unproved pointer range or intermediate pointer arithmetic"
                )
            return ("pointer", left[1], coefficient * sign, offset * sign)
        if left[0] in {"integer", "index"} and right[0] in {"integer", "index"}:
            a, b = self.index(left), self.index(right)
            if operation == "*" and (a[0] == 0 or b[0] == 0):
                result = (a[0] * b[1] + b[0] * a[1], a[1] * b[1])
            elif operation in {"+", "-"}:
                sign = 1 if operation == "+" else -1
                result = (a[0] + sign * b[0], a[1] + sign * b[1])
            else:
                raise UnsupportedError("Unsupported integer arithmetic")
            # Bound every intermediate, not only the simplified final address.
            low, high = sorted((result[1], result[0] * 32000 + result[1]))
            if low < -2147483648 or high > 2147483647:
                raise UnsupportedError("Intermediate integer overflow cannot be excluded")
            return ("index", *result) if result[0] else ("integer", result[1])
        if operation in COMPARISONS:
            return [COMPARISONS[operation], self.scalar(left), self.scalar(right)]
        if operation in {"+", "*"}:
            return [{"+": "add", "*": "mul"}[operation],
                    self.scalar(left), self.scalar(right)]
        raise UnsupportedError("Unsupported FP operation")

    def address(self, value):
        if value[0] != "pointer" or value[2:] != (self.scale, 0):
            raise UnsupportedError("Vector access lacks complete pointwise range")
        return value[1]

    def call(self, name, args):
        if name in {"_mm256_loadu_ps", "_mm256_load_ps"} and len(args) == 1:
            if name == "_mm256_load_ps":
                raise UnsupportedError("Aligned access has no alignment proof")
            return ("vector", ["load", self.address(args[0])])
        if name == "_mm256_set1_ps" and len(args) == 1:
            return ("vector", self.scalar(args[0]))
        if name == "_mm256_setzero_ps" and not args:
            return ("vector", ["fp32", "00000000"])
        if name in {"_mm256_mul_ps", "_mm256_add_ps"} and len(args) == 2:
            if any(arg[0] != "vector" for arg in args):
                raise UnsupportedError("Mismatched vector operand")
            return ("vector", ["mul" if "mul" in name else "add", args[0][1], args[1][1]])
        if name == "_mm256_cmp_ps" and len(args) == 3:
            if args[0][0] != "vector" or args[1][0] != "vector":
                raise UnsupportedError("Mismatched comparison operands")
            code = args[2]
            if code[0] == "integer" and str(code[1]) in CMP_CODES:
                code = ("compare_code", CMP_CODES[str(code[1])])
            if code[0] != "compare_code":
                raise UnsupportedError("Unsupported comparison predicate")
            return ("mask", [code[1], args[0][1], args[1][1]])
        if name == "_mm256_blendv_ps" and len(args) == 3:
            if [arg[0] for arg in args] != ["vector", "vector", "mask"]:
                raise UnsupportedError("Blend requires an actual all-bits comparison mask")
            return ("vector", ["select", args[2][1], args[1][1], args[0][1]])
        raise UnsupportedError("Unsupported call: " + name)


def _evaluate(value, inputs):
    operation = value[0]
    if operation == "load":
        return inputs[value[1]]
    if operation == "fp32":
        return struct.unpack(">f", bytes.fromhex(value[1]))[0]
    left, right = _evaluate(value[1], inputs), _evaluate(value[2], inputs)
    if operation == "add":
        return _fp32(left + right)
    if operation == "mul":
        return _fp32(left * right)
    if operation == "gt":
        return left > right
    if operation == "ge":
        return left >= right
    if operation == "lt":
        return left < right
    if operation == "le":
        return left <= right
    if operation == "eq":
        return left == right
    if operation == "ne":
        return left != right
    raise UnsupportedError("Unknown effect operation")


def compare_effects(expected, actual):
    """Exact supported match or a finite FP32 witness; no mismatch-by-syntax claim."""
    if expected == actual:
        return {"status": "verified", "reason": "Exact typed conditional effect matches"}
    if expected.get("output") != actual.get("output"):
        return {"status": "rejected", "reason": "Candidate changes another memory object"}
    names = set()

    def collect(value):
        if isinstance(value, list) and value:
            if value[0] == "load":
                names.add(value[1])
            else:
                for child in value[1:]:
                    collect(child)

    for effect in (expected, actual):
        for field in ("predicate", "active", "inactive"):
            collect(effect[field])
    if not names <= BUFFERS or len(names) > 4:
        return {"status": "unsupported", "reason": "Effect differs outside witness scope"}
    names = sorted(names)
    values = (0.0, -0.0, 1.0, -1.0, 2.0, math.nan, math.inf, -math.inf)
    try:
        for assignment in itertools.product(values, repeat=len(names)):
            inputs = dict(zip(names, assignment, strict=True))
            results = []
            for effect in (expected, actual):
                selected = (
                    "active" if _evaluate(effect["predicate"], inputs) else "inactive"
                )
                results.append(_evaluate(effect[selected], inputs))
            if not compare(*results, mode="strict"):
                return {
                    "status": "rejected", "reason": "FP32 distinguishing input found",
                    "counterexample": {
                        "inputs": {name: repr(value) for name, value in inputs.items()},
                        "expected": repr(results[0]), "actual": repr(results[1]),
                    },
                }
    except (ValueError, TypeError, IndexError, KeyError, OverflowError) as error:
        return {"status": "unsupported", "reason": str(error)}
    return {"status": "unsupported",
            "reason": "Different effect; equivalence unestablished"}


class Function:
    def __init__(self, source):
        self.source = source
        self.raw = source.encode()
        self.tu, self.node, self.signature = function_contract(source)
        if any(child.kind.name not in {"PARM_DECL", "COMPOUND_STMT"}
               for child in self.node.get_children()):
            raise UnsupportedError("Function attributes/declaration effects unsupported")
        self.body = next(child for child in self.node.get_children()
                         if child.kind.name == "COMPOUND_STMT")
        self.statements = list(self.body.get_children())
        loops = [node for node in self.statements if node.kind.name == "FOR_STMT"]
        if len(loops) != 1:
            raise UnsupportedError("Exactly one complete counted loop is required")
        self.loop = loops[0]
        self.prefix = self.statements[:self.statements.index(self.loop)]
        self.suffix = self.statements[self.statements.index(self.loop) + 1:]
        self.environment = {name: ("pointer", name, 0, 0) for name in BUFFERS}
        self.declarations = set(BUFFERS) | {"n", "arg_info", "tsvc_observed_scalar"}
        if any(node.type.is_volatile_qualified() for node in self.node.walk_preorder()):
            raise UnsupportedError("Volatile effects unsupported")
        if any(diagnostic.severity >= 3 and diagnostic.location.file
               and diagnostic.location.file.name == "generation.cpp"
               and self.node.extent.start.offset <= diagnostic.location.offset
               <= self.node.extent.end.offset for diagnostic in self.tu.diagnostics):
            raise UnsupportedError("Candidate has parse errors in the target function")

    def text(self, node):
        return self.raw[node.extent.start.offset:node.extent.end.offset].decode()

    def expression(self, node, induction, scale):
        return Expression(self.text(node), self.environment, induction, scale).parse()

    def declaration(self, statement):
        children = _children(statement)
        if statement.kind.name != "DECL_STMT" or len(children) != 1:
            raise UnsupportedError("Only single initialized local declarations supported")
        declaration = children[0]
        values = _children(declaration)
        if (declaration.kind.name != "VAR_DECL" or len(values) != 1
                or declaration.spelling in self.declarations):
            raise UnsupportedError("Uninitialized or shadowed local declaration")
        self.declarations.add(declaration.spelling)
        return declaration, values[0]

    def header(self, vector):
        parts = _children(self.loop)
        if len(parts) != 4:
            raise UnsupportedError("Loop induction must be declared in its header")
        declaration, initial = self.declaration(parts[0])
        variable = declaration.spelling
        if declaration.type.get_canonical().spelling != "int" or self.text(initial) != "0":
            raise UnsupportedError("Loop requires int induction starting at zero")
        condition = _children(parts[1])
        if (parts[1].kind.name != "BINARY_OPERATOR" or _operator(parts[1]) != "<"
                or len(condition) != 2 or _unwrap(condition[0]).spelling != variable):
            raise UnsupportedError("Unsupported loop bound")
        upper = self.text(condition[1]).strip()
        increment = re.sub(r"\s+", "", self.text(parts[2]))
        if increment in {variable + "++", "++" + variable}:
            step = 1
        elif increment == variable + "+=8":
            step = 8
        else:
            raise UnsupportedError("Loop update does not prove complete lane coverage")
        if vector:
            if upper == "n" and step == 8:
                scale = 1
            elif self.environment.get(upper) == ("size_div", 8) and step == 1:
                scale = 8
            else:
                raise UnsupportedError("Vector bound does not cover all n elements exactly")
        else:
            if upper != "n" or step != 1:
                raise UnsupportedError("Source is not a unit-stride pointwise loop")
            scale = 1
        return variable, scale, parts[3]

    def epilogue(self):
        if len(self.suffix) != 2:
            raise UnsupportedError("Observation/return suffix is not complete")
        assignment, returned = self.suffix
        children = _children(assignment)
        if (assignment.kind.name != "BINARY_OPERATOR" or _operator(assignment) != "="
                or len(children) != 2 or _unwrap(children[0]).spelling
                != "tsvc_observed_scalar" or returned.kind.name != "RETURN_STMT"):
            raise UnsupportedError("Unsupported observable epilogue")
        values = [children[1], *_children(returned)]
        if len(values) != 2:
            raise UnsupportedError("Missing returned value")
        return [Expression(self.text(node), {}, "", 1).scalar(
            Expression(self.text(node), {}, "", 1).parse()) for node in values]

    def source_effect(self):
        if self.prefix:
            raise UnsupportedError("Source prefix effects unsupported")
        variable, scale, body = self.header(False)
        statements = _children(body) if body.kind.name == "COMPOUND_STMT" else [body]
        if len(statements) != 1 or statements[0].kind.name != "IF_STMT":
            raise UnsupportedError("Source needs one guarded store")
        branches = _children(statements[0])
        if len(branches) != 2:
            raise UnsupportedError("Else branches require a separate certificate")
        predicate = self.expression(branches[0], variable, scale)
        if predicate[0] not in COMPARISONS.values():
            raise UnsupportedError("Source needs a supported FP predicate")
        branch = branches[1]
        writes = _children(branch) if branch.kind.name == "COMPOUND_STMT" else [branch]
        if len(writes) != 1 or writes[0].kind.name not in {
            "COMPOUND_ASSIGNMENT_OPERATOR", "BINARY_OPERATOR",
        }:
            raise UnsupportedError("Only one source memory update supported")
        lhs, rhs = _children(writes[0])
        target = self.expression(lhs, variable, scale)
        if target[0] != "element" or target[2:] != (1, 0):
            raise UnsupportedError("Source update is not pointwise")
        expression = Expression("", self.environment, variable, scale)
        active = expression.scalar(self.expression(rhs, variable, scale))
        operation = _operator(writes[0])
        if operation == "+=":
            active = ["add", ["load", target[1]], active]
        elif operation != "=":
            raise UnsupportedError("Source assignment unsupported")
        return {"output": target[1], "predicate": predicate, "active": active,
                "inactive": ["load", target[1]]}

    def candidate_effect(self):
        for statement in self.prefix:
            declaration, value = self.declaration(statement)
            dtype = declaration.type.get_canonical()
            if dtype.kind.name == "POINTER" and dtype.spelling == "float *":
                parsed = self.expression(value, "", 1)
                if parsed[0] != "pointer" or parsed[2:] != (0, 0):
                    raise UnsupportedError("Alias must bind an unchanged original object")
            elif dtype.spelling == "int" and re.fullmatch(
                r"n\s*/\s*8", self.text(value).strip()
            ):
                parsed = ("size_div", 8)
            else:
                raise UnsupportedError("Unsupported candidate prefix declaration")
            self.environment[declaration.spelling] = parsed
        variable, scale, body = self.header(True)
        if body.kind.name != "COMPOUND_STMT":
            raise UnsupportedError("Vector body must be a compound statement")
        stores = []
        for statement in _children(body):
            if stores:
                raise UnsupportedError("Statements after vector store unsupported")
            if statement.kind.name == "DECL_STMT":
                declaration, value = self.declaration(statement)
                dtype = declaration.type.get_canonical()
                if dtype.kind.name not in {"VECTOR", "EXTVECTOR", "RECORD"} and (
                    dtype.spelling != "__m256"
                ):
                    raise UnsupportedError("Body only permits FP32 vector temporaries")
                parsed = self.expression(value, variable, scale)
                if parsed[0] not in {"vector", "mask"}:
                    raise UnsupportedError("Temporary type does not match SIMD expression")
                self.environment[declaration.spelling] = parsed
            elif statement.kind.name == "CALL_EXPR":
                text = self.text(statement)
                match = re.fullmatch(r"_mm256_storeu_ps\s*\(([\s\S]*)\)", text)
                if not match:
                    raise UnsupportedError("Only one unaligned vector store supported")
                parser = Expression(match[1], self.environment, variable, scale)
                pointer = parser.expression()
                parser.take(",")
                value = parser.expression()
                if parser.position != len(parser.tokens) or value[0] != "vector":
                    raise UnsupportedError("Unsupported store expression")
                output = parser.address(pointer)
                selected = value[1]
                if selected[0] != "select":
                    raise UnsupportedError("Unsupported final selection")
                stores.append({"output": output, "predicate": selected[1],
                               "active": selected[2], "inactive": selected[3]})
            else:
                raise UnsupportedError("Unknown statement or side effect in vector body")
        if len(stores) != 1:
            raise UnsupportedError("Candidate requires exactly one vector store")
        return stores[0]


def extract_source(source):
    result = {"policy": VERSION, "status": "unsupported", "source_sha256": digest(source),
              "contract_sha256": numerical_contract("strict")["sha256"],
              "formal_proof": False, "scope": "Pinned disjoint TSVC FP32; n%40=0, n<=32000"}
    try:
        harness = harness_contract(source)
        if not harness or harness.get("kind") != "tsvc_context":
            raise UnsupportedError("Pinned TSVC allocation and size contract is required")
        function = Function(source)
        effect = function.source_effect()
        if function.epilogue() != [["fp32", "00000000"], ["fp32", "00000000"]]:
            raise UnsupportedError("Source observation epilogue unsupported")
        result.update(status="supported", effect=effect,
                      reason="Complete guarded pointwise FP32 effect extracted")
    except (ValueError, StopIteration, IndexError, TypeError) as error:
        result["reason"] = str(error)
    return result


def audit_candidate(source, candidate, plan=None):
    result = {**extract_source(source), "candidate_sha256": digest(candidate)}
    if result["status"] != "supported":
        return {**result, "status": "unsupported"}
    try:
        if split_context(source)[0] != split_context(candidate)[0]:
            raise UnsupportedError("Immutable environment changed")
        # Macro-expanded AST and literal spellings must not describe different
        # programs. Full native policy/compilation is still mandatory, and the
        # bounded trace independently excludes preprocessor changes in a kernel.
        kernel = split_context(candidate)[1]
        clean = re.sub(r"//[^\n]*|/\*[\s\S]*?\*/", "", kernel)
        if re.search(r"(?m)^\s*(?:#|%:)", clean):
            return {**result, "status": "rejected",
                    "reason": "Preprocessor directives inside kernel are forbidden"}
        original, changed = Function(source), Function(candidate)
        if original.signature != changed.signature:
            raise UnsupportedError("Signature changed")
        if original.epilogue() != changed.epilogue():
            raise UnsupportedError("Observation or return value changed")
        actual = changed.candidate_effect()
        comparison = compare_effects(result["effect"], actual)
        if plan is not None:
            # The caller checks the plan envelope; compare its declared effect as well.
            if (plan.get("source_sha256") != result["source_sha256"]
                    or plan.get("contract_sha256") != result["contract_sha256"]):
                comparison = {"status": "rejected", "reason": "Plan binding changed"}
            elif plan.get("effect") != result["effect"]:
                comparison = {"status": "unsupported", "reason": "Plan is not verified"}
        return {**result, **comparison, "candidate_effect": actual,
                "lane_width": 8, "native_validation_required": True}
    except (ValueError, StopIteration, IndexError, TypeError) as error:
        return {**result, "status": "unsupported", "reason": str(error)}


def effect_digest(effect):
    return digest(json.dumps(effect, sort_keys=True, separators=(",", ":")))
