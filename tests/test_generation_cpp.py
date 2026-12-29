import json

import pytest

from Backend.config import Settings
from Backend.generation_client import GenerationClient, GenerationError, SCHEMA


FUNCTION = "void f(double* a, int n) { for (int i=0; i<n; ++i) a[i] += 1.0; }"


def reply(raw, finish_reason="stop"):
    return {"raw_response": raw, "finish_reason": finish_reason, "usage": {"completion_tokens": 40}}


@pytest.mark.parametrize("task", ["generate_candidate", "repair_failed_candidate", "restart_from_source"])
def test_vector_search_system_message_requires_simd_through_generation_repair_and_restart(task):
    payload = {"MODEL_INTERFACE": "cpp_dialogue_v1", "SEARCH_OBJECTIVE": "vectorized_transformation",
               "TASK": task, "SOURCE": FUNCTION,
               "PREVIOUS_CANDIDATE": {"candidate": FUNCTION, "feedback": {"validation_passed": False}}}
    prompt = GenerationClient.format_prompt("Generate. ", payload)
    messages = GenerationClient.messages(prompt)
    system = messages[0]["content"]
    assert messages[0]["role"] == "system"
    assert "requires a real packed SIMD" in system
    assert "Explicit SIMD is optional" not in system
    assert "correctness takes priority" in system
    assert "Do not add restrict, alignment assumptions, FMA, reassociation, fast-math" in system
    assert "exact signature" in system
    payload["SEARCH_OBJECTIVE"] = "correct_transformation"
    scalar_prompt = GenerationClient.format_prompt("Generate. ", payload)
    assert "Explicit SIMD is optional" in GenerationClient.messages(scalar_prompt)[0]["content"]


@pytest.mark.parametrize("dtype,suffix,load,store,cast", [
    ("float", "ps", "_mm256_loadu_ps(a)", "_mm256_storeu_ps(a, result)", "_mm256_castps128_ps256"),
    ("double", "pd", "_mm256_loadu_pd(a)", "_mm256_storeu_pd(a, result)", "_mm256_castpd128_pd256"),
    ("int", "si256", "_mm256_loadu_si256((const __m256i*)a)", "_mm256_storeu_si256((__m256i*)a, result)", "_mm256_castsi128_si256"),
])
def test_standard_extract_insert_macros_are_accepted_as_pure_simd(dtype, suffix, load, store, cast):
    from Backend.candidate_patch import validate_candidate
    original = f"void f({dtype}* a, int n) {{ for(int i=0;i<n;++i) a[i] = a[i]; }}"
    extract = "_mm256_extracti128_si256" if dtype == "int" else f"_mm256_extractf128_{suffix}"
    insert = "_mm256_inserti128_si256" if dtype == "int" else f"_mm256_insertf128_{suffix}"
    candidate = f"""#include <immintrin.h>
    void f({dtype}* a, int n) {{
        if (n >= 8) {{
            auto v = {load};
            auto low = {extract}(v, 0);
            auto high = {extract}(v, 1);
            auto result = {cast}(low);
            result = {insert}(result, high, 1);
            {store};
        }}
    }}"""
    assert validate_candidate(original, candidate) == []


@pytest.mark.parametrize("body", ["std::strlen((const char*)a)", "__builtin_trap()", "__builtin_popcount(n)"])
def test_intrinsic_macro_support_does_not_allow_other_compiler_calls(body):
    from Backend.candidate_patch import PatchRejected, validate_candidate
    original = "void f(float* a, int n) { for(int i=0;i<n;++i) a[i] += 1.0f; }"
    with pytest.raises(PatchRejected):
        validate_candidate(original, "#include <cstring>\nvoid f(float* a,int n){" + body + ";}")


@pytest.mark.parametrize("fenced", [False, True])
def test_cpp_is_unwrapped_without_rewriting_function_or_inventing_explanation(fenced):
    code = "// generated function\n#include <immintrin.h>\n#include <cstddef>\n" + FUNCTION
    raw = "```cpp\n" + code + "\n```" if fenced else code
    parsed = GenerationClient.parse_cpp(reply(raw))
    assert parsed.raw_response == raw
    assert parsed.headers == ["immintrin.h", "cstddef"]
    assert parsed.function.endswith(FUNCTION) and "#include" not in parsed.function
    assert parsed.explanation == "" and parsed.usage == {"completion_tokens": 40}


