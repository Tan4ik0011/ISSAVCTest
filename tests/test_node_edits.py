import copy
import hashlib
import json

import pytest

from eval.tsvc151 import node_edits


def _previous(code="// π stays\nint j = 0;\na[j] = a[j] + b[j];\nx[j] = c[j];\n"):
    return {
        "patch_id": "a" * 64,
        "candidate_sha256": "b" * 64,
        "request": {
            "claim": "Retain the saved claim exactly",
            "region_id": "c" * 24,
            "replacement": code,
            "headers": ["<cmath>"],
            "inputs": [{"n": 40, "arrays": {"a": "80000000"}}],
        },
    }


def _target(previous, code, kind="expression"):
    replacement = previous["request"]["replacement"].encode("utf-8")
    start = replacement.index(code.encode("utf-8"))
    return {
        "kind": kind,
        "start_byte": start,
        "end_byte": start + len(code.encode("utf-8")),
        "code": code,
        "cursor_kind": "BINARY_OPERATOR",
        "selection_basis": "clang_ast",
    }


def _catalog(previous):
    return node_edits.build_catalog(
        previous,
        [
            _target(previous, "int j = 0;", "statement"),
            _target(previous, "a[j] = a[j] + b[j];", "statement"),
            _target(previous, "a[j] + b[j]"),
            _target(previous, "c[j]"),
        ],
    )


def _id(catalog, code):
    return next(row["target_id"] for row in catalog["targets"] if row["code"] == code)


def _action(catalog, edits=None, **overrides):
    return {
        "action": "revise",
        "patch_id": "current",
        "edits": edits
        if edits is not None
        else [{"target_id": _id(catalog, "a[j] + b[j]"), "code": "b[j] + a[j]"}],
        "reason": "Use the complete selected expression",
        **overrides,
    }


def test_node_edit_accepts_over_384_characters_and_preserves_other_bytes():
    previous = _previous()
    before = copy.deepcopy(previous)
    catalog = _catalog(previous)
    new_code = "(a[j] + b[j])" + " /* exact model bytes */" * 25
    assert len(new_code) > 384
    action = node_edits.parse_action(
        json.dumps(
            _action(
                catalog,
                [
                    {"target_id": _id(catalog, "a[j] + b[j]"), "code": new_code},
                ],
            )
        )
    )

    request, revision = node_edits.apply_edit(previous, catalog, action)

    assert request == {
        **before["request"],
        "replacement": before["request"]["replacement"].replace("a[j] + b[j]", new_code),
    }
    assert previous == before
    assert revision["parent_patch_id"] == previous["patch_id"]
    assert revision["parent_candidate_sha256"] == previous["candidate_sha256"]
    assert revision["edits"][0]["code"] == new_code
    assert revision["edits"][0]["old_code"] == "a[j] + b[j]"
    request["inputs"][0]["arrays"]["a"] = "00000000"
    assert previous == before


def test_edits_use_simultaneous_utf8_byte_ranges_and_exact_model_text():
    previous = _previous("// π\na[j] = α + β;\nx[j] = γ;\n")
    catalog = node_edits.build_catalog(
        previous,
        [
            _target(previous, "α + β"),
            _target(previous, "γ"),
        ],
    )
    action = _action(
        catalog,
        [
            {"target_id": _id(catalog, "γ"), "code": "α + β"},
            {"target_id": _id(catalog, "α + β"), "code": "  β + α  "},
        ],
    )
    request, revision = node_edits.apply_edit(previous, catalog, action)
    assert request["replacement"] == "// π\na[j] =   β + α  ;\nx[j] = α + β;\n"
    assert (
        revision["replacement_sha256"]
        == hashlib.sha256(request["replacement"].encode("utf-8")).hexdigest()
    )


def test_catalog_ids_are_stable_for_binding_and_change_with_saved_patch():
    previous = _previous()
    targets = [_target(previous, "a[j] + b[j]"), _target(previous, "c[j]")]
    catalog = node_edits.build_catalog(previous, targets)
    reordered = node_edits.build_catalog(previous, list(reversed(targets)))
    assert catalog == reordered
    assert (
        catalog["replacement_sha256"]
        == hashlib.sha256(previous["request"]["replacement"].encode("utf-8")).hexdigest()
    )
    for key in ("patch_id", "candidate_sha256"):
        changed = {**previous, key: "d" * 64}
        new_catalog = node_edits.build_catalog(changed, targets)
        assert {r["target_id"] for r in catalog["targets"]}.isdisjoint(
            {r["target_id"] for r in new_catalog["targets"]}
        )


