"""Separate owned fixed-array control; excluded from the internet sample."""
import argparse
import json
import os
import tempfile
from pathlib import Path
from Backend.egunov_optimizer import NumericExperiment,evaluate_experiment
from Backend.numeric_discovery import CompilationContext

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',default='/results');args=parser.parse_args()
    if not Path('/.dockerenv').exists():raise RuntimeError('isolated runner required')
    with tempfile.TemporaryDirectory() as tmp:
        os.chown(tmp,10002,10002)
        source=ROOT/'examples/e51_phase_moments.cpp'
        context=CompilationContext(('-x','c++','-std=c++17','-isystem','/usr/include/c++/12','-isystem','/usr/include/x86_64-linux-gnu/c++/12'),str(source.parent))
        exp=NumericExperiment(source,context,Path(tmp)/'control')
        report=evaluate_experiment(exp,artifacts=Path(args.output))
        print(json.dumps({'released':report['released_variant'],'profile':report['profile_planning'],
                          'attempts':[{k:a.get(k) for k in ('strategy','timing','batch_correctness')} for a in report['attempts']]}),flush=True)


if __name__=='__main__':main()
