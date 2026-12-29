from Backend.verification_feedback import execution_failure, failure_details, repair_guidance
from Backend.loop_evidence import compact_feedback, generation_prompt


LOG = """ERROR: AddressSanitizer: unknown-crash on address 0x611000000380
READ of size 32 at 0x611000000380
#0 in _mm256_loadu_pd(double const*)
#1 in transformed::kernel(double*, double const*, int, int, int, int, double)
0x611000000398 is located 0 bytes to the right of 216-byte region [0x6110000002c0,0x611000000398)
"""
ARGS = ["3", "3", "0", "9", "0", "2", "0", "0", "1"]
CONTRACT = {"kind": "matrix_dot_update", "layout": "column_major"}


def test_unknown_crash_is_classified_by_actual_access_bounds():
    failure = execution_failure(LOG, "g++ ASan", "tight", ARGS)
    assert failure["kind"] == "out_of_bounds"
    assert failure["memory_action"] == "read" and failure["access_bytes"] == 32
    assert failure["location"] == "candidate"
    assert failure["raw_log"] == LOG


def test_unknown_crash_inside_allocation_is_not_invented_out_of_bounds():
    failure = execution_failure(LOG.replace("READ of size 32", "READ of size 8"))
    assert failure["kind"] == "sanitizer_failure"


def test_saved_legacy_error_gets_generic_feedback_without_raw_addresses():
    feedback = {"validation_passed": False, "failure_stage": "sanitizer",
                "error": f"g++ ASan: execution failed for args {ARGS}: {LOG}"}
    assert failure_details(feedback)["arguments"] == ARGS
    repair = repair_guidance(feedback, CONTRACT)
    assert repair["diagnostic"]["arguments"] == ARGS
    assert "allocation boundary" in " ".join(repair["recommendations"])
    assert "broadcast" not in str(repair) and "row loop" not in str(repair)
    compact = compact_feedback(feedback)
    assert compact["error"] == "out_of_bounds"
    assert "0x611" not in str(compact)
    assert "raw_log" not in str(compact)


def test_duplicate_candidate_keeps_counterexample_from_checked_identical_code():
    feedback = {"validation_passed": False, "failure_stage": "sanitizer",
                "error": f"execution failed for args {ARGS}: {LOG}"}
    revision = {"number": 1, "code": "void f(){}", "sha256": "same"}
    session = {"source": "void f(){}", "source_sha256": "orig", "selected_loop": "loop",
               "evidence": {"loops": [{"id": "loop", "line": 1}]}, "analysis": {},
               "max_attempts": 20, "harness_contract": CONTRACT,
               "generation_policy": {"max_restarts": 1},
               "attempts": [{"number": 1, "status": "checked", "revisions": [revision],
                             "checked_revision": 1, "feedback": feedback},
                            {"number": 2, "status": "duplicate", "revisions": [revision]}]}
    from Backend.generation_client import GenerationClient
    prompt = generation_prompt(session)
    payload = GenerationClient.prompt_data(prompt)
    assert payload["PREVIOUS_CANDIDATE"]["feedback_from_attempt"] == 1
    assert payload["REPAIR_GUIDANCE"]["diagnostic"]["kind"] == "out_of_bounds"
    assert payload["PREVIOUS_CANDIDATE"]["candidate"] is None
    assert payload["SOURCE"] == "void f(){}"
    assert payload["RESTART"]["policy"] == "bounded_restart_v1"
    assert payload["RESTART"]["failures"][0]["feedback"]["execution_failure"]["kind"] == "out_of_bounds"
    assert "matrix_repair_from_original_v1" not in prompt
    assert prompt.startswith("Failure to repair before benchmarking:")
    assert "Shadow bytes" not in prompt and "0x611" not in prompt
    # Never borrow verification from another manual revision of the same attempt.
    session["attempts"][0]["checked_revision"] = 0
    assert "Failure to repair before benchmarking:" not in generation_prompt(session)


def test_numeric_mismatch_is_not_sanitizer_memory_failure():
    feedback = {'validation_passed':False,'failure_stage':'sanitizer_correctness',
        'sanitizers':[{'config':'GCC ASan','cases':[{'case_id':'alias','valid':False,
            'counterexample':{'first_expected':'1','first_actual':'2'}}]}]}
    assert failure_details(feedback) is None
    repair = repair_guidance(feedback, {})
    assert repair['diagnostic']['kind'] == 'output_mismatch'
    assert repair['diagnostic']['failed_cases'][0]['case_id'] == 'alias'


