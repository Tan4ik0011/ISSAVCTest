from Backend.app import _with_loop_evidence


def test_static_display_has_real_loop_extent_operations_and_dependencies(tmp_path):
    path = tmp_path / "kernel.cpp"
    path.write_text(
        """void f(float* a, const float* b, int n) {
  for(int i=0;i<n;++i) {
    a[i] = b[i] * 2.f;
  }
  for(int j=1;j<n;++j) {
    a[j] += a[j-1];
  }
}
""",
        encoding="utf-8",
    )
    result = _with_loop_evidence(path, {"metrics": []})
    loops = result["loop_evidence"]["loops"]
    assert [(loop["line"], loop["end_line"]) for loop in loops] == [(2, 4), (5, 7)]
    assert loops[0]["floating_point_operations"]["value"] == 1
    assert loops[1]["dependencies"]
    assert result["metrics"] == []


def test_optional_summary_failure_keeps_analysis_and_no_invented_loops(tmp_path):
    result = _with_loop_evidence(tmp_path / "missing.cpp", {"metrics": [{"value": 3}]})
    assert result["metrics"] == [{"value": 3}]
    assert result["loop_evidence"] == {"loops": [], "status": "unavailable"}
