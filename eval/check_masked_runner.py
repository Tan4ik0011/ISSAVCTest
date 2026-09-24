"""Opt-in native mutation checks through the isolated spool; no model needed.

Windows CMD (after starting web and benchmark-runner):
  docker compose exec -T web python - < eval\check_masked_runner.py
Never executes candidate binaries on the host or inside web.
"""
import json
import sys

from Backend.llm_engine import LLMEngine
from Backend.llm_eval import _evidence_for_case, load_eval_corpus
from Backend.llm_plan import trusted_strategies


def main():
    client = LLMEngine._benchmark_client_from_env()
    if client is None:
        raise RuntimeError("isolated benchmark runner required")
    rows = []
    for case in load_eval_corpus():
        if case.case_id not in {"branching", "masked_branch_portable"}:
            continue
        original, evidence = _evidence_for_case(case)
        candidate = next(iter(trusted_strategies(original, evidence, case.level).values())).code
        if case.case_id == "branching":
            prefix, needle, suffix = candidate.rpartition("out[i] = -in[i];")
            assert needle
            mutations = {
                "false_arm": candidate.replace("(v_false, v_true, v_mask)", "(v_true, v_true, v_mask)"),
                "true_arm": candidate.replace("(v_false, v_true, v_mask)", "(v_false, v_false, v_mask)"),
                "threshold_equality": candidate.replace("_CMP_GT_OQ", "_CMP_GE_OQ"),
                "scalar_tail": candidate.replace("for (; i < (n); ++i)", "for (; i + 1 < (n); ++i)"),
                "alias_fallback": prefix + "out[i] = in[i];" + suffix,
            }
        else:
            mutations = {
                "false_arm": candidate.replace("v_true[lane] : v_false[lane]", "v_true[lane] : v_true[lane]"),
                "true_arm": candidate.replace("v_true[lane] : v_false[lane]", "v_false[lane] : v_false[lane]"),
                "threshold_equality": candidate.replace("v_in_p0 <= V(threshold)", "v_in_p0 < V(threshold)"),
                "scalar_tail": candidate.replace("for (; i < (n); ++i)", "for (; i + 1 < (n); ++i)"),
            }
        for name, changed in mutations.items():
            if changed == candidate:
                raise AssertionError(f"mutation not applied: {case.case_id}/{name}")
            print(f"mutation {case.case_id}/{name}", file=sys.stderr, flush=True)
            result = client.run(original, changed)
            # A timeout, missing compiler, or parse failure is not evidence that
            # the numerical/path check detected this bug.
            rejected = (result.get("success") is True and
                        result.get("validation_passed") is False)
            rows.append({"case": case.case_id, "mutation": name,
                         "rejected_by_verification": rejected,
                         "failure_stage": result.get("failure_stage")})
    print(json.dumps({"checks": rows, "passed": all(r["rejected_by_verification"] for r in rows)}, indent=2))
    return 0 if rows and all(r["rejected_by_verification"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
