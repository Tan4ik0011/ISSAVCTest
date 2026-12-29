from Backend.atomic_json import write_json
from eval.tsvc151.cpp_probe_evaluation import evaluate


def test_transport_failure_does_not_qualify_as_native_check(tmp_path):
    write_json(tmp_path / "pilot.json", {"tasks": [{"case": "s271", "directory": "s271"}]})
    folder = tmp_path / "s271"
    write_json(folder / "state.json", {"status": "running"})
    write_json(
        folder / "results.json",
        [
            {
                "turn": 0,
                "action": "hypothesis",
                "dispatched": True,
                "result": {"status": "counterexample", "executed": True},
            },
            {
                "turn": 1,
                "action": "candidate",
                "dispatched": True,
                "result": {"status": "generated_transport_failure"},
            },
        ],
    )
    result = evaluate(tmp_path)
    assert result["cases"][0]["candidate_proposals"] == 1
    assert result["reached_real_native_check_after_probe"] == 0
    assert result["ready_for_larger_study"] is False


def test_materialized_checked_candidate_is_separate_from_numerical_success(tmp_path):
    write_json(tmp_path / "pilot.json", {"tasks": [{"case": "s271", "directory": "s271"}]})
    folder = tmp_path / "s271"
    write_json(folder / "state.json", {"status": "running"})
    write_json(
        folder / "results.json",
        [
            {
                "turn": 0,
                "action": "hypothesis",
                "dispatched": True,
                "result": {"status": "counterexample", "executed": True},
            },
            {
                "turn": 1,
                "action": "candidate",
                "dispatched": True,
                "result": {"status": "public_correctness_failed", "public_passed": False},
            },
        ],
    )
    write_json(folder / "turn-001/native/summary.json", {"status": "public_failed"})
    (folder / "turn-001/candidate.cpp").write_text("code")
    result = evaluate(tmp_path)
    assert result["reached_real_native_check_after_probe"] == 1
    assert result["cases"][0]["numeric_passes"] == 0
