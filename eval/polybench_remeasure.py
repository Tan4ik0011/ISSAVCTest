"""Fresh long-duration timing protocol for the two unchanged PolyBench candidates."""

import argparse
import shutil
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.benchmark_stats import strict_benchmark_decision, summarize_paired_timings
from eval import polybench_matrix_trial as base


def run(corpus, previous, output):
    if output.exists():
        raise ValueError("Fresh output required; no automatic repeat")
    output.mkdir(parents=True)
    shutil.copytree(previous / "utilities", output / "utilities")
    write_json(
        output / "protocol.json",
        {
            "cases": ["2mm", "3mm"],
            "correctness_dataset": "MEDIUM",
            "timing_dataset": "LARGE",
            "samples": 15,
            "phases": 2,
            "flags": list(base.FLAGS),
            "harness_sha256": base.sha(__file__),
            "previous_harness_sha256": base.sha(base.__file__),
            "max_cv": 0.10,
            "min_speedup": 1.0,
            "model_calls": 0,
            "note": "Same source/candidate bytes; larger datasets, new protocol",
        },
    )
    rows = []
    for case in ("2mm", "3mm"):
        folder = output / case
        folder.mkdir()
        upstream = base.discover(corpus, case)
        sources = {}
        for label in ("original", "candidate"):
            path = folder / (label + ".c")
            shutil.copyfile(previous / case / (label + ".c"), path)
            sources[label] = path
        row = {
            "case": case,
            "source_hashes": {k: base.sha(v) for k, v in sources.items()},
            "compilers": [],
        }
        for compiler in ("gcc", "clang"):
            work = folder / compiler
            work.mkdir()
            current = {"compiler": compiler}
            row["compilers"].append(current)
            print(case, compiler, "correctness MEDIUM", flush=True)
            dumps = []
            for label, source in sources.items():
                binary = work / ("check-" + label)
                base.compile_source(
                    compiler,
                    source,
                    binary,
                    corpus,
                    upstream.parent,
                    work,
                    "check-" + label,
                    "MEDIUM",
                    dump=True,
                )
                dumps.append(
                    base.process([str(binary)], work / ("check-" + label + ".json")).stderr
                )
            current["correctness"] = base.compare_outputs(*dumps)
            if not current["correctness"]["passed"]:
                continue
            binaries = {}
            for label, source in sources.items():
                binary = work / ("time-" + label)
                base.compile_source(
                    compiler,
                    source,
                    binary,
                    corpus,
                    upstream.parent,
                    work,
                    "time-" + label,
                    "LARGE",
                    timing=True,
                )
                binaries[label] = binary
                base.timing(binary, work, "warm-" + label)
            current["timings"] = []
            for phase in (0, 1):
                values = {"original": [], "candidate": []}
                for i in range(15):
                    order = (
                        ("original", "candidate")
                        if (i + phase) % 2 == 0
                        else ("candidate", "original")
                    )
                    for label in order:
                        values[label].append(
                            base.timing(binaries[label], work, f"p{phase}-{i}-{label}")
                        )
                stats = summarize_paired_timings(values["original"], values["candidate"])
                current["timings"].append({"phase": phase, **stats})
                write_json(folder / "progress.json", row)
                print(
                    case, compiler, phase, stats["speedup"], stats["speedup_cv"], flush=True
                )
        row["decisions"] = []
        for phase in (0, 1):
            results = [
                dict(
                    c["timings"][phase],
                    config="GCC -O3" if c["compiler"] == "gcc" else "Clang -O3",
                    valid=True,
                )
                for c in row["compilers"]
                if len(c.get("timings", [])) == 2
            ]
            row["decisions"].append(
                strict_benchmark_decision(
                    {
                        "success": True,
                        "validation_passed": all(
                            c["correctness"]["passed"] for c in row["compilers"]
                        ),
                        "results": results,
                    },
                    min_speedup=1.0,
                )
            )
        write_json(folder / "result.json", row)
        rows.append(row)
        write_json(output / "summary.json", {"cases": rows})
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.root, args.previous, args.output)
