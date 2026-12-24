from Backend.benchmark_stats import median_confidence_interval


def test_actual_coverage_for_three_observations():
    values = [10, 20, 30]
    low, high, actual = median_confidence_interval(values, confidence=0.95)
    assert (low, high, actual) == (min(values), max(values), 0.75)