@pytest.mark.parametrize(
    "change",
    [
        {"kind": "token"},
        {"start_byte": True},
        {"start_byte": -1},
        {"end_byte": 999999},
        {"code": "a[j]"},
        {"target_id": "made-up"},
    ],
)
def test_catalog_rejects_unbound_or_inexact_target_rows(change):
    previous = _previous()
    row = {**_target(previous, "a[j] + b[j]"), **change}
    with pytest.raises(ValueError):
        node_edits.build_catalog(previous, [row])


def test_catalog_rejects_partial_utf8_character_offsets():
    previous = _previous("a[j] = π;")
    row = _target(previous, "π")
    row["end_byte"] -= 1
    with pytest.raises(ValueError, match="UTF-8|exact"):
        node_edits.build_catalog(previous, [row])


def test_catalog_rejects_384_character_crop_of_complete_native_node():
    expression = "a[j]" + " + b[j]" * 70
    previous = _previous("x[j] = " + expression + ";")
    target = _target(previous, expression)
    assert len(target["code"]) > 384
    with pytest.raises(ValueError, match="exact"):
        node_edits.build_catalog(previous, [{**target, "code": target["code"][:384]}])
    catalog = node_edits.build_catalog(previous, [target])
    request, _ = node_edits.apply_edit(
        previous,
        catalog,
        _action(
            catalog,
            [
                {"target_id": _id(catalog, expression), "code": "a[j]"},
            ],
        ),
    )
    assert request["replacement"] == "x[j] = a[j];"


def test_four_adjacent_targets_are_applied_at_original_byte_offsets():
    previous = _previous("abcd")
    catalog = node_edits.build_catalog(
        previous, [_target(previous, char) for char in "abcd"]
    )
    action = _action(
        catalog,
        [{"target_id": _id(catalog, char), "code": char * 2} for char in reversed("abcd")],
    )
    request, _ = node_edits.apply_edit(previous, catalog, action)
    assert request["replacement"] == "aabbccdd"


@pytest.mark.parametrize("field", ["patch_id", "candidate_sha256", "replacement"])
def test_apply_rejects_catalog_for_a_stale_patch_candidate_or_replacement(field):
    previous = _previous()
    catalog = _catalog(previous)
    changed = copy.deepcopy(previous)
    if field == "replacement":
        changed["request"][field] += " "
    else:
        changed[field] = "d" * 64
    with pytest.raises(ValueError, match="binding|current|stale"):
        node_edits.apply_edit(changed, catalog, _action(catalog))


def test_apply_rejects_stale_target_even_when_patch_id_uses_current_alias():
    previous = _previous()
    stale = _catalog({**previous, "patch_id": "d" * 64})
    current = _catalog(previous)
    with pytest.raises(ValueError, match="target"):
        node_edits.apply_edit(previous, current, _action(stale))


def test_apply_rejects_explicit_wrong_patch_id_and_accepts_exact_current_id():
    previous = _previous()
    catalog = _catalog(previous)
    with pytest.raises(ValueError, match="patch_id"):
        node_edits.apply_edit(previous, catalog, _action(catalog, patch_id="d" * 64))
    request, _ = node_edits.apply_edit(
        previous, catalog, _action(catalog, patch_id=previous["patch_id"])
    )
    assert "b[j] + a[j]" in request["replacement"]


@pytest.mark.parametrize(
    "codes",
    [
        ["a[j] + b[j]", "a[j] + b[j]"],
        ["a[j] = a[j] + b[j];", "a[j] + b[j]"],
    ],
)
def test_apply_rejects_duplicate_and_nested_overlapping_targets(codes):
    previous = _previous()
    catalog = _catalog(previous)
    edits = [{"target_id": _id(catalog, code), "code": "other[j]"} for code in codes]
    with pytest.raises(ValueError, match="overlap|duplicate"):
        node_edits.apply_edit(previous, catalog, _action(catalog, edits))


def test_one_unchanged_edit_rejects_whole_multi_edit_response():
    previous = _previous()
    catalog = _catalog(previous)
    before = copy.deepcopy(previous)
    edits = [
        {"target_id": _id(catalog, "c[j]"), "code": "d[j]"},
        {"target_id": _id(catalog, "a[j] + b[j]"), "code": "a[j] + b[j]"},
    ]
    with pytest.raises(ValueError, match="unchanged|change"):
        node_edits.apply_edit(previous, catalog, _action(catalog, edits))
    assert previous == before


def test_complete_statement_can_be_replaced_with_explicit_null_statement():
    previous = _previous()
    catalog = _catalog(previous)
    request, _ = node_edits.apply_edit(
        previous,
        catalog,
        _action(
            catalog,
            [
                {"target_id": _id(catalog, "int j = 0;"), "code": ";"},
            ],
        ),
    )
    assert request["replacement"].startswith("// π stays\n;\n")


