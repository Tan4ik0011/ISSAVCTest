from eval.polybench_action_schema import response_format


def test_initial_schema_only_allows_hypothesis_without_tool_result_fields():
    schema = response_format(
        hypothesis_done=False, available={}, tools_left=3, checks_left=2, listed=False
    )["schema"]
    assert schema["properties"]["action"]["const"] == "hypothesis"
    assert schema["additionalProperties"] is False


def test_available_tool_id_is_enum_and_hypothesis_cannot_repeat():
    schema = response_format(
        hypothesis_done=True,
        available={"supplied-id": {}},
        tools_left=2,
        checks_left=1,
        listed=True,
    )["schema"]
    options = {o["properties"]["action"]["const"]: o for o in schema["anyOf"]}
    assert set(options) == {"finish", "generate", "check_generated"}
    assert options["check_generated"]["properties"]["proposal_id"]["enum"] == [
        "supplied-id"
    ]
    assert all(o["additionalProperties"] is False for o in options.values())


def test_exhausted_tools_only_permit_finish_and_do_not_allow_self_certification():
    schema = response_format(
        hypothesis_done=True, available={}, tools_left=0, checks_left=0, listed=False
    )["schema"]
    assert schema["properties"]["action"]["const"] == "finish"
    assert set(schema["properties"]) == {"action", "reason"}