def test_prompt_compacts_old_ast_and_conflicting_advice_but_keeps_complete_source():
    from Backend.generation_client import GenerationClient
    source = "void f(){/*" + "source-kept " * 50 + "*/}"
    loop = {"id": "loop", "line": 1, "induction": "row", "source": "duplicated-loop" * 100,
            "accesses": [{"index_expression": "i*lda+row", "inner_stride": 1,
                          "kind": "row_major", "index_ir": {"raw": "nested" * 1000}}]}
    session = {"source": source, "selected_loop": "loop", "evidence": {"loops": [loop]},
               "analysis": {"issues": [{"category_id": "PRAGMA_OMP04", "recommendation": "#pragma omp parallel for"},
                   {"category_id": "MATRIX_RESTRUCTURE", "recommendation": "Use independent rows",
                    "suggested_rewrite": "duplicated-source" * 1000}]},
               "attempts": [], "max_attempts": 20, "harness_contract": CONTRACT}
    payload = GenerationClient.prompt_data(generation_prompt(session))
    assert payload["SOURCE"] == source
    assert payload["SELECTED_LOOP"]["accesses"][0]["index_expression"] == "i*lda+row"
    assert "index_ir" not in str(payload) and "row_major" not in str(payload)
    assert "suggested_rewrite" not in str(payload) and "duplicated" not in str(payload)
    assert [r["category_id"] for r in payload["RECOMMENDATIONS"]] == ["MATRIX_RESTRUCTURE"]


def test_generation_transport_uses_and_records_repair_sampling_parameters():
    import json
    from Backend.config import Settings
    from Backend.generation_client import GenerationClient
    client = GenerationClient(Settings(llm_api_url="http://local/v1/chat/completions"))
    sent = []
    def reply(url, payload):
        sent.append(payload)
        return {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]}
    client._json = reply
    prompt = "Return only the required JSON object.\n" + json.dumps({"prompt_strategy": "matrix_repair_from_original_v1"})
    client.generate(prompt)
    assert sent[0]["temperature"] == GenerationClient.request_parameters(prompt)["temperature"] == 0.35
    assert "response_format" not in sent[0]
    assert GenerationClient.output_format(prompt) == "plain_cpp_v1"
    assert GenerationClient.request_parameters("ordinary prompt") == {"temperature": 0.15}


def test_patch_transport_and_application_do_only_model_provided_literal_edits():
    import json
    from Backend.config import Settings
    from Backend.generation_client import GenerationClient, PATCH_SCHEMA, PATCH_SYSTEM_PROMPT
    client = GenerationClient(Settings(llm_api_url="http://local/v1/chat/completions"))
    sent = []
    client._json = lambda url, payload: sent.append(payload) or {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]}
    client.generate("Return only the required JSON object.\n" + json.dumps({"prompt_strategy": "targeted_patch_v1"}))
    assert sent[0]["response_format"]["schema"] == PATCH_SCHEMA
    assert sent[0]["messages"][0]["content"] == PATCH_SYSTEM_PROMPT
    base = "if(empty || invalid) return;\nif(left < right || right < left){fallback();}"
    old = "if(left < right || right < left)"
    new = "if(left < right && right < left)"
    reply = {"raw_response": json.dumps({"explanation": "correct overlap", "edits": [{"search": old, "replacement": new}]}),
             "finish_reason": "stop", "usage": {}}
    parsed = GenerationClient.parse_patch(reply, base)
    assert parsed.function == base.replace(old, new)
    assert "empty || invalid" in parsed.function and parsed.patch_edits


def test_ambiguous_missing_and_truncated_model_patches_are_rejected():
    import json
    import pytest
    from Backend.generation_client import GenerationClient, GenerationError
    for search, finish in [("x", "stop"), ("absent", "stop"), ("x+x", "length")]:
        reply = {"raw_response": json.dumps({"explanation": "edit", "edits": [{"search": search, "replacement": "y"}]}),
                 "finish_reason": finish, "usage": {}}
        with pytest.raises(GenerationError):
            GenerationClient.parse_patch(reply, "x+x")