@pytest.mark.parametrize(
    "update",
    [
        {"headers": []},
        {"inputs": []},
        {"claim": "new claim"},
        {"original": "source"},
        {"replacement": "all code"},
        {"reason": ""},
        {"reason": "r" * 701},
        {"patch_id": "invented"},
        {"edits": []},
        {"edits": [{"old": "x" * 384, "new": "x"}]},
        {"edits": [{"target_id": "E" + "a" * 24, "code": "a", "old": "x"}]},
        {"edits": [{"target_id": "E" + "a" * 24, "code": ""}]},
        {"edits": [{"target_id": "E" + "a" * 24, "code": "  "}]},
        {"edits": [{"target_id": "E" + "a" * 24, "code": 42}]},
        {"edits": [{"target_id": "E" + "a" * 24, "code": "x"}] * 5},
    ],
)
def test_parse_rejects_partial_old_protocol_and_forbidden_or_invalid_fields(update):
    catalog = _catalog(_previous())
    with pytest.raises(ValueError):
        node_edits.parse_action(json.dumps(_action(catalog, **update)))


@pytest.mark.parametrize(
    "text",
    [
        "{}",
        "[]",
        '{"action":"finish","reason":"done"',
        '```json\n{"action":"finish","reason":"done"}\n```',
        '{"action":"finish","reason":"done"} trailing',
        '{"action":"finish","reason":"done","reason":"different"}',
        '{"action":"finish","reason":NaN}',
        '{"action":"analyze","reason":"done"}',
    ],
)
def test_parse_rejects_incomplete_ambiguous_or_non_json_responses(text):
    with pytest.raises(ValueError):
        node_edits.parse_action(text)


@pytest.mark.parametrize("finish_reason", ["length", "content_filter", "tool_calls"])
def test_parse_rejects_truncated_response_even_when_json_is_valid(finish_reason):
    text = '{"action":"finish","reason":"done"}'
    with pytest.raises(ValueError, match="finish|complete|truncat"):
        node_edits.parse_action(text, finish_reason=finish_reason)


def test_finish_action_is_parsed_without_synthesizing_edits_or_changing_code():
    value = {"action": "finish", "reason": "No safe complete-node correction"}
    assert node_edits.parse_action(json.dumps(value), finish_reason="stop") == value
    previous = _previous()
    with pytest.raises(ValueError, match="revise"):
        node_edits.apply_edit(previous, _catalog(previous), value)


def test_oversized_payload_and_result_are_rejected_whole():
    previous = _previous()
    catalog = _catalog(previous)
    oversized = _action(
        catalog,
        [
            {"target_id": _id(catalog, "a[j] + b[j]"), "code": "x" * 100001},
        ],
    )
    with pytest.raises(ValueError, match="bounded|payload|100000"):
        node_edits.parse_action(json.dumps(oversized))
    too_long_result = _action(
        catalog,
        [
            {"target_id": _id(catalog, "a[j] + b[j]"), "code": "x" * 16000},
        ],
    )
    parsed = node_edits.parse_action(json.dumps(too_long_result))
    with pytest.raises(ValueError, match="16000|long|limit"):
        node_edits.apply_edit(previous, catalog, parsed)
    assert previous["request"]["replacement"].endswith("x[j] = c[j];\n")


def test_apply_revalidates_action_and_catalog_without_trusting_call_order():
    previous = _previous()
    catalog = _catalog(previous)
    with pytest.raises(ValueError):
        node_edits.apply_edit(previous, catalog, _action(catalog, headers=[]))
    forged = copy.deepcopy(catalog)
    forged["targets"][0]["code"] = "other"
    with pytest.raises(ValueError, match="exact|target"):
        node_edits.apply_edit(previous, forged, _action(catalog))


def test_schema_places_edits_before_reason_and_has_no_per_code_length_cap():
    response_format = node_edits.response_format()
    assert response_format["type"] == "json_object"
    schema = response_format["schema"]
    assert schema == node_edits.action_schema()
    revise = next(
        s for s in schema["oneOf"] if s["properties"]["action"]["const"] == "revise"
    )
    properties = revise["properties"]
    assert list(properties).index("edits") < list(properties).index("reason")
    assert properties["edits"]["maxItems"] == 4
    assert "maxLength" not in properties["edits"]["items"]["properties"]["code"]
    assert properties["edits"]["items"]["additionalProperties"] is False
    assert revise["additionalProperties"] is False


def test_schema_enumerates_current_target_ids_and_supports_empty_catalog_finish():
    catalog = _catalog(_previous())
    schema = node_edits.response_format(catalog)["schema"]
    ids = schema["oneOf"][0]["properties"]["edits"]["items"]["properties"]["target_id"][
        "enum"
    ]
    assert ids == [row["target_id"] for row in catalog["targets"]]
    catalog["targets"] = []
    assert node_edits.action_schema(catalog)["oneOf"][0]["properties"]["action"] == {
        "const": "finish"
    }
