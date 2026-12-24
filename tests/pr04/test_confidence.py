from Backend.benchmark_stats import strict_benchmark_decision


def test_boundary_speedup_ci_low():
    row = {'config': 'GCC -O3', 'valid': True, 'sample_count': 25, 'speedup': 2, 'speedup_cv': 0.02, 'speedup_ci_low': 1.0}
    result = dict(success=True, validation_passed=True, results=[row])
    accepted, _ = strict_benchmark_decision(result, min_speedup=1, required_compilers=('GCC -O3',))
    assert accepted is False
