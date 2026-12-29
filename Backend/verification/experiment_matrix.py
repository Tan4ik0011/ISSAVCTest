"""Reproducible baselines/ablations for automatic fission/FP certificates.

The full certificate supplies automatic reference labels, not human ground truth.
Families are assigned to development/hold-out before any certificate is run.
Native SIMD evidence is optional and never replaced by synthetic observations.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
from collections import Counter
from pathlib import Path
from random import Random

from .certificate_verifier import verify_certificate
from .expression_provenance import build_clang_provenance
from .fission_certificate import certify_fission

PROTOCOL = "fission-expression-matrix-v1"
CORPUS_VERSION = "expression-fission-corpus-v1"
REAL_CORPUS_VERSION = "expression-fission-corpus-v2"
HPC_CORPUS_VERSION = "expression-fission-corpus-v3"
CONSTRUCTION_CORPUS_VERSION = "expression-fission-corpus-v4"
ADVERSARIAL_CORPUS_VERSION = "expression-fission-corpus-v5"
CONSTRUCTION_CORPUS_VERSIONS = {
    CONSTRUCTION_CORPUS_VERSION,
    ADVERSARIAL_CORPUS_VERSION,
}
CORPUS_VERSIONS = {
    CORPUS_VERSION,
    REAL_CORPUS_VERSION,
    HPC_CORPUS_VERSION,
    CONSTRUCTION_CORPUS_VERSION,
    ADVERSARIAL_CORPUS_VERSION,
}
GROUND_TRUTH_LABELS = {"equivalent", "non_equivalent"}
ARMS = (
    "order_only_baseline",
    "fp_trace_only_baseline",
    "ablation_without_fp_trace",
    "ablation_without_dependence_order",
    "full_certificate",
)
CONSTRUCTION_ARMS = (
    "syntax_only_baseline",
    "ablation_without_zero_store_rule",
    "ablation_without_alias_counterexample",
    "ablation_without_scalar_recurrence_rule",
    "ablation_without_integer_scalar_reduction_rule",
    "ablation_without_expression_identity_evidence",
    "independent_bounded_replay",
    "full_certificate",
)
CONSTRUCTION_ABLATION_RULES = {
    "ablation_without_zero_store_rule": "zero_store",
    "ablation_without_alias_counterexample": "alias_counterexample",
    "ablation_without_scalar_recurrence_rule": "scalar_recurrence",
    "ablation_without_integer_scalar_reduction_rule": "integer_scalar_reduction",
    "ablation_without_expression_identity_evidence": "expression_identity",
}
IMPLEMENTATION_FILES = (
    "Backend/verification/effect_ir.py",
    "Backend/verification/expression_provenance.py",
    "Backend/verification/fission_certificate.py",
    "Backend/verification/simd_mutation_testing.py",
    "Backend/verification/source_fission.py",
    "Backend/verification/integer_reduction.py",
    "Backend/verification/integer_reduction_replay.py",
    "Backend/verification/certificate_verifier.py",
    "Backend/verification/loop_versioning.py",
    "Backend/verification/experiment_matrix.py",
    "Backend/verification/ast_compare.py",
    "Backend/verification/loop_split.py",
    "Backend/structural_audit.py",
    "Backend/ast/extractor.py",
)


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _digest(value) -> str:
    if isinstance(value, str):
        value = value.encode()
    return hashlib.sha256(value).hexdigest()


def load_corpus(path: str | Path) -> dict:
    corpus = json.loads(Path(path).read_text(encoding="utf-8"))
    version = corpus.get("version")
    if version not in CORPUS_VERSIONS:
        raise ValueError("Unknown expression study corpus version")
    cases = corpus.get("cases")
    if not isinstance(cases, list) or len(cases) < 2:
        raise ValueError("Corpus requires at least two cases")
    base_keys = {"case_id", "family", "original", "candidate"}
    expected_keys = (
        base_keys
        if version == CORPUS_VERSION
        else (base_keys | {"ground_truth", "provenance"})
    )
    case_ids, families = set(), set()
    pairs = set()
    for case in cases:
        if set(case) != expected_keys:
            raise ValueError("Case fields do not match the corpus version")
        if not all(isinstance(case[key], str) and case[key] for key in base_keys):
            raise ValueError("Corpus ids, families and sources must be nonempty strings")
        if version != CORPUS_VERSION:
            ground_truth = case["ground_truth"]
            if set(ground_truth) != {
                "label",
                "rationale",
                "method",
                "reviewer",
                "blinded",
            }:
                raise ValueError("Invalid ground-truth record")
            if ground_truth["label"] not in GROUND_TRUTH_LABELS:
                raise ValueError("Unknown ground-truth label")
            if not all(
                isinstance(ground_truth[key], str) and ground_truth[key]
                for key in ("rationale", "method", "reviewer")
            ) or not isinstance(ground_truth["blinded"], bool):
                raise ValueError("Invalid ground-truth provenance")
            if not isinstance(case["provenance"], dict):
                raise ValueError("Real corpus cases require source provenance")
            if version == HPC_CORPUS_VERSION:
                provenance = case["provenance"]
                required = {
                    "repository",
                    "commit",
                    "license",
                    "sources",
                    "adaptation",
                    "transformation",
                    "native_adapter",
                    "native_function",
                    "analysis_function",
                    "input_contract",
                }
                if not required.issubset(provenance):
                    raise ValueError("HPC cases require complete native provenance")
                if not re.fullmatch(r"[0-9a-f]{40}", provenance["commit"]):
                    raise ValueError("HPC source commits must be full SHA-1 hashes")
                if not provenance["sources"]:
                    raise ValueError("HPC cases require upstream source records")
                for source in provenance["sources"]:
                    extraction_fields = {
                        "path",
                        "raw_url",
                        "sha256",
                        "start_byte",
                        "end_byte",
                    }
                    if not extraction_fields.issubset(source):
                        raise ValueError("Incomplete HPC source extraction record")
                    if provenance["commit"] not in source["raw_url"]:
                        raise ValueError("HPC raw URL is not pinned to the declared commit")
        if version == ADVERSARIAL_CORPUS_VERSION:
            pair = (case["original"], case["candidate"])
            if pair in pairs:
                raise ValueError("Corpus v5 requires unique source/candidate byte pairs")
            pairs.add(pair)
        if case["case_id"] in case_ids:
            raise ValueError("Duplicate case_id")
        case_ids.add(case["case_id"])
        families.add(case["family"])
    if len(families) < 2:
        raise ValueError("Group-aware hold-out requires at least two families")
    return corpus


def split_corpus(
    cases: list[dict],
    *,
    seed: str = "isac-expression-v1",
    holdout_fraction: float = 0.25,
    stratify_construction: bool = False,
) -> dict:
    """Assign whole family/source components before inspecting outcomes."""
    if not 0 < holdout_fraction < 1:
        raise ValueError("holdout_fraction must be between zero and one")
    families = sorted({case["family"] for case in cases})
    if len(families) < 2:
        raise ValueError("At least two families are required")
    parent = {family: family for family in families}

    def find(family):
        while parent[family] != family:
            parent[family] = parent[parent[family]]
            family = parent[family]
        return family

    def union(left, right):
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    # A shared source in any revision links two cases into one leakage group,
    # even when their declared transformation families differ.
    owners = {}
    for case in cases:
        for revision in ("original", "candidate"):
            source = case[revision]
            if source in owners:
                union(case["family"], owners[source])
            else:
                owners[source] = case["family"]
    components = {}
    for family in families:
        components.setdefault(find(family), []).append(family)
    groups = sorted(sorted(group) for group in components.values())
    if len(groups) < 2:
        raise ValueError("At least two disjoint family/source groups are required")
    group_hashes = {
        "\0".join(group): _digest(seed + "\0" + "\0".join(group)) for group in groups
    }
    ranked = sorted(groups, key=lambda group: group_hashes["\0".join(group)])
    if stratify_construction:
        group_strata = {
            "\0".join(group): {
                case["provenance"]["evaluation_stratum"]
                for case in cases
                if case["family"] in group
            }
            for group in groups
        }
        if any(len(strata) != 1 for strata in group_strata.values()):
            raise ValueError("A construction stratum cannot span leakage groups")
        holdout_groups = []
        for stratum in sorted({next(iter(x)) for x in group_strata.values()}):
            eligible = [
                group
                for group in ranked
                if next(iter(group_strata["\0".join(group)])) == stratum
            ]
            if len(eligible) < 2:
                raise ValueError("Each construction stratum needs two family groups")
            count = min(
                len(eligible) - 1,
                max(1, round(len(eligible) * holdout_fraction)),
            )
            holdout_groups.extend(eligible[:count])
    else:
        count = min(len(groups) - 1, max(1, round(len(groups) * holdout_fraction)))
        holdout_groups = ranked[:count]
    holdout_families = {family for group in holdout_groups for family in group}
    development = [case for case in cases if case["family"] not in holdout_families]
    holdout = [case for case in cases if case["family"] in holdout_families]
    if not development or not holdout:
        raise ValueError("Split produced an empty partition")
    assignments = {
        "development": sorted({case["family"] for case in development}),
        "holdout": sorted(holdout_families),
    }
    family_hashes = {family: _digest(seed + "\0" + family) for family in families}
    return {
        "seed": seed,
        "holdout_fraction": holdout_fraction,
        "selection": (
            "lowest SHA-256 within each predeclared construction stratum; "
            "certificate verdicts not consulted"
            if stratify_construction
            else "lowest SHA-256 of seed and connected family/source group; "
            "labels not consulted"
        ),
        "family_hashes": family_hashes,
        "group_hashes": group_hashes,
        "families": assignments,
        "groups": {
            "development": sorted(group for group in groups if group not in holdout_groups),
            "holdout": sorted(holdout_groups),
        },
        "development": development,
        "holdout": holdout,
    }


def _arm_labels(certificate: dict) -> dict[str, str]:
    recognized = "fission" in certificate
    order = certificate.get("fission", {}).get("order_analysis", {}).get("status")
    fp_verified = certificate.get("fp_status") == "verified"
    expressions_matched = certificate.get("expression_status") == "matched"

    def structural_decision(*, require_fp: bool, require_order: bool) -> str:
        if not recognized:
            return "unknown"
        if require_order and order == "violated":
            return "rejected"
        required = [expressions_matched]
        if require_fp:
            required.append(fp_verified)
        if require_order:
            required.append(order == "preserved")
        return "verified" if all(required) else "unknown"

    order_only = (
        "rejected"
        if recognized and order == "violated"
        else "verified"
        if recognized and order == "preserved"
        else "unknown"
    )
    return {
        "order_only_baseline": order_only,
        "fp_trace_only_baseline": "verified" if fp_verified else "unknown",
        "ablation_without_fp_trace": structural_decision(
            require_fp=False,
            require_order=True,
        ),
        "ablation_without_dependence_order": structural_decision(
            require_fp=True,
            require_order=False,
        ),
        "full_certificate": certificate["status"],
    }


def _construction_arm_labels(
    certificate: dict, replay: dict, ablation_certificates: dict[str, dict]
) -> dict[str, str]:
    """Use decisions from real reruns with one rule disabled per arm."""
    schedule = certificate.get("source_schedule", {})
    recognized = schedule.get("recognized") is True
    labels = {
        arm: ablation_certificates[arm]["status"]
        for arm in CONSTRUCTION_ABLATION_RULES
    }
    return {
        "syntax_only_baseline": "verified" if recognized else "unknown",
        **labels,
        "independent_bounded_replay": (
            replay["status"] if replay["valid"] and replay["replayed"] else "unknown"
        ),
        "full_certificate": certificate["status"],
    }


def _wilson(successes: int, total: int, z: float = 1.959963984540054) -> list[float]:
    if not total:
        return [0.0, 0.0]
    proportion = successes / total
    denominator = 1 + z * z / total
    center = (proportion + z * z / (2 * total)) / denominator
    margin = (
        z
        * ((proportion * (1 - proportion) / total + z * z / (4 * total * total)) ** 0.5)
        / denominator
    )
    return [max(0.0, center - margin), min(1.0, center + margin)]


def _independent_decision_metrics(records: list[dict], decisions: list[str]) -> dict:
    labels = [record["ground_truth"]["label"] for record in records]
    correct = sum(
        (label == "equivalent" and decision == "verified")
        or (label == "non_equivalent" and decision == "rejected")
        for label, decision in zip(labels, decisions, strict=True)
    )
    decisive = sum(decision in {"verified", "rejected"} for decision in decisions)
    decisive_correct = sum(
        decision in {"verified", "rejected"}
        and ((label == "equivalent") == (decision == "verified"))
        for label, decision in zip(labels, decisions, strict=True)
    )
    return {
        "cases": len(records),
        "outcomes": dict(Counter(decisions)),
        "false_verified": sum(
            label == "non_equivalent" and decision == "verified"
            for label, decision in zip(labels, decisions, strict=True)
        ),
        "false_rejected": sum(
            label == "equivalent" and decision == "rejected"
            for label, decision in zip(labels, decisions, strict=True)
        ),
        "missed_verified": sum(
            label == "equivalent" and decision != "verified"
            for label, decision in zip(labels, decisions, strict=True)
        ),
        "decisive_coverage": decisive / len(records) if records else 0.0,
        "decisive_accuracy": decisive_correct / decisive if decisive else None,
        "end_to_end_accuracy": correct / len(records) if records else 0.0,
        "end_to_end_accuracy_wilson95": _wilson(correct, len(records)),
        "decisive_accuracy_wilson95": _wilson(decisive_correct, decisive),
    }


def _construction_metrics(records: list[dict]) -> dict:
    return {
        arm: _independent_decision_metrics(
            records, [record["arms"][arm] for record in records]
        )
        for arm in CONSTRUCTION_ARMS
    }


def _linear_percentile(values: list[float], probability: float) -> float:
    """Linearly interpolated percentile on the sorted bootstrap distribution."""
    if not values or not 0.0 <= probability <= 1.0:
        raise ValueError("Percentile requires nonempty values and probability in [0, 1]")
    position = (len(values) - 1) * probability
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    fraction = position - lower
    return values[lower] + fraction * (values[upper] - values[lower])


def _family_cluster_interval(records: list[dict], arm: str = "full_certificate") -> dict:
    """Deterministic percentile bootstrap; family, not variant, is the cluster."""
    families = sorted({record["family"] for record in records})
    by_family = {
        family: [record for record in records if record["family"] == family]
        for family in families
    }

    def correct(record):
        label = record["ground_truth"]["label"]
        decision = record["arms"][arm]
        return (label == "equivalent" and decision == "verified") or (
            label == "non_equivalent" and decision == "rejected"
        )

    rng = Random(20261228)
    estimates = []
    for _ in range(2000):
        sample = [rng.choice(families) for _ in families]
        selected = [record for family in sample for record in by_family[family]]
        estimates.append(sum(correct(record) for record in selected) / len(selected))
    estimates.sort()
    return {
        "clusters": len(families),
        "resamples": 2000,
        "seed": 20261228,
        "end_to_end_accuracy_percentile95": [
            _linear_percentile(estimates, 0.025),
            _linear_percentile(estimates, 0.975),
        ],
        "percentile_method": "central 95%; linear interpolation at 2.5% and 97.5%",
        "note": (
            "Family-cluster interval; variants within a family are not "
            "independent replicates."
        ),
    }


def _arm_metrics(records: list[dict]) -> dict:
    result = {}
    for arm in ARMS:
        labels = [record["arms"][arm] for record in records]
        reference = [record["certificate"]["status"] for record in records]
        counts = Counter(labels)
        total = len(records)
        result[arm] = {
            "cases": total,
            "verified": counts["verified"],
            "rejected": counts["rejected"],
            "unknown": counts["unknown"],
            "verified_rate": counts["verified"] / total if total else 0.0,
            "unknown_rate": counts["unknown"] / total if total else 0.0,
            "agreement_with_certificate": (
                sum(
                    label == expected
                    for label, expected in zip(labels, reference, strict=True)
                )
                / total
                if total
                else 0.0
            ),
            "false_verified": sum(
                label == "verified" and expected != "verified"
                for label, expected in zip(labels, reference, strict=True)
            ),
            "missed_verified": sum(
                label != "verified" and expected == "verified"
                for label, expected in zip(labels, reference, strict=True)
            ),
        }
    return result


def _ground_truth_metrics(records: list[dict]) -> dict | None:
    if not records or any("ground_truth" not in record for record in records):
        return None
    labels = [record["ground_truth"]["label"] for record in records]
    decisions = [record["certificate"]["status"] for record in records]
    verified_equivalent = sum(
        label == "equivalent" and decision == "verified"
        for label, decision in zip(labels, decisions, strict=True)
    )
    rejected_non_equivalent = sum(
        label == "non_equivalent" and decision == "rejected"
        for label, decision in zip(labels, decisions, strict=True)
    )
    false_verified = sum(
        label == "non_equivalent" and decision == "verified"
        for label, decision in zip(labels, decisions, strict=True)
    )
    false_rejected = sum(
        label == "equivalent" and decision == "rejected"
        for label, decision in zip(labels, decisions, strict=True)
    )
    decisive = sum(decision in {"verified", "rejected"} for decision in decisions)
    total = len(records)
    return {
        "cases": total,
        "labels": dict(Counter(labels)),
        "certificate_outcomes": dict(Counter(decisions)),
        "false_verified": false_verified,
        "false_rejected": false_rejected,
        "missed_verified": sum(
            label == "equivalent" and decision != "verified"
            for label, decision in zip(labels, decisions, strict=True)
        ),
        "verified_rate": verified_equivalent / total,
        "decisive_coverage": decisive / total,
        "decisive_accuracy": (
            (verified_equivalent + rejected_non_equivalent) / decisive if decisive else None
        ),
        "end_to_end_accuracy": (verified_equivalent + rejected_non_equivalent) / total,
    }


def _summarize(records: list[dict], *, construction: bool = False) -> dict:
    summary = {}
    for split in ("development", "holdout"):
        scoped = [record for record in records if record["split"] == split]
        simd = Counter()
        transitions = Counter()
        for record in scoped:
            evidence = record["certificate"]["simd_evidence"]
            simd[evidence["status"]] += 1
            transitions.update(
                item["transition"] for item in evidence.get("transitions", {}).values()
            )
        summary[split] = {
            "cases": len(scoped),
            "certificate_labels": dict(
                Counter(record["certificate"]["status"] for record in scoped)
            ),
            "arms": _construction_metrics(scoped) if construction else _arm_metrics(scoped),
            "simd_evidence_statuses": dict(simd),
            "simd_transitions": dict(transitions),
        }
        if construction:
            summary[split]["family_cluster_bootstrap"] = _family_cluster_interval(scoped)
        ground_truth = _ground_truth_metrics(scoped)
        if ground_truth is not None:
            summary[split]["ground_truth_evaluation"] = ground_truth
    return summary


def _implementation_hash(
    root: Path,
    corpus_path: Path,
    corpus_version: str,
) -> str:
    try:
        corpus_key = corpus_path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        corpus_key = str(corpus_path.resolve())
    paths = [*IMPLEMENTATION_FILES, corpus_key]
    if corpus_version == REAL_CORPUS_VERSION:
        paths.append("eval/expression_study/build_real_corpus.py")
    elif corpus_version in CONSTRUCTION_CORPUS_VERSIONS:
        paths.append("eval/expression_study/build_construction_corpus.py")
    if corpus_version == ADVERSARIAL_CORPUS_VERSION:
        paths.append("eval/expression_study/build_adversarial_corpus.py")
    elif corpus_version == HPC_CORPUS_VERSION:
        paths.extend(
            [
                "eval/expression_study/build_hpc_corpus.py",
                "eval/hpc_corpus/fetch_sources.py",
                "eval/hpc_corpus/sources/manifest.json",
            ]
        )
        corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
        for case in corpus["cases"]:
            for source in case["provenance"]["sources"]:
                paths.append(source["path"])
                if source.get("license_path"):
                    paths.append(source["license_path"])
        paths = list(dict.fromkeys(paths))
    hashes = {
        path: _digest((root / path).read_bytes())
        if not Path(path).is_absolute()
        else _digest(Path(path).read_bytes())
        for path in paths
    }
    return _digest(_canonical(hashes))


def run_matrix(
    corpus_path: str | Path,
    *,
    seed: str = "isac-expression-v1",
    holdout_fraction: float = 0.25,
    native: bool = False,
) -> dict:
    corpus_path = Path(corpus_path)
    corpus = load_corpus(corpus_path)
    split = split_corpus(
        corpus["cases"],
        seed=seed,
        holdout_fraction=holdout_fraction,
        stratify_construction=corpus["version"] in CONSTRUCTION_CORPUS_VERSIONS,
    )
    native_available = bool(
        native
        and os.name == "posix"
        and shutil.which("clang++")
        and shutil.which("objdump")
    )
    native_status = (
        "available" if native_available else "unavailable" if native else "disabled"
    )
    records = []
    for partition in ("development", "holdout"):
        for case in split[partition]:
            before = after = None
            native_error = ""
            certificate_original = case["original"]
            certificate_candidate = case["candidate"]
            analysis_function = None
            native_function = "kernel"
            if corpus["version"] == HPC_CORPUS_VERSION:
                from eval.expression_study.build_hpc_corpus import (
                    materialize_native_source,
                )

                certificate_original = materialize_native_source(case, "original")
                certificate_candidate = materialize_native_source(case, "candidate")
                analysis_function = case["provenance"]["analysis_function"]
                native_function = analysis_function
            if native_available:
                try:
                    before = build_clang_provenance(certificate_original, native_function)
                    after = build_clang_provenance(certificate_candidate, native_function)
                except Exception as exc:
                    native_error = str(exc)
            certificate = certify_fission(
                certificate_original,
                certificate_candidate,
                before_provenance=before,
                after_provenance=after,
                function=analysis_function,
            )
            if native and not native_available:
                native_error = "clang++/objdump on POSIX are required"
            if native_error:
                certificate["simd_evidence"] = {
                    "status": "unknown",
                    "reason": "native_provenance_unavailable",
                    "detail": native_error,
                    "transitions": {},
                }
            record = {
                "case_id": case["case_id"],
                "family": case["family"],
                "split": partition,
                "original_sha256": _digest(case["original"]),
                "candidate_sha256": _digest(case["candidate"]),
                "native_error": native_error,
                "certificate": certificate,
                "arms": _arm_labels(certificate),
            }
            if corpus["version"] in CONSTRUCTION_CORPUS_VERSIONS:
                replay = verify_certificate(
                    certificate, certificate_original, certificate_candidate
                )
                ablation_certificates = {}
                for arm, rule in CONSTRUCTION_ABLATION_RULES.items():
                    ablation = certify_fission(
                        certificate_original,
                        certificate_candidate,
                        before_provenance=before,
                        after_provenance=after,
                        function=analysis_function,
                        disabled_rules=frozenset({rule}),
                    )
                    ablation_certificates[arm] = ablation
                record["independent_verification"] = replay
                record["ablation_verification"] = {
                    arm: verify_certificate(
                        ablation, certificate_original, certificate_candidate
                    )
                    for arm, ablation in ablation_certificates.items()
                }
                record["ablation_disabled_rules"] = {
                    arm: ablation.get("disabled_rules", [])
                    for arm, ablation in ablation_certificates.items()
                }
                record["arms"] = _construction_arm_labels(
                    certificate, replay, ablation_certificates
                )
            if "ground_truth" in case:
                record["ground_truth"] = case["ground_truth"]
            if corpus["version"] == HPC_CORPUS_VERSION:
                source = case["provenance"]["sources"][0]
                record["upstream"] = {
                    "project": source["project"],
                    "repository": source["repository"],
                    "commit": source["commit"],
                    "path": source["upstream_path"],
                    "function": source["function"],
                    "license": case["provenance"]["license"],
                }
            records.append(record)
    development_sources = {
        record["original_sha256"] for record in records if record["split"] == "development"
    }
    holdout_sources = {
        record["original_sha256"] for record in records if record["split"] == "holdout"
    }
    development_candidates = {
        record["candidate_sha256"] for record in records if record["split"] == "development"
    }
    holdout_candidates = {
        record["candidate_sha256"] for record in records if record["split"] == "holdout"
    }
    development_revisions = development_sources | development_candidates
    holdout_revisions = holdout_sources | holdout_candidates
    root = Path(__file__).resolve().parents[2]
    report = {
        "protocol": PROTOCOL,
        "corpus_version": corpus["version"],
        "corpus_sha256": _digest(_canonical(corpus["cases"])),
        "implementation_sha256": _implementation_hash(
            root,
            corpus_path,
            corpus["version"],
        ),
        "split": {
            key: value
            for key, value in split.items()
            if key not in {"development", "holdout"}
        },
        "leakage_checks": {
            "disjoint_case_ids": not {
                record["case_id"] for record in records if record["split"] == "development"
            }
            & {record["case_id"] for record in records if record["split"] == "holdout"},
            "disjoint_families": not set(split["families"]["development"])
            & set(split["families"]["holdout"]),
            "disjoint_original_sources": not development_sources & holdout_sources,
            "disjoint_candidate_sources": not development_candidates & holdout_candidates,
            "disjoint_all_source_revisions": not development_revisions & holdout_revisions,
            "split_selected_before_certificates": True,
        },
        "native": {
            "requested": native,
            "status": native_status,
            "scope": "Compile-only source/LLVM/ELF evidence; no execution or speedup",
        },
        "protocol_revision": (
            "construction-label-independent-real-rerun-ablations-v4"
            if corpus["version"] in CONSTRUCTION_CORPUS_VERSIONS
            else "legacy-certificate-relative-ablations-v1"
        ),
        "records": records,
        "summary": _summarize(
            records, construction=corpus["version"] in CONSTRUCTION_CORPUS_VERSIONS
        ),
        "limitations": [
            "Reference labels are automatic full-certificate outputs, "
            "not human ground truth.",
            "Synthetic smoke corpus; no claim of corpus-scale statistical significance.",
            "Correctness, emitted SIMD and measured speedup are separate evidence classes.",
            "Native SIMD rows remain unknown when the Clang/ELF toolchain is unavailable.",
        ],
    }
    if corpus["version"] != CORPUS_VERSION:
        blinded = [record for record in records if record["ground_truth"]["blinded"]]
        report["ground_truth_evaluation"] = {
            "all": _ground_truth_metrics(records),
            "blinded": _ground_truth_metrics(blinded),
        }
        report["limitations"] = [
            "Source labels are a single-agent semantics review, not human annotation.",
            (
                "Sixteen blinded TSVC-derived cases are reported separately from eight "
                "retrospectively labeled synthetic cases."
                if corpus["version"] == REAL_CORPUS_VERSION
                else "All seven upstream HPC cases have labels authored before the v3 runs."
            ),
            (
                "The 24-case adapted corpus does not support corpus-scale "
                "statistical claims."
                if corpus["version"] == REAL_CORPUS_VERSION
                else "The seven-case corpus and three projects do not support corpus-scale "
                "statistical claims or broad HPC coverage claims."
            ),
            "Correctness, emitted SIMD and measured speedup are separate evidence classes.",
            "Native SIMD rows remain unknown when the Clang/ELF toolchain is unavailable.",
        ]
        if corpus["version"] == HPC_CORPUS_VERSION:
            report["limitations"].extend(
                [
                    "Templates and upstream types use explicit shared compile "
                    "shims/adapters; these are execution context, not modifications "
                    "to the extracted originals.",
                    "Decisive v3 rows use narrow zero-store, alias-reordering or "
                    "loop-carried-scalar proofs; arbitrary FP fission still fails "
                    "closed to unknown and no general C++ equivalence is claimed.",
                ]
            )
    if corpus["version"] in CONSTRUCTION_CORPUS_VERSIONS:
        full_metrics = _construction_metrics(records)["full_certificate"]
        report["construction_evaluation"] = {
            "all": _construction_metrics(records),
            "family_cluster_bootstrap": _family_cluster_interval(records),
            "decision_counts": {
                "unique_source_candidate_pairs": len(
                    {
                        (record["original_sha256"], record["candidate_sha256"])
                        for record in records
                    }
                ),
                "decisive": sum(
                    record["certificate"]["status"] in {"verified", "rejected"}
                    for record in records
                ),
                "independently_replayed_decisive": sum(
                    record["independent_verification"]["valid"]
                    and record["independent_verification"]["replayed"]
                    and record["independent_verification"]["status"]
                    in {"verified", "rejected"}
                    for record in records
                ),
                "false_verified": full_metrics["false_verified"],
                "false_rejected": full_metrics["false_rejected"],
                "missed_verified": full_metrics["missed_verified"],
            },
            "independent_replay": {
                "valid": sum(
                    record["independent_verification"]["valid"] for record in records
                ),
                "replayed": sum(
                    record["independent_verification"]["replayed"] for record in records
                ),
                "invalid_case_ids": [
                    record["case_id"]
                    for record in records
                    if not record["independent_verification"]["valid"]
                ],
            },
        }
        report["limitations"] = [
            (
                "Construction labels are independent of ISAC outputs but are not "
                "human annotation."
            ),
            (
                "Family clusters are reported alongside naive Wilson intervals; "
                "corpus v5 contains exactly one unique byte pair per family."
            ),
            (
                "Volatile/domain/expression controls deliberately measure "
                "fail-closed coverage as well as safety."
            ),
            (
                "Independent semantic replay covers six bounded rules; generic "
                "FP certificates are not counted as independently replayed."
            ),
            (
                "This synthetic construction corpus is reported separately from "
                "upstream HPC pairs; v5 is adversarial validation, not unseen "
                "external evidence."
            ),
            (
                "Correctness, emitted SIMD and measured speedup are separate "
                "evidence classes; speedup is not measured."
            ),
        ]
    if corpus["version"] == ADVERSARIAL_CORPUS_VERSION:
        report["deduplication"] = {
            "records": len(records),
            "unique_source_candidate_pairs": len(
                {
                    (record["original_sha256"], record["candidate_sha256"])
                    for record in records
                }
            ),
            "duplicate_pairs": 0,
            "family_clusters": len({record["family"] for record in records}),
            "external_unseen": False,
        }
    report["report_sha256"] = _digest(_canonical(report))
    return report


def render_markdown(report: dict) -> str:
    lines = [
        "# Fission/FP expression certificate: experimental matrix",
        "",
        f"Protocol: `{report['protocol']}`",
        f"Corpus version: `{report['corpus_version']}`",
        f"Corpus SHA-256: `{report['corpus_sha256']}`",
        f"Implementation SHA-256: `{report['implementation_sha256']}`",
        f"Report SHA-256: `{report['report_sha256']}`",
        f"Native evidence: **{report['native']['status']}**",
        "",
    ]
    if report["corpus_version"] in CONSTRUCTION_CORPUS_VERSIONS:
        lines.append(
            "Construction-time labels are independent of ISAC outputs. Whole families "
            "were assigned before certificates; variants are clustered by family."
        )
        counts = report["construction_evaluation"]["decision_counts"]
        lines.extend([
            "",
            "## Decision accounting",
            "",
            f"Unique pairs: **{counts['unique_source_candidate_pairs']}**; "
            f"decisive: **{counts['decisive']}**; independently replayed decisive: "
            f"**{counts['independently_replayed_decisive']}**; false verified/rejected: "
            f"**{counts['false_verified']}/{counts['false_rejected']}**; missed verified: "
            f"**{counts['missed_verified']}**.",
            "",
            "The family-cluster interval uses central 2.5%/97.5% percentiles "
            "with linear interpolation over 2000 deterministic resamples.",
        ])
    elif "ground_truth_evaluation" in report:
        lines.append(
            "Independent source-semantics labels are single-agent review, not human "
            "annotation. Blinded and retrospective cases are reported separately."
        )
    else:
        lines.append(
            "Reference labels are automatic full-certificate outputs, not manual ground "
            "truth. Whole source families were assigned before certificates were evaluated."
        )
    if report["corpus_version"] == HPC_CORPUS_VERSION:
        lines.extend(
            [
                "## Commit-pinned upstream sources",
                "",
                "| Case | Project | Function | Commit | License |",
                "|---|---|---|---|---|",
            ]
        )
        for record in report["records"]:
            source = record["upstream"]
            lines.append(
                f"| `{record['case_id']}` | {source['project']} "
                f"| `{source['function']}` | `{source['commit']}` "
                f"| {source['license']} |"
            )
        lines.append("")
    lines.extend(
        [
            "",
            "## Certificate outcomes",
            "",
            "| Split | Cases | Verified | Rejected | Unknown |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for split in ("development", "holdout"):
        summary = report["summary"][split]
        labels = summary["certificate_labels"]
        lines.append(
            f"| {split} | {summary['cases']} | {labels.get('verified', 0)} "
            f"| {labels.get('rejected', 0)} | {labels.get('unknown', 0)} |"
        )
    if report["corpus_version"] == HPC_CORPUS_VERSION:
        lines.extend(
            [
                "",
                "## Bounded source-schedule decisions",
                "",
                "| Case | Decision | Proof or counterexample |",
                "|---|---|---|",
            ]
        )
        for record in report["records"]:
            schedule = record["certificate"].get("source_schedule", {})
            if not schedule.get("recognized"):
                continue
            evidence = schedule.get("counterexample", {}).get("kind", schedule["reason"])
            lines.append(f"| `{record['case_id']}` | {schedule['status']} | `{evidence}` |")
    if "ground_truth_evaluation" in report:
        lines.extend(
            [
                "",
                "## Independent source-semantics evaluation",
                "",
                "| Scope | Cases | Equivalent | Non-equivalent | False verified | "
                "False rejected | Missed verified | Decisive coverage | "
                "Decisive accuracy | End-to-end accuracy |",
                "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for scope, metrics in report["ground_truth_evaluation"].items():
            if metrics is None:
                continue
            decisive_accuracy = metrics["decisive_accuracy"]
            accuracy_text = (
                f"{decisive_accuracy:.3f}"
                if decisive_accuracy is not None
                else "n/a"
            )
            lines.append(
                f"| {scope} | {metrics['cases']} "
                f"| {metrics['labels'].get('equivalent', 0)} "
                f"| {metrics['labels'].get('non_equivalent', 0)} "
                f"| {metrics['false_verified']} | {metrics['false_rejected']} "
                f"| {metrics['missed_verified']} | {metrics['decisive_coverage']:.3f} "
                f"| {accuracy_text} "
                f"| {metrics['end_to_end_accuracy']:.3f} |"
            )
    lines.extend(
        [
            "",
            "## Baselines and ablations",
            "",
            (
                "For corpus v4 all arms are evaluated against construction-time "
                "ground truth; no arm is evaluated against the full certificate."
                if report["corpus_version"] in CONSTRUCTION_CORPUS_VERSIONS
                else "False verified means an arm accepts a case that the full automatic "
                "certificate does not verify. It is a relative safety diagnostic, not "
                "independent accuracy."
            ),
            "",
        ]
    )
    arms = (
        CONSTRUCTION_ARMS
        if report["corpus_version"] in CONSTRUCTION_CORPUS_VERSIONS
        else ARMS
    )
    construction_header = (
        "| Arm | Verified | Rejected | Unknown | False verified | "
        "Coverage | Accuracy | Wilson 95 % |"
    )
    legacy_header = (
        "| Arm | Verified | Unknown | Agreement | False verified | Missed verified |"
    )
    for split in ("development", "holdout"):
        lines.extend(
            [
                f"### {split}",
                "",
                (construction_header if arms == CONSTRUCTION_ARMS else legacy_header),
                (
                    "|---|---:|---:|---:|---:|---:|---:|---|"
                    if arms == CONSTRUCTION_ARMS
                    else "|---|---:|---:|---:|---:|---:|"
                ),
            ]
        )
        for arm in arms:
            metrics = report["summary"][split]["arms"][arm]
            if arms == CONSTRUCTION_ARMS:
                interval = metrics["end_to_end_accuracy_wilson95"]
                lines.append(
                    f"| `{arm}` | {metrics['outcomes'].get('verified', 0)} "
                    f"| {metrics['outcomes'].get('rejected', 0)} "
                    f"| {metrics['outcomes'].get('unknown', 0)} "
                    f"| {metrics['false_verified']} | {metrics['decisive_coverage']:.3f} "
                    f"| {metrics['end_to_end_accuracy']:.3f} "
                    f"| [{interval[0]:.3f}; {interval[1]:.3f}] |"
                )
            else:
                lines.append(
                    f"| `{arm}` | {metrics['verified']} | {metrics['unknown']} "
                    f"| {metrics['agreement_with_certificate']:.3f} "
                    f"| {metrics['false_verified']} | {metrics['missed_verified']} |"
                )
        lines.append("")
    lines.extend(
        [
            "## Hold-out cases",
            "",
            "| Case | Family | Certificate | SIMD evidence |",
            "|---|---|---|---|",
        ]
    )
    for record in report["records"]:
        if record["split"] != "holdout":
            continue
        lines.append(
            f"| `{record['case_id']}` | `{record['family']}` "
            f"| {record['certificate']['status']} "
            f"| {record['certificate']['simd_evidence']['status']} |"
        )
    lines.extend(["", "## Limitations", ""])
    lines.extend(f"- {item}" for item in report["limitations"])
    lines.append("")
    return "\n".join(lines)


def write_matrix(report: dict, output_dir: str | Path) -> tuple[Path, Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "matrix.json"
    markdown_path = output_dir / "matrix.md"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, markdown_path


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--corpus",
        type=Path,
        default=root / "eval/expression_study/corpus.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=root / "eval/expression_study/results",
    )
    parser.add_argument("--seed", default="isac-expression-v1")
    parser.add_argument("--holdout-fraction", type=float, default=0.25)
    parser.add_argument("--native", action="store_true")
    arguments = parser.parse_args()
    report = run_matrix(
        arguments.corpus,
        seed=arguments.seed,
        holdout_fraction=arguments.holdout_fraction,
        native=arguments.native,
    )
    paths = write_matrix(report, arguments.output)
    print(json.dumps({"json": str(paths[0]), "markdown": str(paths[1])}))


if __name__ == "__main__":
    main()
