"""Opt-in search policy regressions, without model or native execution."""

import copy
import json
from pathlib import Path

import pytest

from Backend.generation_client import GenerationClient
from Backend.loop_evidence import generation_prompt
from Backend.numerical_contract import contract
from Backend.repair_context import prepare_task
from Backend.search_feedback import attach_search_feedback
from Backend.search_strategy import attach_search_plan, search_plan

POLICY = "contract_family_routes_v1"
SOURCE = "float f(const float*a,int n){float s=0;for(int i=0;i<n;++i)s+=a[i];return s;}"
POINTWISE = "void f(float*a,const float*b,int n){for(int i=0;i<n;++i)a[i]=b[i]+1.0f;}"


def session(source=SOURCE, mode="tolerance", attempts=None):
    return {
        "source": source,
        "generation_strategy": "adaptive_hybrid",
        "search_policy": POLICY,
        "study_seed": 1001,
        "max_attempts": 20,
        "numerical_contract": contract(mode),
        "attempts": attempts or [],
    }


def prompt_data(mode="tolerance"):
    doc = session(mode=mode)
    payload = {
        "MODEL_INTERFACE": "cpp_dialogue_v1", "SOURCE": SOURCE,
        "CONTRACT": {"size_domain": "non-negative sizes"},
        "SEARCH_OBJECTIVE": "simd_transformation", "allowed_headers": ["immintrin.h"],
    }
    attach_search_plan(payload, doc)
    return payload


@pytest.mark.parametrize("mode", ["strict", "tolerance"])
def test_actual_messages_use_one_validated_arithmetic_policy(mode):
    payload = prompt_data(mode)
    messages = GenerationClient.messages(GenerationClient.format_prompt("", payload))
    system = messages[0]["content"]
    joined = "\n".join(m["content"] for m in messages)
    assert "strict SOURCE oracle" in joined
    assert "NaN" in system and "signed zero" in system
    assert "bounds" in system and "termination" in system
    if mode == "strict":
        assert "No reassociation or FMA" in system
        assert "guarded_reassociation" not in str(payload["GENERATION_PLAN"])
    else:
        assert "Reassociation and FMA may be explored" in system
        assert "No reassociation or FMA" not in joined
        assert "Keep scalar accumulation in SOURCE order" not in joined
        assert "guarded_reassociation" in str(payload["GENERATION_PLAN"])


def test_modified_numerical_contract_cannot_authorize_relaxed_prompts():
    payload = prompt_data()
    payload["NUMERICAL_CONTRACT"]["atol"] = 1.0
    with pytest.raises(ValueError, match="unknown or modified"):
        GenerationClient.messages(GenerationClient.format_prompt("", payload))


def test_old_sessions_and_fixed_controls_keep_their_historical_policy():
    doc = session()
    doc.pop("search_policy")
    assert search_plan(doc)["policy"] == "adaptive_routes_v4"
    fixed = search_plan({"generation_strategy": "hybrid", "attempts": []})
    assert fixed["policy"] == "paired_routes_v2"
    doc["search_policy"] = POLICY
    doc["generation_strategy"] = "hybrid"
    with pytest.raises(ValueError, match="adaptive_hybrid"):
        search_plan(doc)


def test_source_families_ignore_function_and_array_names_and_private_results():
    first = session()
    renamed = session(
        SOURCE.replace("float f(", "float different(")
        .replace("*a", "*input").replace("a[i]", "input[i]")
    )
    renamed["qualification"] = {"secret": "PRIVATE_HELDOUT"}
    assert search_plan(first)["family_catalog"] == search_plan(renamed)["family_catalog"]
    assert "PRIVATE_HELDOUT" not in json.dumps(search_plan(renamed))


def test_first_two_requests_cover_both_routes_before_a_repair_chain():
    doc = session()
    first = search_plan(doc)
    doc["attempts"].append({
        "number": 1, "status": "checked", "generation_plan": first,
        "revisions": [{"code": SOURCE, "sha256": "one"}],
        "feedback": {"validation_passed": False, "failure_stage": "compile"},
    })
    second = search_plan(doc)
    assert first["route"] != second["route"]
    assert "repairing_attempt" not in second
    assert second["extra_model_calls"] == 0


