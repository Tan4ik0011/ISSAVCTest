import os
import shutil
import subprocess
from unittest.mock import Mock

import pytest

import Backend.benchmarker as benchmarker_module
from Backend.benchmarker import (
    BenchmarkEngine,
    BenchmarkPolicyError,
    BenchmarkStageError,
    CompilerConfig,
    _parse_kernel_sig,
    validate_benchmark_source,
)
from Backend.vector_verification_matrix import (
    FloatingPointPolicy,
    default_vector_verification_matrix,
)

VALID_KERNEL = """
void process(double* source, double* dest, int width, int height) {
    for (int i = 0; i < width * height; ++i) {
        dest[i] = source[i] * 2.0;
    }
}
"""


@pytest.mark.parametrize(
    ("phase", "measure_performance", "stage"),
    [
        ("compile", True, "compile"),
        ("translation_unit", False, "compile"),
        ("execute", True, "execute"),
        ("execute", False, "sanitizer"),
    ],
)
def test_native_timeouts_retain_the_failed_stage(
    monkeypatch, phase, measure_performance, stage
) -> None:
    engine = BenchmarkEngine()
    timed_out = Mock(returncode=-1, pid=12345)
    timed_out.communicate.side_effect = [
        subprocess.TimeoutExpired("mock process", 20),
        ("", ""),
    ]
    compiled = Mock(returncode=0)
    compiled.communicate.return_value = ("", "")
    processes = iter([compiled, timed_out] if phase == "execute" else [timed_out])
    monkeypatch.setattr(
        benchmarker_module.subprocess, "Popen", lambda *_args, **_kwargs: next(processes)
    )
    kill_group = Mock()
    monkeypatch.setattr(benchmarker_module.os, "killpg", kill_group, raising=False)
    config = CompilerConfig("mock GCC", "g++", ("-O3",))

    with pytest.raises(BenchmarkStageError) as caught:
        engine._compile_and_run(
            "int main() { return 0; }", config, "g++",
            run_arguments=[["40", "0"]], run_case_ids=["timeout_case"],
            measure_performance=measure_performance,
            translation_units=[{"code": "int value;", "flags": ()}]
            if phase == "translation_unit" else None,
        )

    assert caught.value.stage == stage
    assert "timeout" in str(caught.value)
    if phase == "execute":
        assert caught.value.details["case_id"] == "timeout_case"
        assert caught.value.details["arguments"] == ["40", "0"]
        assert caught.value.details["config"] == config.name
    if os.name == "posix":
        kill_group.assert_called_once()
    else:
        timed_out.kill.assert_called_once()
    assert timed_out.communicate.call_count == 2


@pytest.mark.parametrize("phase", ["compile", "execute"])
def test_existing_native_stage_errors_are_preserved(monkeypatch, phase) -> None:
    engine = BenchmarkEngine()
    failure = BenchmarkStageError(
        "infrastructure", "runner unavailable", details={"cause": "test"}
    )
    calls = 0

    def run_process(*args, **_kwargs):
        nonlocal calls
        calls += 1
        if phase == "compile" or calls == 2:
            raise failure
        return subprocess.CompletedProcess(args[0], 0, stdout="", stderr="")

    monkeypatch.setattr(engine, "_run_process", run_process)
    with pytest.raises(BenchmarkStageError) as caught:
        engine._compile_and_run(
            "int main() { return 0; }", CompilerConfig("mock GCC", "g++", ()), "g++",
            run_arguments=[["40"]], run_case_ids=["case"], measure_performance=False,
        )
    assert caught.value is failure


def test_valid_kernel_passes_policy() -> None:
    validate_benchmark_source(VALID_KERNEL)


def test_simd_pragma_is_allowed() -> None:
    source = VALID_KERNEL.replace(
        "    for (int i", "    #pragma omp simd\n    for (int i"
    )
    validate_benchmark_source(source)


