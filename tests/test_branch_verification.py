import pytest

from Backend.branch_verification import branch_probe, coverage_summary
from Backend.benchmarker import BenchmarkEngine, _parse_kernel_sig
from Backend.llm_eval import _evidence_for_case, load_eval_corpus
from Backend.llm_plan import trusted_strategies


def kernel(operator=">"):
    return f"""void f(float* out, const float* in, int n, float threshold) {{
    for (int i = 0; i < n; ++i) {{
        if (in[i] {operator} threshold) out[i] = in[i]; else out[i] = -in[i];
    }}
}}"""


@pytest.mark.parametrize("operator", ["<", "<=", ">", ">=", "==", "!="])
def test_probe_instruments_baseline_only_and_prepares_threshold_inputs(operator):
    source = kernel(operator)
    sig = _parse_kernel_sig(source)
    probe = branch_probe(source, sig)
    assert probe is not None
    wrapper = BenchmarkEngine()._generate_wrapper(source, source, sig)
    assert f"if (__issavct_probe(in[i] {operator} threshold))" in wrapper
    assert "baseline_check::f(out_ref" in wrapper
    assert "baseline::f(out_baseline" in wrapper
    assert "std::nextafter(branch_threshold" in wrapper
    assert "quiet_NaN()" in probe.inputs()
    assert "std::signbit(left) != std::signbit(right)" in wrapper
    # Non-finite mismatches must retain the counterexample, not only increment
    # a count: repair feedback needs the affected buffer and both values.
    assert 'if (!std::isfinite(diff_val)) { record_mismatch("out", _i, left, right); continue; }' in wrapper
    assert " first_expected=" in wrapper and " first_actual=" in wrapper
    if operator == ">=":
        assert "k % 2 ? branch_low : branch_threshold" in probe.inputs()


def test_observed_coverage_requires_every_profile_and_detects_earlier_failure():
    cases = [dict(arguments=["33", "0", str(i)], valid=True,
                  branch_true=33 if i == 2 else 0 if i in (1, 3) else 16,
                  branch_false=0 if i == 2 else 33 if i in (1, 3) else 17)
             for i in range(1, 6)]
    assert coverage_summary(cases)["verified"]
    assert not coverage_summary(cases[:-1])["verified"]
    assert not coverage_summary([dict(cases[0], valid=False), *cases])["verified"]
    cases[3]["branch_false"] = 0
    assert not coverage_summary(cases)["verified"]


@pytest.mark.parametrize("replacement", ["in[i+1]", "in[i-1]", "i", "unknown", "n", "in[i] / 2.0f"])
def test_masked_plan_rejects_unproven_speculative_expression(replacement):
    case = next(c for c in load_eval_corpus() if c.case_id == "branching")
    source, evidence = _evidence_for_case(case)
    from dataclasses import replace
    # Keep the condition intact; replace only the true assignment.
    import re
    updated = re.sub(r"out\[i\]\s*=\s*[^;]+;", f"out[i] = {replacement};", evidence.source_code, count=1)
    assert trusted_strategies(source.replace(evidence.source_code, updated),
                              replace(evidence, source_code=updated), 3) == {}


def test_negative_zero_uses_sign_bit_not_subtraction():
    case = next(c for c in load_eval_corpus() if c.case_id == "branching")
    source, evidence = _evidence_for_case(case)
    code = next(iter(trusted_strategies(source, evidence, 3).values())).code
    assert "_mm256_xor_ps(_mm256_set1_ps(-0.0)" in code


def test_scalar_threshold_and_bias_are_distinct():
    case = next(c for c in load_eval_corpus() if c.case_id == "masked_branch_portable")
    source, _ = _evidence_for_case(case)
    sig = _parse_kernel_sig(source)
    wrapper = BenchmarkEngine()._generate_wrapper(source, source, sig)
    # Correctness inputs can override each scalar independently; timed inputs
    # keep the same distinct defaults for the original and candidate.
    arguments = (
        ", C_N, (argc > 5 ? std::strtod(argv[5], nullptr) : 1.5), "
        "(argc > 6 ? std::strtod(argv[6], nullptr) : 2.0));"
    )
    assert wrapper.count(arguments) == 2
    assert wrapper.count(", 10240, 1.5, 2.0);") == 2
    assert "branch_threshold = static_cast<double>(1.5);" in wrapper


def test_all_optimized_compilers_receive_full_boundary_matrix(monkeypatch):
    import Backend.benchmarker as module
    engine = BenchmarkEngine()
    monkeypatch.setattr(module, "_libclang_diagnostics", lambda _: [])
    monkeypatch.setattr(module.shutil, "which", lambda n: "/usr/bin/" + n)
    calls = []

    def compile_and_run(code, config, compiler, **kwargs):
        args = kwargs["run_arguments"]
        calls.append(config.name)
        assert ["9", "0", "3"] in args  # equality + tail
        assert ["33", "4", "4"] in args  # overlapping alternating input
        assert ["8", "0", "5"] in args  # special SIMD lanes
        return {"config": config.name, "valid": True, "branch_coverage": {"verified": True}}

    monkeypatch.setattr(engine, "_compile_and_run", compile_and_run)
    assert engine.run(kernel(), kernel())["branch_coverage"]["verified"]
    assert {"GCC -O3", "Clang -O3"} <= set(calls)
