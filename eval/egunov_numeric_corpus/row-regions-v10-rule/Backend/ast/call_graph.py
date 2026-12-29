"""Call graph analysis for interprocedural HPC analysis.

Builds a call graph from parsed LoopIR/FunctionIR, detects HPC-specific
calling patterns (driver/kernel, stencil wrapper), and generates facts
for the inference engine.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .ir import FunctionIR, LoopIR


@dataclass(slots=True)
class CallGraphNode:
    """One function in the call graph."""
    name: str
    # Functions this function calls (callees)
    calls: set[str] = field(default_factory=set)
    # Functions that call this function (callers)
    called_by: set[str] = field(default_factory=set)
    # Whether this function has a loop nest (is a compute kernel)
    has_loops: bool = False
    # Whether this function takes pointer parameters (works with arrays)
    has_pointer_params: bool = False
    # Source line of the function definition
    line: int = 0


@dataclass(slots=True)
class CallGraph:
    """Complete call graph for a translation unit."""
    nodes: dict[str, CallGraphNode] = field(default_factory=dict)

    def get_node(self, name: str) -> CallGraphNode | None:
        return self.nodes.get(name)

    @property
    def entry_points(self) -> list[CallGraphNode]:
        """Functions that are called by nothing (potential top-level APIs)."""
        return [n for n in self.nodes.values() if not n.called_by]

    @property
    def leaf_kernels(self) -> list[CallGraphNode]:
        """Functions that call nothing but have loops (compute kernels)."""
        return [
            n for n in self.nodes.values()
            if not n.calls and n.has_loops
        ]

    def detect_driver_kernel_pattern(self) -> list[tuple[str, str]]:
        """Detect driver→kernel calling patterns.

        A 'driver' calls at least one 'kernel' that has loops.
        Returns list of (driver_name, kernel_name) pairs.
        """
        pairs: list[tuple[str, str]] = []
        for driver_name, driver in self.nodes.items():
            for callee in driver.calls:
                callee_node = self.nodes.get(callee)
                if callee_node and callee_node.has_loops:
                    pairs.append((driver_name, callee))
        return pairs


# ── Build call graph from LoopIR ────────────────────────────────────────


def build_call_graph(loop_ir: LoopIR) -> CallGraph:
    """Build a call graph from parsed LoopIR.

    Scans each function's source text for calls to other known functions.
    """
    graph = CallGraph()

    if loop_ir is None:
        return graph

    # Collect all known function names and their signatures
    known_funcs: dict[str, FunctionIR] = {}
    for fname, func_ir in loop_ir.functions.items():
        sig = func_ir.signature
        name = sig.name
        known_funcs[name] = func_ir
        node = CallGraphNode(
            name=name,
            has_loops=len(func_ir.loops) > 0,
            has_pointer_params=len(sig.pointers) > 0,
            line=sig.line if hasattr(sig, 'line') else 0,
        )
        graph.nodes[name] = node

    # Resolve calls within each function
    for fname, func_ir in loop_ir.functions.items():
        source = func_ir.source_text or loop_ir.source_text or ""
        node = graph.nodes.get(fname)
        if node is None:
            continue

        # Find calls to known functions (excluding self)
        for callee_name in known_funcs:
            if callee_name == fname:
                continue
            # Match as a word boundary — call like foo(...)
            pattern = r'\b' + re.escape(callee_name) + r'\s*\('
            if re.search(pattern, source):
                node.calls.add(callee_name)
                callee_node = graph.nodes.get(callee_name)
                if callee_node:
                    callee_node.called_by.add(fname)

    return graph


def call_graph_to_facts(
    graph: CallGraph,
) -> list[dict[str, Any]]:
    """Generate facts for the inference engine from a call graph.

    Returns a list of fact dicts with keys: fact, attributes, confidence, source.
    """
    facts: list[dict[str, Any]] = []
    seen_patterns: set[tuple[str, str]] = set()

    # Driver→kernel patterns
    for driver, kernel in graph.detect_driver_kernel_pattern():
        pair_key = (driver, kernel)
        if pair_key in seen_patterns:
            continue
        seen_patterns.add(pair_key)
        facts.append({
            "fact": "driver_kernel_pattern",
            "attributes": {
                "driver": driver,
                "kernel": kernel,
            },
            "confidence": 0.9,
            "source": "call_graph",
        })

    # Leaf kernels (compute kernels that call nothing)
    for kernel in graph.leaf_kernels:
        facts.append({
            "fact": "leaf_kernel",
            "attributes": {
                "function": kernel.name,
                "has_loops": kernel.has_loops,
                "has_pointers": kernel.has_pointer_params,
            },
            "confidence": 0.85,
            "source": "call_graph",
        })

    # Entry points
    for entry in graph.entry_points:
        facts.append({
            "fact": "entry_point",
            "attributes": {
                "function": entry.name,
                "callees": sorted(entry.calls),
            },
            "confidence": 0.8,
            "source": "call_graph",
        })

    return facts
