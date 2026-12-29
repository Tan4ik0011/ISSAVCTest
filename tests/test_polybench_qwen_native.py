from pathlib import Path

from eval import polybench_qwen_native as native


def test_medium_failure_is_feedback_and_updates_raw_correctness(tmp_path, monkeypatch):
    corpus = tmp_path / "corpus"
    (corpus / "utilities").mkdir(parents=True)
    (corpus / "utilities/polybench.c").write_text(
        "static double rtclock()\n{ return 0;\n}\n"
    )
    source = corpus / "2mm.c"
    source.write_text("source")
    candidate = tmp_path / "candidate.c"
    candidate.write_text("candidate")
    output = tmp_path / "native"

    def case(_root, folder, name, _candidates):
        (folder / name / "gcc").mkdir(parents=True)
        return {
            "case": name,
            "correct_for_tested_inputs": True,
            "compilers": [{"compiler": "gcc", "correctness": []}],
        }

    def compile_failure(*_args, **_kwargs):
        raise RuntimeError("MEDIUM source or candidate failed")

    monkeypatch.setattr(native.base, "run_case", case)
    monkeypatch.setattr(native.base, "compile_source", compile_failure)
    monkeypatch.setattr(native.base, "discover", lambda *_: source)
    result = native.run(corpus, "2mm", candidate, output)
    assert result["correctness_passed"] is False
    import json

    raw = json.loads(Path(result["raw_case_result"]).read_text())
    assert raw["correct_for_tested_inputs"] is False
    failure = raw["compilers"][0]["correctness"][0]
    assert failure["stage"] == "MEDIUM_correctness" and failure["passed"] is False