@pytest.mark.parametrize("raw", [
    "{broken", "", "Here is your answer:\n" + FUNCTION, FUNCTION + "\nThis is faster.",
    FUNCTION + "\nvoid g() {}", "int global;\n" + FUNCTION,
    "#include <fstream>\n" + FUNCTION, "#define LANES 4\n" + FUNCTION,
    "#pragma GCC optimize(3)\n" + FUNCTION, '#include "immintrin.h"\n' + FUNCTION,
    "void f(double* a, int n) {\n#include <cstddef>\n a[0]=1; }",
    FUNCTION + "\n#include <cstddef>", "```cpp\n" + FUNCTION + "\n```\nExtra explanation",
    json.dumps({"replacement_function": FUNCTION, "required_headers": [], "explanation": ""}),
])
def test_cpp_rejects_extra_text_declarations_or_directives_instead_of_extracting_a_fragment(raw):
    with pytest.raises(GenerationError):
        GenerationClient.parse_cpp(reply(raw))


def test_truncated_cpp_is_not_accepted_even_if_last_function_looks_complete():
    with pytest.raises(GenerationError, match="оборван"):
        GenerationClient.parse_cpp(reply(FUNCTION, "length"))


def test_native_compile_errors_remain_available_for_repair_feedback():
    parsed = GenerationClient.parse_cpp(reply("void f(double* a, int n) { a[0] = missing_name; }"))
    assert "missing_name" in parsed.function


def test_plain_cpp_request_has_no_json_grammar_and_repair_request_retains_it():
    client = GenerationClient(Settings(llm_provider="llama_cpp", llm_api_url="http://model/v1/chat/completions"))
    sent = []
    def post(url, payload):
        sent.append(payload)
        return {"choices": [{"message": {"content": FUNCTION}, "finish_reason": "stop"}]}
    client._json = post
    payload = {"prompt_strategy": "qwen-input-evidence-v7", "TASK": "generate_candidate", "generation_seed": 1001, "SOURCE": FUNCTION}
    prompt = client.format_prompt("Generate. ", payload)
    client.generate(prompt)
    assert len(sent) == 1 and "response_format" not in sent[0]
    assert sent[0]["temperature"] == .15 and sent[0]["seed"] == 1001
    assert client.response_schema(prompt) is None and client.output_format(prompt) == "plain_cpp_v1"
    assert "required JSON object" not in sent[0]["messages"][-1]["content"]
    payload.update(TASK="repair_failed_candidate", PREVIOUS_CANDIDATE={"candidate": FUNCTION, "feedback": {"failure_stage": "compile"}})
    prompt = client.format_prompt("Repair. ", payload)
    client.generate(prompt)
    schema = sent[1]["response_format"]["schema"]
    assert schema["properties"]["edits"]["minItems"] == 0
    assert client.output_format(prompt) == "automatic_line_patch_v1"
    assert len(sent[1]["messages"]) == 4


def test_saved_legacy_json_and_prompt_can_still_be_read_explicitly():
    old = {"replacement_function": FUNCTION, "required_headers": [], "explanation": "old explanation"}
    assert GenerationClient.parse(reply(json.dumps(old))).explanation == old["explanation"]
    prompt = "Return only the required JSON object.\n" + json.dumps({"generation_seed": 1001})
    assert GenerationClient.prompt_data(prompt) == {"generation_seed": 1001}
    assert set(SCHEMA["required"]) == set(old)


