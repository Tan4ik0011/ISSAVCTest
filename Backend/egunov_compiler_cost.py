"""Read GCC's chosen loop cost models for Egunov's potential-speedup metric.

Compiler costs are target-specific cost units, not nanoseconds. Width is
normalised to one original scalar iteration. Setup/tail costs remain separate;
the full function/program must still be measured. Unaligned-load instructions
with unknown runtime addresses do not establish N_U or U.
"""
from dataclasses import asdict
import re

from .egunov_metrics import VectorMetrics, compare_vector_metrics


def parse_gcc_cost_models(text: str, *, provenance: str = "GCC vectorizer dump") -> list[dict]:
    records = []
    chunks = re.split(r"(?m)^Analyzing loop at (.+):(\d+)\s*$", text)
    for i in range(1, len(chunks), 3):
        filename, line, body = chunks[i:i+3]
        vf = None
        pending = {}
        successful = {}
        chosen = None
        epilogues = []
        for row in body.splitlines():
            m = re.search(r"vectorization factor = (\d+)", row)
            if m:
                vf = int(m.group(1))
            if "Cost model analysis:" in row:
                pending = {"vector_width": vf}
            m = re.match(r"\s*(Vector inside of loop cost|Vector prologue cost|Vector epilogue cost|Scalar iteration cost|Scalar outside cost|Vector outside cost):\s*(\d+)\s*$", row)
            if m and pending:
                names = {"Vector inside of loop cost":"vector_inside", "Vector prologue cost":"vector_prologue",
                         "Vector epilogue cost":"vector_epilogue", "Scalar iteration cost":"scalar_iteration",
                         "Scalar outside cost":"scalar_outside", "Vector outside cost":"vector_outside"}
                pending[names[m.group(1)]] = int(m.group(2))
            m = re.search(r"Analysis succeeded with vector mode (\w+)", row)
            if m and pending:
                successful[m.group(1)] = dict(pending)
            m = re.search(r"Choosing (epilogue )?vector mode (\w+)", row)
            if m:
                model = successful.get(m.group(2))
                if model is not None:
                    model = {**model,"mode":m.group(2)}
                    if m.group(1):
                        epilogues.append(model)
                    else:
                        chosen = model
        # A rejected cost analysis is not a vectorized loop. Do not cherry-pick
        # the cheapest unsuccessful vector mode or the scalar tail's model.
        applied = bool(re.search(r"(?:optimized: loop vectorized using|note:\s+LOOP VECTORIZED)", body))
        if not chosen or not applied or not chosen.get("vector_width") or "scalar_iteration" not in chosen or "vector_inside" not in chosen:
            continue
        metrics = VectorMetrics(scalar_cost=chosen["scalar_iteration"],
                                vector_cost=chosen["vector_inside"] / chosen["vector_width"],
                                evidence="compiler_cost_model", scope="normalised_scalar_iteration",
                                provenance=provenance)
        records.append({"file":filename,"line":int(line),"model":chosen,"epilogue_models":epilogues,
                        "metrics":metrics.to_dict(), "alignment_evidence":"runtime_addresses_unknown",
                        "vectorization_applied":True,"measured_speedup":None})
    return records


def match_cost_to_loop(models: list[dict], loop: dict, all_loops: list[dict]) -> dict | None:
    """Reject ambiguous coordinates; inlining/header reports aren't this source."""
    source = loop.get("source")
    matches = []
    for model in models:
        if source is not None and model["file"] != source:
            continue
        if not loop["line"] <= model["line"] <= loop["end_line"]:
            continue
        owners = [l for l in all_loops if l["line"] <= model["line"] <= l["end_line"] and not l["nested"]]
        if len(owners) == 1 and owners[0]["start"] == loop["start"]:
            matches.append(model)
    return matches[0] if len(matches) == 1 else None


def compare_compiler_costs(before: dict | None, after: dict | None) -> dict:
    if before is None or after is None:
        return {"decision":"insufficient_metric_evidence","GS":None,"RU":None,
                "reason":"both chosen compiler cost models required"}
    def metric(model):
        allowed = {"scalar_cost","vector_cost","unaligned_accesses","total_vector_accesses","evidence","scope","provenance"}
        return VectorMetrics(**{k:v for k,v in model["metrics"].items() if k in allowed})
    change = compare_vector_metrics(metric(before), metric(after))
    return {**asdict(change), "GS":change.potential_speedup_gain, "RU":change.unaligned_fraction_reduction,
            "setup_cost_before":before["model"].get("vector_outside"),
            "setup_cost_after":after["model"].get("vector_outside"),
            "time_prediction":False}
