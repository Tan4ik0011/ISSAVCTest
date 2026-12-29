"""Validate dataset provenance, splits, source hashes and template contracts."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from Backend.checked_transformations import discover_checked_plans


ROOT = Path(__file__).resolve().parents[2]


def validate(path: Path) -> dict[str, int]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1:
        raise ValueError("unsupported dataset schema")
    cases = data.get("cases")
    if not isinstance(cases, list) or len(cases) != 41:
        raise ValueError("dataset must contain the 41 pinned cases")
    for name, profile in data["source_profiles"].items():
        profile_path = ROOT / profile["path"]
        if not profile_path.is_file() or hashlib.sha256(profile_path.read_bytes()).hexdigest() != profile["sha256"]:
            raise ValueError(f"source profile changed: {name}")
    flag_experiment = data.get("compiler_flag_experiment")
    if not isinstance(flag_experiment, dict):
        raise ValueError("missing TSVC compiler flag experiment")
    flag_path = ROOT / flag_experiment["path"]
    if (not flag_path.is_file()
            or hashlib.sha256(flag_path.read_bytes()).hexdigest() != flag_experiment["sha256"]):
        raise ValueError("TSVC compiler flag experiment changed")
    flag_data = json.loads(flag_path.read_text(encoding="utf-8"))
    if (flag_data.get("experiment") != "compiler_flag_sensitivity_only"
            or flag_data.get("source_sha256") != hashlib.sha256(
                (ROOT / flag_data["source"]).read_bytes()).hexdigest()):
        raise ValueError("TSVC compiler flag experiment has invalid provenance")
    seen_ids: set[str] = set()
    group_splits: dict[tuple[str, str], set[str]] = defaultdict(set)
    counts: dict[str, int] = defaultdict(int)
    for case in cases:
        case_id = case["case_id"]
        if case_id in seen_ids:
            raise ValueError(f"duplicate case id: {case_id}")
        seen_ids.add(case_id)
        split = case["split"]
        if split not in {"train", "dev", "test"}:
            raise ValueError(f"invalid split: {case_id}")
        source = case["source"]
        source_path = ROOT / source["path"]
        if not source_path.is_file():
            raise ValueError(f"missing source: {case_id}")
        digest = hashlib.sha256(source_path.read_bytes()).hexdigest()
        if digest != source["sha256"]:
            raise ValueError(f"source hash changed: {case_id}")
        if source["line"] < 1 or source["line"] > len(source_path.read_text(encoding="utf-8").splitlines()):
            raise ValueError(f"loop line is outside source: {case_id}")
        if set(case["compiler_evidence"]) != {"GCC", "Clang"}:
            raise ValueError(f"missing compiler evidence: {case_id}")
        for compiler in ("GCC", "Clang"):
            if case["compiler_evidence"][compiler]["status"] not in {
                "vectorized", "not_vectorized", "no_scoped_remark", "compile_failed",
            }:
                raise ValueError(f"invalid compiler status: {case_id}/{compiler}")
        if case["corpus"] == "TSVC2":
            group_splits[("TSVC2", source["function"])].add(split)
            probe = case.get("manual_research_probe")
            if probe is not None:
                if case_id != "tsvc_s1113_182" or probe["status"] != "manual_paper_example_not_checked_template":
                    raise ValueError("unexpected TSVC manual research probe")
                for key in ("report", "candidate"):
                    probe_path = ROOT / probe[f"{key}_path"]
                    if (not probe_path.is_file() or hashlib.sha256(probe_path.read_bytes()).hexdigest()
                            != probe[f"{key}_sha256"]):
                        raise ValueError(f"TSVC manual research {key} changed")
        elif case["corpus"] == "PolyBench/C":
            group_splits[("PolyBench/C", source["path"])].add(split)
        if case["track"] == "checked_cpp17":
            code = source_path.read_text(encoding="utf-8")
            if source["code"] != code:
                raise ValueError(f"embedded C++ differs from source: {case_id}")
            available = sorted({plan.template_id for plan in discover_checked_plans(code)})
            expected = sorted(case["reference"]["expected_safe_templates"])
            if available != expected:
                raise ValueError(f"template contract changed: {case_id}")
        counts[case["corpus"]] += 1
    if any(len(splits) != 1 for splits in group_splits.values()):
        raise ValueError("one external program crosses dataset splits")
    if dict(data["counts"]) != {
        "total": len(cases), "tsvc": counts["TSVC2"],
        "polybench": counts["PolyBench/C"], "checked_cpp": counts["ISAC synthetic"],
    }:
        raise ValueError("stored counts do not match cases")
    return dict(counts)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, default=ROOT / "eval" / "checked_dataset" / "manifest.json")
    args = parser.parse_args()
    print(json.dumps(validate(args.manifest), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
