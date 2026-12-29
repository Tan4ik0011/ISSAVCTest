"""The catalog keeps expert choices visible while filtering ordinary choices."""

from Backend.pattern_service import list_patterns


def test_catalog_marks_fixed_element_without_hiding_other_templates():
    source = """void kernel(float* a, const float* b, int n) {
    for (int i = 0; i < n; ++i) { a[i] = a[n/2] + b[i]; }
}
"""
    result = list_patterns(source)
    patterns = {item["template_id"]: item for item in result["patterns"]}

    assert result["status"] == "ok"
    assert len(patterns) == 6
    assert patterns["split_fixed_element.v1"]["applicable"] is True
    assert patterns["split_fixed_element.v1"]["plan_count"] == 1
    assert all(not item["applicable"] for key, item in patterns.items()
               if key != "split_fixed_element.v1")


def test_catalog_retains_expert_templates_for_invalid_source():
    result = list_patterns("void broken( {")

    assert result["status"] == "unsupported_source"
    assert len(result["patterns"]) == 6
    assert all(not item["applicable"] for item in result["patterns"])