def test_cpp_dialogue_uses_exact_code_and_observed_failure_without_json_repairs():
    from Backend.repair_context import prepare_task
    data = {"MODEL_INTERFACE":"cpp_dialogue_v1", "prompt_strategy":"qwen-input-evidence-v8",
        "SOURCE":FUNCTION,"generation_seed":1001,"attempt":3,
        "CONTRACT":{"alias_policy":"overlap permitted"},
        "PREVIOUS_CANDIDATE":{"candidate":FUNCTION,"explanation":"FALSE PROOF",
            "feedback":{"validation_passed":False,"failure_stage":"sanitizer_correctness",
                "failed_cases":[{"case_id":"alias","counterexample":{"first_expected":"3","first_actual":"2"},
                    "replay":{"pointers":{"a":{"buffer_id":"x","offset_elements":1},
                        "b":{"buffer_id":"x","offset_elements":0}}}}]}}}
    instruction = prepare_task(data)
    prompt = GenerationClient.format_prompt(instruction,data)
    messages = GenerationClient.messages(prompt)
    assert data["TASK"]=="repair_failed_candidate" and "NUMBERED_CANDIDATE" not in data
    assert [m['role'] for m in messages]==['system','user','assistant','user']
    assert messages[2]['content']==FUNCTION
    assert "b = a - 1 elements" in messages[-1]['content']
    assert "output_mismatch" in messages[-1]['content'] and "first_expected" in messages[-1]['content']
    assert "FALSE PROOF" not in str(messages) and "start_line" not in str(messages)
    assert GenerationClient.response_schema(prompt) is None
    assert GenerationClient.request_parameters(prompt)=={"temperature":.15,"seed":1003}


def test_new_dialogue_does_not_discard_current_checked_base_or_manual_note():
    data={"MODEL_INTERFACE":"cpp_dialogue_v1","SOURCE":FUNCTION,"CONTRACT":{},
        "USER_NOTE":"change only the guard", "TASK":"generate_candidate",
        "PREVIOUS_CANDIDATE":{"candidate":FUNCTION+" // current"}}
    messages=GenerationClient.messages(GenerationClient.format_prompt("",data))
    assert FUNCTION+" // current" in messages[-1]['content']
    assert "change only the guard" in messages[-1]['content']


def test_checked_scalar_feedback_keeps_vectorization_objective_failure():
    from Backend.evidence_study import summary_feedback
    from Backend.loop_evidence import compact_feedback
    feedback={'validation_passed':True,'vectorization_decision':{'eligible':False,
        'baseline_packed_data_operations':0,'candidate_packed_data_operations':0},'results':[]}
    assert compact_feedback(feedback)['vectorization_decision']==feedback['vectorization_decision']
    assert summary_feedback(feedback)['vectorization_decision']==feedback['vectorization_decision']


def test_early_native_parse_failure_reaches_repair_messages_without_mutating_report():
    from Backend.loop_evidence import compact_feedback
    from Backend.repair_context import prepare_task
    native={'success':False,'failure_stage':'parse_candidate',
            'error':"line 9: no member named 'min' in namespace 'std'"}
    feedback=compact_feedback(native)
    assert feedback['validation_passed'] is False and 'validation_passed' not in native
    data={'MODEL_INTERFACE':'cpp_dialogue_v1','SOURCE':FUNCTION,
          'PREVIOUS_CANDIDATE':{'candidate':FUNCTION,'feedback':feedback}}
    prepare_task(data)
    assert data['TASK']=='repair_failed_candidate'
    message=GenerationClient.messages(GenerationClient.format_prompt('',data))[-1]['content']
    assert native['error'] in message and 'parse_candidate' in message


def test_reasoning_is_saved_separately_and_only_final_code_is_parsed():
    client=GenerationClient(Settings(llm_api_url="http://model/v1/chat/completions"))
    client._json=lambda url,payload:{"choices":[{"message":{"content":FUNCTION,
        "reasoning_content":"Separate diagnostic analysis"},"finish_reason":"stop"}]}
    prompt=client.format_prompt("",{"MODEL_INTERFACE":"cpp_dialogue_v1","SAMPLING_PROFILE":"qwen_thinking",
        "generation_seed":1001,"attempt":2})
    generated=client.generate(prompt)
    parsed=client.parse_cpp(generated)
    assert parsed.function==FUNCTION and parsed.reasoning_content=="Separate diagnostic analysis"
    assert parsed.raw_response==FUNCTION and parsed.explanation==""
    assert client.request_parameters(prompt)=={"temperature":.6,"top_p":.95,"top_k":20,"min_p":0.0,
        "presence_penalty":0.0,"repeat_penalty":1.0,"seed":1002}


@pytest.mark.parametrize("invalid", ["unknown", "qwen_thinking"])
def test_sampling_profile_is_validated_and_cannot_target_openai(monkeypatch,invalid):
    monkeypatch.setenv("GENERATION_SAMPLING_PROFILE",invalid)
    monkeypatch.setenv("LLM_PROVIDER","openai")
    with pytest.raises(ValueError):
        Settings.from_env()
