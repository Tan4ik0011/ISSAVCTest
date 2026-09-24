import json
from pathlib import Path

from Backend.analyzer import setup_clang
from Backend.ast.extractor import LoopIRExtractor

root = Path("/app/examples/polybench")
paths = [
    line.removeprefix("./").strip()
    for line in (root / "utilities/benchmark_list").read_text().splitlines()
    if line.strip()
]
setup_clang()
rows = []
for relative in paths:
    loop_ir = LoopIRExtractor(root / relative).extract()
    functions = len(loop_ir.functions) if loop_ir else 0
    loops = (
        sum(len(function.loop_map) for function in loop_ir.functions.values())
        if loop_ir else 0
    )
    kernel_functions = (
        [
            function for name, function in loop_ir.functions.items()
            if name.startswith("kernel_")
        ]
        if loop_ir else []
    )
    kernel_loops = sum(len(function.loop_map) for function in kernel_functions)
    rows.append({
        "file": relative,
        "functions": functions,
        "loops": loops,
        "kernel_functions": len(kernel_functions),
        "kernel_loops": kernel_loops,
    })
print(json.dumps({
    "kernel_count": len(rows),
    "function_count": sum(row["functions"] for row in rows),
    "loop_count": sum(row["loops"] for row in rows),
    "kernel_function_count": sum(row["kernel_functions"] for row in rows),
    "kernel_loop_count": sum(row["kernel_loops"] for row in rows),
    "files": rows,
}, indent=2))
