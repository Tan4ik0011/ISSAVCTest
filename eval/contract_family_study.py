"""Offline preregistration and SHA-bound evaluation; never launches a workload."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from Backend.benchmark_stats import strict_benchmark_decision
from Backend.generated_tsvc import TIMING_PROTOCOL
from Backend.numerical_contract import contract

PROTOCOL = "contract-family-allocation-v42"
SCHEDULERS = ("balanced", "public_ucb", "public_cost_ucb")
MODES = ("strict", "tolerance")


def sha(value):
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()


def _hash(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def build_plan(
    catalog,
    carried_requests,
    implementation_sha256,
    *,
    seed=421,
    minimum_arm_budget=10,
    action_counts=None,
    reserved_requests=None,
):
    """Two paired arms per function, blocked mode/control, preserving lifetime100."""
    if not _hash(implementation_sha256):
        raise ValueError("A frozen implementation SHA256 is required")
    if type(seed) is not int or not 0 <= seed <= 2147483647:
        raise ValueError("Invalid preregistered seed")
    if type(minimum_arm_budget) is not int or not 1 <= minimum_arm_budget <= 50:
        raise ValueError("Invalid minimum arm budget")
    cases = catalog["cases"]
    if len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Duplicate source unit")
    contracts = {mode: contract(mode) for mode in MODES}
    assignments = {}
    strata = {}
    for case in cases:
        strata.setdefault(case.get("compiler_stratum", "unknown"), []).append(case)
    for stratum in strata.values():
        ordered = sorted(stratum, key=lambda case: sha([seed, case["id"]]))
        for index, case in enumerate(ordered):
            assignments[case["id"]] = (MODES[index % 2], SCHEDULERS[(index // 2) % 2])
    action_counts = action_counts or {}
    reserved_requests = reserved_requests or {}
    units, excluded, allocations = [], [], []
    for case in sorted(cases, key=lambda item: item["id"]):
        identifier, source_hash = case["id"], case["source_sha256"]
        if not _hash(source_hash):
            raise ValueError("Missing source SHA256")
        carried = carried_requests.get(identifier)
        if type(carried) is not int or not 0 <= carried <= 100:
            excluded.append({"case": identifier, "reason": "unknown_lifetime_budget"})
            continue
        reserved = reserved_requests.get(identifier)
        if type(reserved) is not int or not 0 <= reserved <= 100 - carried:
            excluded.append({"case": identifier, "reason": "unknown_pending_reservations"})
            continue
        remaining = 100 - carried - reserved
        mode, comparator = assignments[identifier]
        action_count = (action_counts.get(identifier) or {}).get(mode)
        if type(action_count) is not int or action_count < 2 or action_count % 2:
            excluded.append({"case": identifier, "reason": "unknown_action_space"})
            continue
        per_arm = remaining // 2
        # Every source-family/route can need one public native repair before coverage.
        # Reserve four post-coverage requests so the scheduler comparison is active.
        required = max(minimum_arm_budget, 2 * action_count + 4)
        if per_arm < required:
            excluded.append(
                {
                    "case": identifier,
                    "reason": "insufficient_equal_budget",
                    "carried_requests": carried,
                    "remaining_requests": remaining,
                    "required_arm_requests": required,
                    "action_count": action_count,
                }
            )
            continue
        allocation = {
            "case": identifier,
            "carried_requests": carried,
            "per_arm_requests": per_arm,
            "reserved_requests": per_arm * 2,
            "unallocated_requests": remaining - per_arm * 2,
            "lifetime_limit": 100,
            "previous_reserved_requests": reserved,
            "mode": mode,
            "comparator": comparator,
            "action_count": action_count,
            "post_coverage_requests_minimum": per_arm - 2 * action_count,
        }
        allocations.append(allocation)
        for scheduler in (comparator, "public_cost_ucb"):
            units.append(
                {
                    "unit_id": f"{identifier}:{mode}:{scheduler}",
                    "case": identifier,
                    "source_sha256": source_hash,
                    "groups": case.get("groups", []),
                    "compiler_stratum": case.get("compiler_stratum", "unknown"),
                    "mode": mode,
                    "scheduler": scheduler,
                    "request_budget": per_arm,
                    "numerical_contract_sha256": contracts[mode]["sha256"],
                    "session_options": {
                        "max_attempts": per_arm,
                        "success_objective": "confirmed_acceleration",
                        "verification_profile": "tsvc151_v1",
                        "numerical_mode": mode,
                        "generation_strategy": "adaptive_hybrid",
                        "search_policy": "contract_family_routes_v1",
                        "family_scheduler": scheduler,
                        "evidence_profile": "adaptive_trusted_metrics_counterexample",
                        "study_seed": seed,
                    },
                }
            )
    # Randomized deterministic interleaving reduces persistent compiler/thermal order bias.
    units.sort(key=lambda unit: sha([seed, unit["unit_id"]]))
    plan = {
        "protocol": PROTOCOL,
        "status": "preregistered_not_run",
        "implementation_sha256": implementation_sha256,
        "catalog_sha256": sha(catalog),
        "budget_snapshot_sha256": sha(carried_requests),
        "seed": seed,
        "catalog_coverage": len(cases),
        "eligible_functions": len(allocations),
        "minimum_arm_budget": minimum_arm_budget,
        "action_counts_sha256": sha(action_counts),
        "reservations_sha256": sha(reserved_requests),
        "allocations": allocations,
        "excluded_functions": excluded,
        "numerical_contracts": contracts,
        "units": units,
        "endpoint": "closed numeric + SHA-bound structural acceptance + substantive SIMD + "
        "original-storage GCC and Clang gain in independent discovery and confirmation",
        "analysis": {
            "primary": "paired success difference per mode: "
            "public_cost_ucb versus balanced",
            "secondary": "public_cost_ucb versus public_ucb; duplicate rate, "
            "requests, tokens and public seconds",
            "denominator": "all eligible functions in the assigned comparator+mode block, "
            "including failures and exhausted arms; no absent-arm imputation",
            "interval": "paired bootstrap by function; "
            "intersecting groups never treated as independent units",
            "multiplicity": "two primary mode contrasts: Holm correction; "
            "remaining contrasts exploratory",
        },
        "scope": "Each function has one blocked numerical mode and two schedulers. "
        "This estimates scheduler effects within mode, "
        "not a causal strict/tolerance contrast. "
        "A plan is not a run. "
        "Do not reuse historical candidates as new-arm successes. "
        "No budget reset; native A/A calibration consumes no model requests. "
        "Existing qualification/review/confirmation machinery is still required.",
    }
    return {**plan, "plan_sha256": sha(plan)}


def evaluate_record(unit, record, implementation_sha256):
    """Check investigator assertions; receipt authentication remains external."""
    expected = {
        "unit_id": unit["unit_id"],
        "source_sha256": unit["source_sha256"],
        "numerical_contract_sha256": unit["numerical_contract_sha256"],
        "implementation_sha256": implementation_sha256,
    }
    if any(record.get(key) != value for key, value in expected.items()):
        return False, "provenance_mismatch"
    used = record.get("requests_used")
    if type(used) is not int or not 1 <= used <= unit["request_budget"]:
        return False, "invalid_request_accounting"
    candidate = record.get("candidate_sha256")
    if not _hash(candidate):
        return False, "candidate_not_bound"
    generation = record.get("generation_receipt") or {}
    if (
        not isinstance(generation, dict)
        or generation.get("unit_id") != unit["unit_id"]
        or generation.get("candidate_sha256") != candidate
        or generation.get("implementation_sha256") != implementation_sha256
        or not _hash(generation.get("prompt_sha256"))
        or not _hash(generation.get("response_sha256"))
        or not re.fullmatch(r"[0-9a-f]{32}", str(generation.get("session_id", "")))
        or generation.get("scheduler") != unit["scheduler"]
        or type(generation.get("attempt_number")) is not int
        or not 1 <= generation["attempt_number"] <= used
    ):
        return False, "new_request_receipt_missing"
    binding = {key: expected[key] for key in ("source_sha256", "numerical_contract_sha256")}
    binding["candidate_sha256"] = candidate
    qualification = record.get("qualification") or {}
    if (
        not isinstance(qualification, dict)
        or qualification.get("passed") is not True
        or qualification.get("code_review") != "accepted"
        or qualification.get("unique_scenarios") != 256
        or qualification.get("configurations") != 4
        or any(qualification.get(key) != value for key, value in binding.items())
    ):
        return False, "qualification_incomplete"
    if record.get("substantive_used_simd") is not True:
        return False, "substantive_simd_not_established"
    for phase in ("discovery", "confirmation"):
        report = record.get(phase) or {}
        if not isinstance(report, dict) or any(
            report.get(key) != value for key, value in binding.items()
        ):
            return False, "measurement_not_bound"
        protocol = report.get("measurement_protocol")
        if not isinstance(protocol, dict):
            return False, "frozen_measurement_mismatch"
        if protocol.get("benchmark_storage") != "original_global_arrays":
            return False, "storage_mismatch"
        numeric = contract(unit["mode"])
        expected_flags = (
            "reference_flags",
            "candidate_flags",
            "speed_baseline_flags",
            "checker_flags",
        )
        if (
            any(protocol.get(key) != numeric[key] for key in expected_flags)
            or protocol.get("timing_protocol") != TIMING_PROTOCOL
            or protocol.get("initial_sample_count") != 15
            or protocol.get("adaptive_max_sample_count") != 31
            or protocol.get("adaptive_cv_trigger") != 0.10
            or protocol.get("adaptive_rule")
            != "robust_ratio_cv_above_trigger_or_median_in_closed_0.95_1.05"
            or protocol.get("restore_outside_timer") is not True
        ):
            return False, "frozen_measurement_mismatch"
        passed, reason = strict_benchmark_decision(
            report, min_speedup=1.0, max_cv=0.10, min_samples=15
        )
        if not passed:
            return False, phase + ":" + reason
        receipt = report.get("execution_receipt") or {}
        if (
            not isinstance(receipt, dict)
            or not receipt.get("job_id")
            or receipt.get("implementation_sha256") != implementation_sha256
            or receipt.get("results_sha256") != sha(report["results"])
            or receipt.get("protocol_sha256") != sha(protocol)
        ):
            return False, "execution_receipt_missing"
    if record["discovery"].get("series_id") == record["confirmation"].get(
        "series_id"
    ) or not all(record[phase].get("series_id") for phase in ("discovery", "confirmation")):
        return False, "independent_confirmation_missing"
    if record["discovery"]["execution_receipt"]["job_id"] == record["confirmation"][
        "execution_receipt"
    ]["job_id"] or sha(record["discovery"]["results"]) == sha(
        record["confirmation"]["results"]
    ):
        return False, "relabelled_measurement"
    return True, "confirmed_original_storage_gain"


def summarize(plan, records):
    """Missing arms remain incomplete, never positive; historical records do not count."""
    if (
        sha({key: value for key, value in plan.items() if key != "plan_sha256"})
        != plan["plan_sha256"]
    ):
        raise ValueError("Plan changed after preregistration")
    by_id = {}
    for record in records:
        key = record["unit_id"]
        if key in by_id:
            raise ValueError("Duplicate outcome unit")
        by_id[key] = record
    units = {unit["unit_id"]: unit for unit in plan["units"]}
    if set(by_id) - set(units):
        raise ValueError("Unplanned outcome unit")
    rows, reasons = [], Counter()
    for key, unit in units.items():
        record = by_id.get(key)
        successful, reason = (
            evaluate_record(unit, record, plan["implementation_sha256"])
            if record
            else (False, "not_run")
        )
        reasons[reason] += 1
        rows.append({"unit_id": key, "success": successful, "reason": reason})
    return {
        "protocol": PROTOCOL,
        "plan_sha256": plan["plan_sha256"],
        "implementation_sha256": plan["implementation_sha256"],
        "outcomes_sha256": sha(records),
        "planned_units": len(units),
        "received_units": len(by_id),
        "asserted_eligible_successes": sum(row["success"] for row in rows),
        "reasons": dict(reasons),
        "units": rows,
        "scope": "Asserted investigator inventory; receipt authentication is external. "
        "SHA and declared independent series are checked, not durable job provenance. "
        "Paired statistical inference requires "
        "closed arms and the preregistered analysis.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=Path("eval/tsvc151/catalog.json"))
    parser.add_argument(
        "--budgets",
        type=Path,
        required=True,
        help="JSON mapping case IDs to actual total lifetime requests",
    )
    parser.add_argument("--implementation-sha256", required=True)
    parser.add_argument(
        "--reservations",
        type=Path,
        required=True,
        help="JSON mapping of already reserved unused control requests",
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    catalog = json.loads(args.catalog.read_text(encoding="utf-8"))
    from Backend.transformation_hints import transformation_families

    root = Path(__file__).resolve().parents[1]
    action_counts = {}
    for case in catalog["cases"]:
        source = (root / case["source"]).read_text(encoding="utf-8")
        if hashlib.sha256(source.encode()).hexdigest() != case["source_sha256"]:
            raise ValueError("Source changed before preregistration")
        action_counts[case["id"]] = {
            mode: 2 * len(transformation_families(source, contract(mode))) for mode in MODES
        }
    plan = build_plan(
        catalog,
        json.loads(args.budgets.read_text(encoding="utf-8")),
        args.implementation_sha256,
        action_counts=action_counts,
        reserved_requests=json.loads(args.reservations.read_text(encoding="utf-8")),
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "status": plan["status"],
                "eligible": plan["eligible_functions"],
                "units": len(plan["units"]),
                "plan_sha256": plan["plan_sha256"],
            }
        )
    )


if __name__ == "__main__":
    main()
