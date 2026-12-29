"""Audit the frozen family17 search and replay fixed candidate-check caps."""

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from fractions import Fraction
from math import comb
from pathlib import Path

VERSION = "family17-bounded-search-v1"
LEGACY_PROVIDER = "eval.tsvc151.matrix_schedule_search_v3"
COMPILERS = ("GCC", "Clang")
OUTCOMES = ("correct", "timing_confirmed", "substantive_simd", "accepted")


def _read_ledger(path, protocol):
    canonical = json.dumps(
        protocol, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    protocol_sha = hashlib.sha256(canonical).hexdigest()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        bindings = [
            json.loads(value) for (value,) in db.execute("SELECT value FROM identity")
        ]
        query = "SELECT stage, status, response, seconds FROM calls"
        entries = db.execute(query).fetchall()
    if (
        len(bindings) != 1
        or bindings[0]["binding"] != protocol_sha
        or bindings[0]["limit"] != protocol["native_operations_cap"]
    ):
        raise ValueError("ledger identity does not match the frozen protocol")
    calls = {}
    for stage, status, response, seconds in entries:
        if stage in calls or status != "success" or response is None or seconds is None:
            raise ValueError(f"ledger contains an unfinished or repeated stage {stage}")
        calls[stage] = (json.loads(response), seconds)
    return protocol_sha, calls


def _candidate(case, source, index, proposal, row, early_entry, full_entry):
    early, early_seconds = early_entry
    full, full_seconds = full_entry
    sha = row["candidate_sha256"]
    if (
        row["metadata"] != proposal["metadata"]
        or proposal["metadata"]["source_sha256"] != source
        or row["novelty"]["status"] != "new"
        or row["novelty"]["source_sha256"] != source
        or early != row["early"]
        or full != row["full"]
        or early["source_sha256"] != source
        or early["candidate_sha256"] != sha
        or full["binding"]["source_sha256"] != source
        or full["binding"]["candidate_sha256"] != sha
        or early["status"] != "no_counterexample"
        or early["executed"] is not True
        or full["mode"] != "strict"
        or full["native_status"] != "finished"
    ):
        raise ValueError(f"archive proposal or ledger result mismatch for {case}/{index}")
    speed = full["speed"]
    correct = full["public_passed"] is True and full["closed_passed"] is True
    phase_passed = all(speed[p]["passed"] is True for p in ("phase0", "phase1"))
    if speed["status"] not in ("confirmed", "not_confirmed") or (
        (speed["status"] == "confirmed") != phase_passed
    ):
        raise ValueError(f"archive timing outcome mismatch for {case}/{index}")
    emission = full["emission"]
    delta = {
        compiler: emission["candidate"][compiler] - emission["source"][compiler]
        for compiler in COMPILERS
    }
    return {
        "frozen_rank": index + 1,
        "proposal_id": proposal["proposal_id"],
        "provider": proposal["provider"],
        "metadata": proposal["metadata"],
        "candidate_sha256": sha,
        "early_status": early["status"],
        "full_status": full["status"],
        "correct": correct,
        "timing_confirmed": correct and phase_passed,
        "substantive_simd": full["substantive_simd"] is True,
        "accepted": full["accepted"] is True,
        "timing_gate": speed,
        "timings": full["timings"],
        "emission": emission,
        "packed_delta": delta,
        "recorded_candidate_seconds": early_seconds + full_seconds,
    }


def _collect(protocol, summary, calls):
    rows = {}
    for row in summary["cases"]:
        key = row["case"], row["proposal_id"]
        if key in rows:
            raise ValueError(f"archive has duplicate result {key}")
        rows[key] = row

    cases = {}
    description_seconds = 0.0
    for frozen in protocol["cases"]:
        case = frozen["case"]
        source = frozen["source_sha256"]
        proposals = frozen["proposals"]
        if case in cases or not 1 <= len(proposals) <= 3:
            raise ValueError(f"archive has invalid frozen case {case}")
        if [p["provider"] == LEGACY_PROVIDER for p in proposals] != (
            [True] + [False] * (len(proposals) - 1)
        ):
            raise ValueError(f"archive lacks the unique first legacy proposal for {case}")

        try:
            _, seconds = calls.pop(f"{case}:description")
            description_seconds += seconds
            cases[case] = [
                _candidate(
                    case,
                    source,
                    index,
                    proposal,
                    rows.pop((case, proposal["proposal_id"])),
                    calls.pop(f"{case}:early-{index}"),
                    calls.pop(f"{case}:full-{index}"),
                )
                for index, proposal in enumerate(proposals)
            ]
        except KeyError as error:
            raise ValueError(f"archive is incomplete for {case} at {error}") from error
        if len({c["candidate_sha256"] for c in cases[case]}) != len(proposals):
            raise ValueError(f"archive has repeated candidate code for {case}")
    if not cases or rows or calls:
        raise ValueError("archive has extra results or lacks frozen cases")
    return cases, description_seconds


def _totals(cases, description_seconds):
    candidates = [candidate for group in cases.values() for candidate in group]
    candidate_seconds = sum(c["recorded_candidate_seconds"] for c in candidates)
    total = {
        "candidate_checks": len(candidates),
        "native_operations_including_descriptions": len(cases) + 2 * len(candidates),
        "recorded_selected_operations_seconds": round(
            candidate_seconds + description_seconds, 3
        ),
    }
    for outcome in OUTCOMES:
        total[f"{outcome}_candidates"] = sum(c[outcome] for c in candidates)
        total[f"{outcome}_cases"] = [
            case for case, group in cases.items() if any(c[outcome] for c in group)
        ]
    return total


def _random_hit_probability(candidates, cap):
    count = len(candidates)
    misses = sum(not c["timing_confirmed"] for c in candidates)
    draws = min(cap, count)
    return 1 - Fraction(comb(misses, draws), comb(count, draws))


def _packed_gain_gate(cases):
    counts = dict.fromkeys(("tp", "fp", "fn", "tn"), 0)
    for candidates in cases.values():
        for candidate in candidates:
            gain = all(delta > 0 for delta in candidate["packed_delta"].values())
            confirmed = candidate["timing_confirmed"]
            label = {
                (True, True): "tp",
                (True, False): "fp",
                (False, True): "fn",
                (False, False): "tn",
            }[gain, confirmed]
            counts[label] += 1
    return counts


def audit(archive: Path) -> dict:
    """Read a complete archive and require summary, frozen order and ledger parity."""
    protocol = json.loads((archive / "protocol.json").read_text(encoding="utf-8"))
    summary = json.loads((archive / "summary.json").read_text(encoding="utf-8"))
    if (
        protocol["version"] != VERSION
        or protocol["mode"] != "strict"
        or protocol["model_calls"] != 0
        or summary["model_calls"] != 0
    ):
        raise ValueError("archive uses an unexpected protocol, mode or model workload")
    protocol_sha, calls = _read_ledger(archive / "native.sqlite3", protocol)
    n_operations = len(calls)
    if n_operations != protocol["native_operations_cap"]:
        raise ValueError("ledger lacks the full set of frozen native operations")
    cases, description_seconds = _collect(protocol, summary, calls)

    packed_order = {
        case: sorted(group, key=lambda c: -sum(c["packed_delta"].values()))
        for case, group in cases.items()
    }
    caps = []
    for cap in (1, 2, 3):
        expected = sum(_random_hit_probability(group, cap) for group in cases.values())
        caps.append(
            {
                "cap_per_case": cap,
                "frozen": _totals(
                    {case: group[:cap] for case, group in cases.items()},
                    description_seconds,
                ),
                "packed_delta_order": _totals(
                    {case: group[:cap] for case, group in packed_order.items()},
                    description_seconds,
                ),
                "expected_random_timing_cases_exact": str(expected),
            }
        )
    return {
        "scope": "Retrospective replay of the complete frozen search archive.",
        "protocol_sha256": protocol_sha,
        "case_count": len(cases),
        "case_count_with_alternatives": sum(len(group) > 1 for group in cases.values()),
        "archive_native_operations": n_operations,
        "candidate_check_unit": "One early probe and one full check in this archive.",
        "recorded_cost_scope": (
            "Recorded seconds sum selected historical ledger operations, including the "
            "description per case. Search setup and proxy ranking costs are unavailable."
        ),
        "packed_proxy_scope": (
            "Retrospective proxy from raw archived emission counts. Rank by summed GCC "
            "and Clang count deltas with ties in frozen order. "
            "Separate compile-only extraction cost was not recorded."
        ),
        "legacy_only": caps[0]["frozen"],
        "all_frozen": _totals(cases, description_seconds),
        "caps": caps,
        "packed_gain_gate": _packed_gain_gate(cases),
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Frozen family17 archive directory")
    args = parser.parse_args()
    try:
        result = audit(args.archive)
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