def test_compound_omp_pragma_is_allowed() -> None:
    source = VALID_KERNEL.replace(
        "    for (int i", "    #pragma omp parallel for simd\n    for (int i"
    )
    validate_benchmark_source(source)


def test_omp_reduction_pragma_is_allowed() -> None:
    source = VALID_KERNEL.replace(
        "    for (int i", "    #pragma omp simd reduction(+:sum)\n    for (int i"
    )
    validate_benchmark_source(source)


def test_trusted_avx2_compile_guard_is_allowed_but_arbitrary_macros_are_not() -> None:
    guarded = (
        "#include <immintrin.h>\n"
        + VALID_KERNEL.replace(
            "    for (int i",
            "#if defined(__AVX2__)\n    for (int i",
        ).replace("\n}", "\n#endif\n}")
    )
    validate_benchmark_source(guarded)

    with pytest.raises(BenchmarkPolicyError):
        validate_benchmark_source("#define ISSAVCT_UNSAFE 1\n" + VALID_KERNEL)


def test_multiple_omp_clauses_are_allowed() -> None:
    source = VALID_KERNEL.replace(
        "    for (int i",
        "    #pragma omp parallel for simd collapse(2) reduction(+:sum)\n    for (int i",
    )
    validate_benchmark_source(source)


@pytest.mark.parametrize(
    "source",
    [
        VALID_KERNEL + "\nint main() { return 0; }",
        "#include <fstream>\n" + VALID_KERNEL,
        VALID_KERNEL.replace("dest[i] =", "system(\"id\"); dest[i] ="),
    ],
)
def test_dangerous_constructs_are_rejected(source: str) -> None:
    with pytest.raises(BenchmarkPolicyError):
        validate_benchmark_source(source)


def test_wrapper_keeps_kernels_in_separate_namespaces() -> None:
    sig = _parse_kernel_sig(VALID_KERNEL)
    assert sig is not None
    wrapper = BenchmarkEngine()._generate_wrapper(VALID_KERNEL, VALID_KERNEL, sig)
    assert "namespace baseline" in wrapper
    assert "namespace candidate" in wrapper
    assert "mismatches" in wrapper
    assert "__HPC_RESULT__" in wrapper


