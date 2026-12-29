from pathlib import Path
from Backend.benchmarker import BenchmarkError
from Backend.egunov_optimizer import NumericExperiment, evaluate_experiment


def test_calibration_timeout_keeps_regular_correctness_and_original():
    class Experiment:
        fn = {}
        raw = b'void original(void) {}\n'
        inventory = {}
        harness_metadata = {}
        builds = []
        source = Path('source.c')

        def cases(self):
            return [{'n': 3, 'seed': 1, 'offset': 0, 'alias': 0}]

        def baseline(self, cases):
            return {'qualified': True, 'valid_case_indices': [0]}, {('GCC', 'optimized', 0): 'reference'}

        def execute(self, *args, **kwargs):
            raise BenchmarkError('process exceeded the 12s timeout')

        def candidate(self, *args):
            return b'/* candidate */ void original(void) {}\n'

        def verify(self, *args):
            return {'correct': True, 'checks': [], 'numerical_checks': 0}

        def metric_evidence(self, label):
            return {'regressed': False}

    r = evaluate_experiment(Experiment())
    assert r['released_variant'] == 'original'
    assert r['selected_code'].encode() == Experiment.raw
    assert r['profile_planning']['reason'] == 'profile_calibration_timeout'
    assert len(r['attempts']) == 3
    assert all(a['correctness']['correct'] and a['timing'] is None for a in r['attempts'])


def test_timing_timeout_is_an_explicit_failed_confirmation():
    exp = object.__new__(NumericExperiment)
    def fail(*args, **kwargs):
        raise BenchmarkError('process exceeded the 12s timeout')
    exp.execute = fail
    r = exp.measure('candidate', {'n': 3})
    assert not r['accepted'] and r['reason'] == 'timing_timeout'
    assert not r['compilers']