def successful_attempt(number, route, family, seconds):
    return {
        "number": number, "status": "checked",
        "generation_plan": {"policy": POLICY, "route": route, "family": family},
        "revisions": [{"sha256": str(number), "function_sha256": str(number)}],
        "public_search_cost": {"generation_seconds": seconds, "verification_seconds": 1},
        "feedback": {
            "validation_passed": True, "simd_transformation_decision": {"eligible": True},
            "decision": {"eligible": True},
            "results": [{"config": compiler, "valid": True, "speedup_ci_low": 1.1}
                        for compiler in ("GCC -O3", "Clang -O3")],
        },
    }


def test_public_observed_cost_changes_exploitation_without_private_reward():
    doc = session(POINTWISE, "strict")
    families = search_plan(doc)["family_catalog"]
    for family in families:
        for route in ("source_refactor", "direct_simd"):
            number = len(doc["attempts"]) + 1
            cost = 1 if route == "direct_simd" else 1000
            doc["attempts"].append(successful_attempt(number, route, family["id"], cost))
    before = copy.deepcopy(doc)
    plan = search_plan(doc)
    assert plan["route"] == "direct_simd"
    assert plan["selection_reason"] == "public_cost_ucb"
    assert doc == before
    doc["heldout"] = {"passed": False, "cost": 0}
    doc["qualification"] = {"passed": False}
    assert search_plan(doc) == plan


def test_untrusted_gain_and_nonfinite_cost_do_not_create_rewards():
    doc = session(POINTWISE, "strict")
    plan = search_plan(doc)
    attempt = successful_attempt(1, plan["route"], plan["family"], float("nan"))
    attempt["feedback"]["validation_passed"] = False
    doc["attempts"] = [attempt]
    next_plan = search_plan(doc)
    sampled = next(r for r in next_plan["family_coverage"] if r["requests"])
    assert sampled["mean_public_reward"] == 0
    assert sampled["cost_unit"] == "unknown"


@pytest.mark.parametrize("bad", [10**1000, float("inf"), -1, True, "1"])
def test_invalid_or_unrepresentable_cost_is_unknown(bad):
    doc = session(POINTWISE, "strict")
    plan = search_plan(doc)
    attempt = successful_attempt(1, plan["route"], plan["family"], bad)
    doc["attempts"] = [attempt]
    sampled = next(r for r in search_plan(doc)["family_coverage"] if r["requests"])
    assert sampled["cost_unit"] == "unknown"


def test_public_confirmation_cost_is_charged_to_the_action():
    doc = session(POINTWISE, "strict")
    plan = search_plan(doc)
    attempt = successful_attempt(1, plan["route"], plan["family"], 2)
    attempt["public_search_cost"]["confirmation_seconds"] = 7
    doc["attempts"] = [attempt]
    sampled = next(r for r in search_plan(doc)["family_coverage"] if r["requests"])
    assert sampled["median_public_cost"] == 10


def test_every_source_conditioned_action_gets_coverage_without_extra_calls():
    doc = session(POINTWISE, "strict")
    families = search_plan(doc)["family_catalog"]
    visits = set()
    for number in range(1, 2 * len(families) + 1):
        plan = search_plan(doc)
        visits.add((plan["family"], plan["route"]))
        assert plan["extra_model_calls"] == 0
        doc["attempts"].append({
            "number": number, "status": "duplicate", "generation_plan": plan,
            "revisions": [],
        })
    assert visits == {(f["id"], r) for f in families
                      for r in ("source_refactor", "direct_simd")}


def test_bounded_repair_stops_after_one_attempt_and_drops_old_code():
    doc = session(POINTWISE, "strict")
    failure = {"validation_passed": False, "failure_stage": "correctness"}
    for number in (1, 2):
        plan = search_plan(doc)
        doc["attempts"].append({
            "number": number, "status": "checked", "generation_plan": plan,
            "revisions": [{"code": POINTWISE}], "feedback": failure,
        })
    repair = search_plan(doc)
    assert repair["repair_depth"] == 1 and repair["repairing_attempt"] == 2
    payload = prompt_data("strict")
    payload["GENERATION_PLAN"] = repair
    payload["PREVIOUS_CANDIDATE"] = {"candidate": "PREVIOUS_REJECTED_BODY"}
    assert "PREVIOUS_REJECTED_BODY" in str(GenerationClient.messages(
        GenerationClient.format_prompt("", payload)))
    doc["attempts"].append({
        "number": 3, "status": "checked", "generation_plan": repair,
        "revisions": [{"code": POINTWISE}], "feedback": failure,
    })
    exploration = search_plan(doc)
    assert "repairing_attempt" not in exploration
    payload["GENERATION_PLAN"] = exploration
    payload["TASK"] = "repair_failed_candidate"
    assert "PREVIOUS_REJECTED_BODY" not in str(GenerationClient.messages(
        GenerationClient.format_prompt("", payload)))