def test_wrapper_uses_many_paired_samples_warmup_and_order_alternation() -> None:
    sig = _parse_kernel_sig(VALID_KERNEL)
    assert sig is not None
    wrapper = BenchmarkEngine(
        performance_samples=15,
        adaptive_max_samples=31,
        adaptive_cv_trigger=0.10,
        adaptive_iteration_multiplier=3,
        warmup_samples=3,
        benchmark_iterations=8,
    )._generate_wrapper(VALID_KERNEL, VALID_KERNEL, sig)

    assert "static constexpr int SAMPLES = 15;" in wrapper
    assert "static constexpr int MAX_SAMPLES = 31;" in wrapper
    assert "static constexpr double ADAPTIVE_CV_TRIGGER = 0.1;" in wrapper
    assert "static constexpr int ADAPTIVE_ITERATION_MULTIPLIER = 3;" in wrapper
    assert "static constexpr int WARMUP_SAMPLES = 3;" in wrapper
    assert "static constexpr int BENCH_ITERS = 8;" in wrapper
    assert "measure_paired(" in wrapper
    assert "sample % 2 == 0" in wrapper
    assert "print_samples(baseline_samples)" in wrapper
    assert '__asm__ __volatile__("" ::: "memory")' in wrapper
    assert '"+m"(local_guard)' in wrapper
    assert "preliminary_speedup > 1.0" in wrapper
    assert "preliminary_cv > ADAPTIVE_CV_TRIGGER" in wrapper
    assert "sample < MAX_SAMPLES" in wrapper


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"adaptive_max_samples": 13}, "adaptive_max_samples"),
        ({"adaptive_max_samples": 30}, "adaptive_max_samples"),
        ({"adaptive_cv_trigger": 0.0}, "adaptive_cv_trigger"),
        ({"adaptive_iteration_multiplier": 9}, "adaptive_iteration_multiplier"),
    ],
)
def test_adaptive_sampling_configuration_is_bounded(
    kwargs: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        BenchmarkEngine(**kwargs)


def test_wrapper_preserves_parameter_order_and_independent_benchmark_state() -> None:
    source = """
void daxpy(double* a, double* b, double factor, int n) {
    for (int i = 0; i < n; ++i) a[i] += factor * b[i];
}
"""
    sig = _parse_kernel_sig(source)
    assert sig is not None

    wrapper = BenchmarkEngine()._generate_wrapper(source, source, sig)

    assert "baseline::daxpy(a_ref.data() + verification_offset," in wrapper
    assert "candidate::daxpy(a_opt.data() + verification_offset," in wrapper
    assert wrapper.count(", (argc > 5 ? std::strtod(argv[5], nullptr) : 1.5), C_N);") == 2
    assert "a_baseline" in wrapper and "a_candidate" in wrapper
    assert "baseline::daxpy(a_baseline.data(), b_baseline.data(), 1.5, 10240)" in wrapper
    assert "candidate::daxpy(a_candidate.data(), b_candidate.data(), 1.5, 10240)" in wrapper


def test_public_signature_change_is_rejected_before_execution(monkeypatch) -> None:
    changed = VALID_KERNEL.replace("int width", "long width")
    engine = BenchmarkEngine()
    monkeypatch.setattr(
        benchmarker_module,
        "_libclang_diagnostics",
        lambda code: pytest.fail("signature mismatch reached libclang"),
    )

    with pytest.raises(BenchmarkPolicyError, match="different public signatures"):
        engine.run(VALID_KERNEL, changed)


def test_candidate_libclang_error_stops_before_compilation(monkeypatch) -> None:
    engine = BenchmarkEngine()
    diagnostics = iter([[], ["line 3: expected expression"]])
    monkeypatch.setattr(
        benchmarker_module,
        "_libclang_diagnostics",
        lambda code: next(diagnostics),
    )
    monkeypatch.setattr(
        benchmarker_module.shutil,
        "which",
        lambda name: pytest.fail("invalid AST reached the compiler"),
    )

    result = engine.run(VALID_KERNEL, VALID_KERNEL)

    assert result["success"] is False
    assert result["failure_stage"] == "parse_candidate"
    assert "expected expression" in result["error"]


def test_p4_boundary_matrix_contains_required_and_adversarial_cases() -> None:
    sig = _parse_kernel_sig(VALID_KERNEL)
    assert sig is not None

    cases = BenchmarkEngine._verification_arguments(sig)

    square_sizes = {int(item[0]) for item in cases if len(item) == 2}
    assert {0, 1, 2, 3, 4, 7, 8, 9, 31, 32, 33, 127, 128, 129} <= square_sizes
    assert ["31", "33"] in cases
    assert ["33", "35", "1"] in cases  # misalignment
    assert ["33", "35", "2"] in cases  # NaN / Inf
    assert ["33", "35", "3"] in cases  # aliasing
    assert ["33", "35", "4"] in cases  # forward partial overlap
    assert ["33", "35", "5"] in cases  # backward partial overlap


def test_mixed_pointer_kernel_still_checks_compatible_alias_pair() -> None:
    source = """
void update(float* out, const float* in, int* count, int n) {
    for (int i = 0; i < n; ++i) {
        out[i] = in[i] > 0.0f ? in[i] : -in[i];
        count[i] += 1;
    }
}
"""
    sig = _parse_kernel_sig(source)
    assert sig is not None
    engine = BenchmarkEngine()
    assert ["33", "5"] in engine._verification_arguments(sig)
    assert engine._default_case_id(sig, ["33", "5"]) == "size_33_alias_backward"
    wrapper = engine._generate_wrapper(source, source, sig)
    assert "verification_alias_backward ? out_ref.data() + verification_offset - verification_distance" in wrapper
    assert "count_ref.data() + verification_offset" in wrapper
    assert "verification_alias_backward ? out_opt.data() + verification_offset - verification_distance" in wrapper


@pytest.mark.skipif(
    os.name != "posix" or not shutil.which("g++") or not shutil.which("clang++"),
    reason="requires the Linux GCC/Clang benchmark toolchain",
)
def test_unsafe_quick_example_rejects_simd_on_backward_overlap() -> None:
    source = """
void unsafe(float* out, const float* in, int* count, int n) {
    for (int i = 0; i < n; ++i) {
        if (in[i] > 0.0f) { out[i] = in[i]; count[i] += 1; }
        else out[i] = -in[i];
    }
}
"""
    candidate = source.replace(
        "    for (int i", "    #pragma omp simd\n    for (int i", 1
    )
    result = BenchmarkEngine().run(source, candidate)

    assert result["success"] is True
    assert result["validation_passed"] is False
    gcc = next(item for item in result["results"] if item["config"] == "GCC -O3")
    assert any(
        not case["valid"] and "alias_backward" in case["case_id"]
        for case in gcc["cases"]
    )


def test_k_is_treated_as_the_primary_problem_size_not_an_extra_parameter() -> None:
    source = """
double reverse_dot(const double* a, const double* b, int k) {
    double sum = 0.0;
    for (int i = 0; i < k; ++i) sum += a[k - i - 1] * b[i];
    return sum;
}
"""
    sig = _parse_kernel_sig(source)
    assert sig is not None
    assert BenchmarkEngine._verification_extra_int_names(sig) == ()
    cases, _skipped = BenchmarkEngine._verification_cases(
        sig, default_vector_verification_matrix(4)
    )
    assert dict(cases)["size_0_aligned"] == ["0", "0", "0"]
    wrapper = BenchmarkEngine()._generate_wrapper(source, source, sig)
    assert "b_ref.data() + verification_offset), C_N))" in wrapper
    assert "b_opt.data() + verification_offset), C_N))" in wrapper


def test_typed_verification_matrix_drives_runtime_profiles() -> None:
    source = """
void process(double* source, double* dest, int n, int stride, int lda) {
    for (int i = 0; i < n; ++i) dest[i] = source[i];
}
"""
    sig = _parse_kernel_sig(source)
    assert sig is not None

    cases, skipped = BenchmarkEngine._verification_cases(
        sig, default_vector_verification_matrix(4)
    )
    by_id = {case_id: args for case_id, args in cases}

    assert by_id["misaligned"][:3] == ["9", "1", "0"]
    assert by_id["alias_exact"][:3] == ["9", "3", "0"]
    assert by_id["constant_stride"][-2] == "2"
    assert by_id["leading_dimension"][-2:] == ["1", "7"]
    assert skipped == ()


def test_run_reports_complete_typed_matrix_coverage(monkeypatch) -> None:
    engine = BenchmarkEngine()
    matrix = default_vector_verification_matrix(4)
    monkeypatch.setattr(benchmarker_module, "_libclang_diagnostics", lambda code: [])
    monkeypatch.setattr(benchmarker_module.shutil, "which", lambda name: f"/usr/bin/{name}")

    def fake_compile(code, config, compiler, **kwargs):
        case_ids = kwargs.get("run_case_ids", ())
        return {
            "config": config.name,
            "valid": True,
            "speedup": 1.2 if kwargs.get("measure_performance", True) else None,
            "mismatches": 0,
            "max_abs_diff": 0.0,
            "cases": [
                {"case_id": case_id, "valid": True, "arguments": []}
                for case_id in case_ids
            ],
            "alias_guard": {"required": False},
        }

    monkeypatch.setattr(engine, "_compile_and_run", fake_compile)

    result = engine.run(VALID_KERNEL, VALID_KERNEL, verification_matrix=matrix)

    coverage = result["verification_matrix"]
    assert coverage["required"] is True
    assert coverage["verified"] is True
    assert coverage["coverage"] == 1.0
    assert not coverage["missing_case_ids"]


def test_wrapper_uses_matrix_fp_policy_and_all_special_values() -> None:
    sig = _parse_kernel_sig(VALID_KERNEL)
    assert sig is not None
    matrix = default_vector_verification_matrix(
        4,
        floating_point_policy=FloatingPointPolicy.EXACT,
        max_ulp=None,
    )

    wrapper = BenchmarkEngine()._generate_wrapper(
        VALID_KERNEL,
        VALID_KERNEL,
        sig,
        verification_matrix=matrix,
    )

    assert "ISSAVCT_FP_POLICY: exact" in wrapper
    assert "std::signbit(left) != std::signbit(right)" in wrapper
    assert "quiet_NaN" in wrapper
    assert "-std::numeric_limits<double>::infinity()" in wrapper
    assert "denorm_min()" in wrapper


def test_matrix_coverage_rejects_wrong_alias_path() -> None:
    matrix = default_vector_verification_matrix(4)
    coverage = BenchmarkEngine._matrix_coverage(
        ["alias_exact"],
        [{
            "config": "g++ ASan",
            "cases": [{
                "case_id": "alias_exact",
                "valid": True,
                "alias_guard_path": "fast",
            }],
            "alias_guard": {"required": True},
        }, {
            "config": "g++ UBSan",
            "cases": [{
                "case_id": "alias_exact",
                "valid": True,
                "alias_guard_path": "fast",
            }],
            "alias_guard": {"required": True},
        }],
        (),
        matrix,
        compiler_results=[
            {"config": "GCC -O3"},
            {"config": "Clang -O3"},
        ],
    )

    assert coverage["verified"] is False
    assert coverage["missing_case_ids"] == ["alias_exact"]


def test_restrict_signature_skips_alias_case() -> None:
    sig = _parse_kernel_sig(VALID_KERNEL.replace("double* source", "double* __restrict source"))
    assert sig is not None
    assert not any(item[-1] == "3" and len(item) == 3 for item in BenchmarkEngine._verification_arguments(sig))


def test_allowed_simd_include_is_moved_outside_namespaces() -> None:
    source = "#include <immintrin.h>\n" + VALID_KERNEL
    sig = validate_benchmark_source(source)
    wrapper = BenchmarkEngine()._generate_wrapper(source, source, sig)

    assert wrapper.count("#include <immintrin.h>") == 1
    assert wrapper.index("#include <immintrin.h>") < wrapper.index("namespace baseline")


def test_wrapper_supports_plain_aos_pointer_and_compares_every_field() -> None:
    source = """
struct Particle { float x; float y; float vx; float vy; };
void update_particles(Particle* particles, int n, float dt) {
    for (int i = 0; i < n; ++i) particles[i].x += particles[i].vx * dt;
}
"""
    sig = validate_benchmark_source(source)
    wrapper = BenchmarkEngine()._generate_wrapper(source, source, sig)

    assert sig["pointers"] == [("Particle", "particles")]
    assert sig["struct_fields"]["Particle"] == (
        ("float", "x"), ("float", "y"), ("float", "vx"), ("float", "vy")
    )
    assert "std::vector<baseline::Particle> particles_ref" in wrapper
    assert "std::vector<candidate::Particle> particles_opt" in wrapper
    for field in ("x", "y", "vx", "vy"):
        assert f"_a_particles[_i].{field}" in wrapper
        assert f"particles_baseline[_i].{field}" in wrapper


def test_wrapper_allocates_and_initializes_constant_stride_source_extent() -> None:
    source = """
void gather(float* __restrict out, const float* __restrict in, int n) {
    for (int i = 0; i < n; ++i) out[i] = in[2 * i];
}
"""
    sig = validate_benchmark_source(source)
    wrapper = BenchmarkEngine()._generate_wrapper(source, source, sig)

    assert sig["pointer_extent_factors"] == {"out": 1, "in": 2}
    assert "in_ref(storage_size * 2U)" in wrapper
    assert "in_candidate(bench_size * 2U)" in wrapper
    assert "_i < storage_size * 2U" in wrapper
    assert wrapper.count("_i < storage_size * 2U") >= 2  # Initialization and full backing-storage comparison.


def test_sanitizer_failure_stops_before_performance_benchmark(monkeypatch) -> None:
    engine = BenchmarkEngine()
    calls: list[str] = []
    monkeypatch.setattr(benchmarker_module, "_libclang_diagnostics", lambda code: [])
    monkeypatch.setattr(benchmarker_module.shutil, "which", lambda name: f"/usr/bin/{name}")

    def fake_compile(code, config, compiler, **kwargs):
        calls.append(config.name)
        return {
            "config": config.name,
            "valid": False,
            "mismatches": 1,
            "max_abs_diff": 1.0,
            "cases": [],
        }

    monkeypatch.setattr(engine, "_compile_and_run", fake_compile)
    result = engine.run(VALID_KERNEL, VALID_KERNEL)

    assert result["validation_passed"] is False
    assert result["failure_stage"] == "sanitizer_correctness"
    assert calls == ["g++ ASan"]


def test_benchmark_runs_only_after_both_sanitizer_configs(monkeypatch) -> None:
    engine = BenchmarkEngine()
    calls: list[tuple[str, bool]] = []
    monkeypatch.setattr(benchmarker_module, "_libclang_diagnostics", lambda code: [])
    monkeypatch.setattr(benchmarker_module.shutil, "which", lambda name: f"/usr/bin/{name}")

    def fake_compile(code, config, compiler, **kwargs):
        measure = kwargs.get("measure_performance", True)
        calls.append((config.name, measure))
        return {
            "config": config.name,
            "valid": True,
            "speedup": 1.2 if measure else None,
            "mismatches": 0,
            "max_abs_diff": 0.0,
            "cases": [],
        }

    monkeypatch.setattr(engine, "_compile_and_run", fake_compile)
    result = engine.run(VALID_KERNEL, VALID_KERNEL)

    assert result["validation_passed"] is True
    assert calls[:2] == [("g++ ASan", False), ("g++ UBSan", False)]
    assert all(measure for _, measure in calls[2:])


def test_correctness_only_run_never_measures_performance(monkeypatch) -> None:
    engine = BenchmarkEngine()
    calls: list[tuple[str, bool]] = []
    monkeypatch.setattr(benchmarker_module, "_libclang_diagnostics", lambda code: [])
    monkeypatch.setattr(benchmarker_module.shutil, "which", lambda name: f"/usr/bin/{name}")

    def fake_compile(_code, config, _compiler, **kwargs):
        measure = kwargs.get("measure_performance", True)
        calls.append((config.name, measure))
        return {
            "config": config.name,
            "valid": True,
            "speedup": 1.2 if measure else None,
            "mismatches": 0,
            "max_abs_diff": 0.0,
            "cases": [],
        }

    monkeypatch.setattr(engine, "_compile_and_run", fake_compile)
    result = engine.run(VALID_KERNEL, VALID_KERNEL, measure_performance=False)

    assert result["validation_passed"] is True
    assert calls
    assert all(not measure for _name, measure in calls)
    assert all(item["speedup"] is None for item in result["results"])


def test_asan_build_is_non_pie_for_docker_desktop_compatibility() -> None:
    """GCC ASan PIE binaries can hang under Docker Desktop's WSL kernel."""
    engine = BenchmarkEngine()
    asan_flags = dict(engine.sanitizer_flags)["ASan"]

    assert "-march=native" in asan_flags
    assert "-fno-pie" in asan_flags
    assert "-no-pie" in asan_flags


def test_clang_uses_runtime_available_in_the_runner_image() -> None:
    engine = BenchmarkEngine()
    clang = next(config for config in engine.configs if config.executable == "clang++")

    assert "-fopenmp=libgomp" in clang.flags
