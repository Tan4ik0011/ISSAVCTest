import pytest
from Backend.numeric_profile import plan_measurement_batch


def test_slow_calls_are_not_blindly_multiplied():
    plan = plan_measurement_batch(1000, [150000, 300000])
    assert plan['batch_count'] == 1
    assert plan['estimated_total_us'] == 300000


def test_short_call_series_respects_observation_memory():
    plan = plan_measurement_batch(4000, [.1, .2])
    assert plan['batch_count'] == 1000
    plan = plan_measurement_batch(1000000, [.1, .2])
    assert plan['batch_count'] == 4


def test_unresolved_clock_is_not_zero_cost_or_speedup():
    plan = plan_measurement_batch(1000, [0, 0])
    assert plan['batch_count'] == 4096
    assert plan['estimated_total_us'] is None


@pytest.mark.parametrize('times', [[], [-1], [float('inf')], [float('nan')], [True]])
def test_invalid_calibration_is_rejected(times):
    with pytest.raises(ValueError):
        plan_measurement_batch(1000, times)