def test_compacted_public_replay_keeps_recorded_values_and_never_infers_them():
    payload = prompt_data()
    payload["PUBLIC_REPLAY_CONTRACT"] = {"kind": "tsvc_context"}
    payload["PREVIOUS_CANDIDATE"] = {
        "candidate": POINTWISE,
        "feedback": {"validation_passed": False, "failure_stage": "correctness",
                     "failed_cases": [{"replay": {
                         "parameters": {"n": "40"}, "initial_values": {
                             "a": {"element_type": "float", "length_elements": 40,
                                   "elements": [{"backing_index": 2, "value": "-0"}],
                                   "partial": True}},
                         "pointers": {}, "harness_controls": {},
                     }}]},
    }
    prepare_task(payload)
    assert payload["FAILURE_FOCUS"]["input_values_recorded"] is True
    assert payload["FAILURE_FOCUS"]["initial_values"]["a"]["elements"] == [
        {"backing_index": 2, "value": "-0"}]


def test_family_feedback_is_bounded_and_does_not_export_heldout_details():
    doc = session(POINTWISE, "strict")
    first = search_plan(doc)
    doc["attempts"] = [{
        "number": 1, "status": "duplicate", "generation_plan": first,
        "revisions": [{"code": POINTWISE, "sha256": "body"}],
        "qualification": {"secret": "PRIVATE_HELDOUT"},
        "public_search_cost": {"generation_seconds": 2, "verification_seconds": 0},
    }]
    payload = prompt_data("strict")
    attach_search_feedback(payload, doc)
    assert payload["FAMILY_COVERAGE"]["version"] == POLICY
    assert "PRIVATE_HELDOUT" not in json.dumps(payload)
    assert payload["FAMILY_COVERAGE"]["actions"][0]["duplicates"] >= 0


def test_public_tsvc_arguments_reach_repair_without_invented_buffer_values():
    payload = prompt_data()
    payload["PUBLIC_REPLAY_CONTRACT"] = {"kind": "tsvc_context", "case_id": "unseen"}
    payload["PREVIOUS_CANDIDATE"] = {
        "candidate": POINTWISE,
        "feedback": {
            "validation_passed": False, "failure_stage": "sanitizer_correctness",
            "failed_cases": [{
                "case_id": "size_40", "arguments": ["40", "3", "101", "5", "2"],
                "counterexample": {"first_buffer": "a", "first_index": "3"},
            }],
            "heldout": {"secret": "PRIVATE_HELDOUT"},
        },
    }
    prepare_task(payload)
    focus = payload["FAILURE_FOCUS"]
    assert focus["parameters"] == {"n": "40"}
    assert focus["public_harness_controls"] == {
        "offset": 3, "data_seed": 101, "profile": 5, "index_pattern": 2,
    }
    assert focus["input_values_recorded"] is False
    messages = GenerationClient.messages(GenerationClient.format_prompt("", payload))
    assert "PRIVATE_HELDOUT" not in str(messages)


def test_public_tsvc_argument_decoder_does_not_guess_malformed_domains():
    payload = prompt_data()
    payload["PUBLIC_REPLAY_CONTRACT"] = {"kind": "tsvc_context"}
    payload["PREVIOUS_CANDIDATE"] = {
        "candidate": POINTWISE,
        "feedback": {"validation_passed": False, "failure_stage": "correctness",
                     "failed_cases": [{"arguments": ["39", "0", "1", "0", "0"]}]},
    }
    prepare_task(payload)
    assert payload["FAILURE_FOCUS"]["parameters"] is None
    assert "public_harness_controls" not in payload["FAILURE_FOCUS"]


