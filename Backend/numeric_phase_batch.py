"""Whole-function phase activity and fixed-array streaming proof."""
import math
import re
from .numeric_phase_codegen import instrument_phase_code,walk
from .numeric_dot_regions import array_type
from .numeric_harness import scalar_kind,compare_observables,PRIMITIVE_KINDS
from .row_portfolio_harness import llc_size_bytes


def verify_phase_activity(exp,label,raw,cases,valid,outputs,compilers):
    prefix='isac_phase_activity_'
    while prefix in exp.raw.decode():prefix+='x_'
    fast=prefix+'fast';fallback=prefix+'fallback';stamp=prefix+'stamp'
    instrumented=instrument_phase_code(raw.decode(),exp.raw.decode(),fast,fallback)
    instrumented=(f'static long long {fast}=0,{fallback}=0;\n'+instrumented+
        f'\n#include <stdio.h>\n__attribute__((destructor)) static void {stamp}(void){{fprintf(stderr,"\\nISAC_PHASE_ACTIVITY:%lld:%lld\\n",{fast},{fallback});}}\n').encode()
    checks=[]
    for compiler in compilers:
        activity_label=label+'_activity'
        built=exp.build(activity_label,instrumented,compiler)
        if not built['compile_ok']:return {'correct':False,'reason':'phase_activity_build_failed','checks':checks}
        for i in valid:
            run=exp.execute(activity_label,compiler[0],'optimized',cases[i])
            found=re.findall(r'\nISAC_PHASE_ACTIVITY:(\d+):(\d+)\n',run.stderr)
            stderr=re.sub(r'\nISAC_PHASE_ACTIVITY:\d+:\d+\n','',run.stderr)
            observation=compare_observables(outputs[(compiler[0],'optimized',i)],run.stdout+'\nISAC_STDERR\n'+stderr)
            ok=run.returncode==0 and len(found)==1 and observation['correct']
            checks.append({'compiler':compiler[0],'case':cases[i],'correct':ok,
                           'fast_hits':int(found[0][0]) if found else None,'fallback_hits':int(found[0][1]) if found else None})
            if not ok:return {'correct':False,'reason':'phase_activity_observation_failed','checks':checks}
    return {'correct':True,'fast_path_exercised':any(c['fast_hits'] for c in checks),
            'fast_hits':sum(c['fast_hits'] for c in checks),'checks':checks}


def streaming_phase_profile(exp,case,calibration):
    plans=[p for p in getattr(exp,'phase_plans',[]) if p['pattern']['function_usr']==exp.fn['usr']]
    if not plans or exp.language!='c++' or exp.fn.get('program_harness'):
        return None,{'reason':'no_proved_phase_streaming_owner'}
    if exp.fn['return_kind'] not in PRIMITIVE_KINDS|{'VOID'}:
        return None,{'reason':'phase_container_return_requires_separate_streaming_observer'}
    p=plans[0]['pattern'];n=case['n'];arrays={};values={};storage=0
    if not p['straightline_function_body'] or set(p['unconditional_top_level_loops'])!={x['pattern']['loop_offset'] for x in plans}:
        return None,{'reason':'phase_control_flow_requires_separate_streaming_observer'}
    for param in exp.fn['parameters']:
        array=array_type(param['canonical_type'])
        if array:
            arrays[param['usr']]=(param['name'],array);storage+=2*array[1]*(4 if array[0]=='float' else 8)
        elif scalar_kind(param) in {'INT','FLOAT','DOUBLE'}:
            values[param['name']]=n if scalar_kind(param)=='INT' else .5;storage+=8
        else:return None,{'reason':'phase_streaming_requires_fixed_array_owners'}
    touched_roots=set();library=set()
    for plan in plans:
        pat=plan['pattern'];r=pat['range'];end=r['condition']['args'][1]
        if pat['surrounding_loops'] or any(phase['masks'] for phase in pat['phases']):return None,{'reason':'phase_mask_or_outer_control_not_proved'}
        if r['start'].get('source')!='0' or r['condition']['op']!='<' or end.get('op')!='value' or end['usr'] not in {a['usr'] for a in exp.fn['parameters'] if scalar_kind(a)=='INT'} or end['usr'] in pat['mutable_parameters']:
            return None,{'reason':'phase_streaming_bound_not_proved'}
        for access in plan['inputs'].values():
            base=access['base'];index=access['index']
            if access['layout']!='std_array' or base.get('usr') not in arrays or index.get('usr')!=r['induction_usr']:
                return None,{'reason':'phase_streaming_input_extent_not_proved'}
            name,array=arrays[base['usr']]
            if array[0]!=plan['dtype'] or not (4 if array[0]=='double' else 8)<=n<=array[1]:return None,{'reason':'phase_streaming_outside_fixed_array'}
            touched_roots.add(base['usr']);library.add(access['accessor_usr'])
    known={f['usr']:f for f in exp.inventory['function_records']};pending=[exp.fn['usr']];seen=set()
    while pending:
        usr=pending.pop()
        if usr in seen or usr in library:continue
        seen.add(usr);fn=known.get(usr)
        if not fn or fn.get('hidden_state') or fn.get('file_effects') or not fn.get('streaming_state_safe',False):
            return None,{'reason':'phase_streaming_state_or_call_not_proved'}
        pending.extend(fn.get('callees',[]))
    llc=llc_size_bytes();touched=sum(n*(4 if arrays[usr][1][0]=='float' else 8) for usr in touched_roots)
    count=max(2,math.ceil(4*llc/touched),calibration.get('batch_count',1))
    if count>1048576 or storage*(count+1)>512*1024**2:return None,{'reason':'phase_streaming_memory_budget'}
    plan={'batch_count':count,'max_batch_count':1048576,'llc_bytes':llc,'streaming_target_bytes':4*llc,
          'cache_regime':'beyond_llc','independent_inputs':True,'phase_profile':True,
          'touched_bytes_per_input_lower_bound':touched,'touched_bytes_lower_bound':count*touched,
          'allocated_bytes_lower_bound':storage*count,'allocation_budget_bytes':512*1024**2,
          'captured_scalar_values':values,'region_offset':p['loop_offset'],
          'hardware_cache_misses_measured':False,
          'qualification':'every independent input: whole-function storage, return, errno, FP flags, optimized/sanitizer/forced original',
          'geometry':{'n':n,'fixed_arrays':{name:array for name,array in arrays.values()},'operation':'independent phases'}}
    return {**case,**plan},plan
