"""Immutable experiment contracts; flags never come from model/user code."""
import hashlib
import json
import math

STRICT_FLAGS=('-O3','-mavx2','-std=c++17','-ffp-contract=off','-fopenmp-simd')
RELAXED_FLAGS=('-O3','-mavx2','-mfma','-std=c++17','-fno-trapping-math','-fno-signed-zeros',
               '-fassociative-math','-ffp-contract=fast','-fno-finite-math-only','-fopenmp-simd')


def contract(mode='strict'):
    if mode not in {'strict','tolerance'}:raise ValueError('Unknown numerical mode')
    result={'version':'tsvc-numerical-v1','mode':mode,'dtype':'float32',
        'atol':1e-5 if mode=='tolerance' else 0.,'rtol':1e-4 if mode=='tolerance' else 0.,
        'formula':'abs(candidate-strict_reference) <= atol + rtol*abs(strict_reference)',
        'nan':'NaN iff strict reference is NaN; payload/signaling state excluded',
        'inf':'same infinity sign; finite/nonfinite substitutions forbidden',
        'zero':'a zero strict reference requires an exact zero with the same sign',
        'discrete':'indices, pointers, final_n, termination and memory contract stay exact',
        'domain':'all 151 pinned TSVC functions; n positive multiples of 40 <=32000 with per-case minimum; matrices 256x256; upstream fixed arguments; all eleven buffers and observations',
        'reference_flags':list(STRICT_FLAGS),'candidate_flags':list(RELAXED_FLAGS if mode=='tolerance' else STRICT_FLAGS),
        'speed_baseline_flags':list(RELAXED_FLAGS if mode=='tolerance' else STRICT_FLAGS),
        'checker_flags':list(STRICT_FLAGS),'allowed_reassociation':mode=='tolerance',
        'speed_baseline_must_pass_contract':True,'fenv_and_nan_payload':'excluded',
        'scope':'Finite differential checks and separate structural review; no universal error bound.'}
    result['sha256']=hashlib.sha256(json.dumps(result,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return result


def validate(value):
    if not isinstance(value,dict) or value!=contract(value.get('mode')):
        raise ValueError('Numerical contract is unknown or modified; create a new frozen experiment')
    return value


def compare(reference,candidate,mode='tolerance'):
    c=contract(mode)
    if math.isnan(reference):return math.isnan(candidate)
    if math.isnan(candidate):return False
    if math.isinf(reference):return math.isinf(candidate) and math.copysign(1,reference)==math.copysign(1,candidate)
    if not math.isfinite(candidate):return False
    if reference==0:return candidate==0 and math.copysign(1,reference)==math.copysign(1,candidate)
    return abs(candidate-reference)<=c['atol']+c['rtol']*abs(reference)
