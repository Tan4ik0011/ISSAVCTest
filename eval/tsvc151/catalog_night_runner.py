"""Background entry point with a read-only final report, including on failure."""

import argparse
import json
import sqlite3
from pathlib import Path

from Backend.atomic_json import write_json
from eval.tsvc151 import catalog_night as night


def report(output):
    rows = []
    for task in night.read(output / "catalog-night.json")["tasks"]:
        folder = output / task["directory"]
        state = night.read(folder / "state.json")
        results = [night.read(p) for p in folder.glob("turn-[0-9][0-9][0-9].json")]
        full = [r["full"] for r in results if isinstance(r.get("full"), dict)]
        correct = [r for r in full if r.get("public_passed") and r.get("closed_passed")]
        calls = []
        db = folder / "calls.sqlite3"
        if db.is_file():
            with sqlite3.connect(
                db.resolve().as_uri() + "?mode=ro", uri=True
            ) as connection:
                calls = [
                    (status, json.loads(raw) if raw else {})
                    for status, raw in connection.execute(
                        "SELECT status,response FROM calls"
                    )
                ]
        rows.append(
            {
                "case": task["case"],
                "state": state,
                "calls": len(calls),
                "tokens": sum(r.get("usage", {}).get("total_tokens", 0) for _, r in calls),
                "unknown_calls": sum(s != "success" for s, _ in calls),
                "full_correct": bool(correct),
                "useful_simd": any(r.get("substantive_simd") for r in correct),
                "stable_speed": any(
                    r.get("speed", {}).get("status") == "confirmed" for r in correct
                ),
                "accepted": any(r.get("accepted") for r in correct),
            }
        )
    result = {
        "state": night.read(output / "state.json"),
        "cases": rows,
        "calls": sum(r["calls"] for r in rows),
        "known_tokens": sum(r["tokens"] for r in rows),
        "unknown_calls": sum(r["unknown_calls"] for r in rows),
        "correct_functions": sum(r["full_correct"] for r in rows),
        "useful_simd_functions": sum(r["useful_simd"] for r in rows),
        "stable_speed_functions": sum(r["stable_speed"] for r in rows),
        "accepted_functions": sum(r["accepted"] for r in rows),
    }
    write_json(output / "report.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    folder = args.output.resolve()
    try:
        night.run(folder)
    finally:
        report(folder)