@pytest.mark.parametrize("scheduler", ["public_cost_ucb", "public_ucb", "balanced"])
def test_scheduler_ablations_are_deterministic_and_keep_route_family_coverage(scheduler):
    doc = session(POINTWISE, "strict")
    doc["family_scheduler"] = scheduler
    family_ids = {f["id"] for f in search_plan(doc)["family_catalog"]}
    for number in range(1, 2 * len(family_ids) + 1):
        plan = search_plan(doc)
        assert plan == search_plan(copy.deepcopy(doc))
        assert plan["family_scheduler"] == scheduler
        doc["attempts"].append(successful_attempt(
            number, plan["route"], plan["family"], number))
    plan = search_plan(doc)
    assert plan["selection_reason"] == scheduler
    assert all(r["requests"] == 1 for r in plan["family_coverage"])
    doc["qualification"] = {"secret": "PRIVATE_HELDOUT"}
    assert search_plan(doc) == plan


def test_scheduler_rejects_unknown_value_and_public_ucb_ignores_cost_in_selection():
    doc = session(POINTWISE, "strict")
    doc["family_scheduler"] = "unknown"
    with pytest.raises(ValueError, match="family scheduler"):
        search_plan(doc)
    doc["family_scheduler"] = "public_ucb"
    families = search_plan(doc)["family_catalog"]
    for family in families:
        for route in ("source_refactor", "direct_simd"):
            doc["attempts"].append(successful_attempt(
                len(doc["attempts"]) + 1, route, family["id"], 1))
    first = search_plan(doc)
    for attempt in doc["attempts"]:
        attempt["public_search_cost"]["generation_seconds"] = (
            1 if attempt["generation_plan"]["route"] == "direct_simd" else 1000
        )
    second = search_plan(doc)
    assert (first["family"], first["route"]) == (second["family"], second["route"])
    assert [r["score"] for r in first["family_coverage"]] == [
        r["score"] for r in second["family_coverage"]]


def test_source_shaped_families_are_actions_with_proof_obligations():
    source = (
        "void f(float*a,const float*b,int n){int out=0;float s=0;"
        "for(int i=0;i<n;++i){s+=b[i];if(b[i]>0)a[out++]=b[i];}}"
    )
    families = search_plan(session(source, "strict"))["family_catalog"]
    identities = {f["id"] for f in families}
    assert {"loop_fission", "prefix_peeling", "index_recurrence",
            "stable_lane_packing", "ordered_term_pack"} <= identities
    assert all(f["requires_proof"] for f in families)
    assert all("independence is not established" in f["applicability"] for f in families)


@pytest.mark.parametrize("profile", ["standard", "adaptive_trusted_metrics_counterexample"])
def test_production_prompt_attaches_policy_before_public_replay_repair(profile):
    from Backend.candidate_patch import digest
    from Backend.tsvc_context import contract as tsvc_contract

    source = Path("eval/tsvc151/sources/vtv.cpp").read_text(encoding="utf-8")
    doc = session(source)
    domain = tsvc_contract(source)
    doc.update(evidence_profile=profile, harness_contract=domain,
               selected_loop="target", analysis={"metrics": [], "issues": []},
               evidence={"loops": [], "egunov": {}}, baseline={})
    public = {"validation_passed": False, "failure_stage": "correctness",
              "results": [{"config": "g++", "cases": [{
                  "valid": False, "case_id": "public_40",
                  "arguments": ["40", "3", "101", "5", "2"],
                  "first_buffer": "a", "first_index": "3",
              }]}]}
    for number in (1, 2):
        plan = search_plan(doc)
        doc["attempts"].append({
            "number": number, "status": "checked", "generation_plan": plan,
            "checked_revision": 1, "feedback": public,
            "revisions": [{"number": 1, "code": source, "sha256": digest(source)}],
            "public_search_cost": {"generation_seconds": 1},
        })
    prompt = generation_prompt(doc)
    payload = GenerationClient.prompt_data(prompt)
    assert payload["GENERATION_PLAN"]["repair_depth"] == 1
    assert payload["FAILURE_FOCUS"]["parameters"] == {"n": "40"}
    assert payload["FAILURE_FOCUS"]["public_harness_controls"]["offset"] == 3
    assert payload["PUBLIC_COST_DIAGNOSIS"]["hardware_bottleneck"] == "unknown"
    messages = GenerationClient.messages(prompt)
    assert "Reassociation and FMA may be explored" in messages[0]["content"]
    assert "No reassociation or FMA" not in str(messages)
