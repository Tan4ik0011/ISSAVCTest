"""Bound measurement batches by observed call cost and observation storage.

The batch changes timer resolution, never the speedup acceptance thresholds.
Every element is a separately prepared and verified function invocation.
"""
import math


def plan_measurement_batch(output_bytes, original_call_times_us, *, target_us=200.0,
                           max_count=4096, observation_budget_bytes=4 * 1024 * 1024):
    if type(output_bytes) is not int or output_bytes < 0:
        raise ValueError('nonnegative observed output size required')
    if type(max_count) is not int or max_count < 1 or observation_budget_bytes < 1:
        raise ValueError('positive batch limits required')
    if not math.isfinite(target_us) or target_us <= 0:
        raise ValueError('positive finite measurement target required')
    times = list(original_call_times_us)
    if not times or any(isinstance(t, bool) or not math.isfinite(t) or t < 0 for t in times):
        raise ValueError('finite nonnegative original timings required')
    slowest = max(times)
    memory_cap = max(1, observation_budget_bytes // max(output_bytes, 1))
    # Zero is a timer-resolution observation, not a zero execution cost.
    desired = max_count if slowest == 0 else max(1, math.ceil(target_us / slowest))
    count = min(max_count, memory_cap, desired)
    return {'batch_count': count, 'calibration_call_times_us': times,
            'calibration_scope': 'complete original function call, one call per compiler',
            'target_total_us': target_us, 'max_batch_count': max_count,
            'observation_budget_bytes': observation_budget_bytes,
            'estimated_total_us': count * slowest if slowest else None,
            'zero_calibration_means': 'below timer resolution; never evidence of a speedup'}
