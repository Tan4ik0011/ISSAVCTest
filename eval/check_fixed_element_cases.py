"""Run the twenty-case fixed-element corpus through AST discovery and the API."""

from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.request
from pathlib import Path

from Backend.checked_transformations import discover_fixed_element_plans


CASES = Path(__file__).with_name("fixed_element_cases.json")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default=None, help="API base URL, e.g. http://localhost:8000")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    corpus = json.loads(CASES.read_text(encoding="utf-8"))
    rows = []
    for case in corpus["cases"]:
        plans = discover_fixed_element_plans(case["code"])
        row = {
            "id": case["id"],
            "trap": case["trap"],
            "expected_plan_count": case["expected_plan_count"],
            "discovered_plan_count": len(plans),
            "discovery_matches": len(plans) == case["expected_plan_count"],
        }
        if args.api:
            request = urllib.request.Request(
                args.api.rstrip("/") + "/api/fixed-element",
                data=json.dumps({"code": case["code"]}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=180) as response:
                    answer = json.load(response)
                row["service_status"] = answer.get("status")
                row["reason_code"] = answer.get("reason_code")
                row["correctness"] = answer.get("correctness")
                row["vectorization"] = [
                    {"compiler": item.get("compiler"),
                     "baseline": item.get("baseline", {}).get("status"),
                     "candidate": item.get("candidate", {}).get("status")}
                    for item in answer.get("vectorization", [])
                    if isinstance(item, dict)
                ]
                row["performance"] = answer.get("performance", [])
                polly = answer.get("polly", {})
                row["polly"] = {
                    "status": polly.get("status"),
                    "baseline": polly.get("baseline", {}).get("status"),
                    "candidate": polly.get("candidate", {}).get("status"),
                    "correctness": polly.get("correctness"),
                    "performance": polly.get("performance", []),
                }
                if len(plans) == 0:
                    row["service_matches"] = answer.get("status") == "no_safe_plan"
                elif len(plans) > 1:
                    row["service_matches"] = answer.get("status") == "ambiguous_loop"
                else:
                    row["service_matches"] = answer.get("status") in {
                        "verified", "already_vectorized",
                    }
            except (urllib.error.URLError, TimeoutError, ValueError) as exc:
                row["service_status"] = "request_failed"
                row["reason"] = str(exc)
                row["service_matches"] = False
        rows.append(row)
        print(f"{row['id']}: plans={len(plans)}"
              + (f", service={row.get('service_status')}" if args.api else ""), flush=True)
    summary = {
        "corpus": str(CASES), "case_count": len(rows),
        "discovery_passed": sum(row["discovery_matches"] for row in rows),
        "service_passed": (sum(row.get("service_matches") is True for row in rows)
                           if args.api else None),
        "cases": rows,
    }
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["discovery_passed"] == len(rows) and (
        not args.api or summary["service_passed"] == len(rows)
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
