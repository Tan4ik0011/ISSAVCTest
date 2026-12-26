"""Conservative streaming plans for callable, externally sized row regions."""
from __future__ import annotations
import math
from .numeric_harness import scalar_kind,PRIMITIVE_KINDS
from .row_kernel_ir import evaluate
from .row_portfolio_harness import llc_size_bytes


def streaming_row_profile(exp,case,output_bytes,calibration):
    if not case or exp.fn.get('program_harness'):
        return None,{'reason':'no_proved_streaming_input_for_whole_program'}
    # A per-input native observer is complete only when calls cannot observe
    # state left by a previous input (errno, FP flags, console/file state, etc.).
    # Local callees have transitive hidden-state analysis; opaque callees need
    # a separate whole-operation observer and cannot qualify this protocol.
    known={f['usr']:f for f in exp.inventory['function_records']}
    dot_region=next((r for r in exp.row_regions if r['function_usr']==exp.fn['usr'] and r.get('family')=='dot'),None)
    library=set(dot_region['shape'].pure_library_callees) if dot_region else set()
    pending=[exp.fn['usr']];seen=set()
    while pending:
        usr=pending.pop()
        if usr in seen:continue
        seen.add(usr)
        function=known.get(usr)
        if usr in library:continue
        if function is None:return None,{'reason':'opaque_call_requires_streaming_observer','callee_usr':usr}
        if function.get('hidden_state') or function.get('file_effects') or function.get('streaming_state_safe') is False:
            return None,{'reason':'stateful_call_requires_streaming_observer'}
        pending.extend(function.get('callees',[]))
    if dot_region:return streaming_dot_profile(exp,case,output_bytes,calibration,dot_region)
    roles=exp.fn['bound_parameter_roles'];values={}
    allocation=0;d=max(case['n'],1);capacity=max(64,(d+4)**2)
    for p in exp.fn['parameters']:
        kind=scalar_kind(p);name=p['name']
        if kind in PRIMITIVE_KINDS:
            values[name]=0 if p['usr'] in roles.get('lower',[]) and p['usr'] not in roles.get('upper',[]) else 1 if p['usr'] in roles.get('step',[]) and p['usr'] not in roles.get('upper',[]) else case['n'] if kind not in ('FLOAT','DOUBLE','BOOL') else .5
        elif p['kind']=='POINTER' and not p['dimensions'] and p['element_type'].replace('const','').strip() in ('double','float'):
            allocation+=(capacity+8)*(8 if 'double' in p['element_type'] else 4)
        else:
            return None,{'reason':'streaming_allocation_or_container_extent_not_proved'}
    llc=llc_size_bytes();plans=[]
    for region in exp.row_regions:
        if region['function_usr']!=exp.fn['usr']:continue
        if not region.get('owned_parameter_roots',False):continue
        shape=region['shape'];ir=shape.kernel_ir
        try:
            if shape.gamma not in values:continue
            rows=evaluate(dict(shape.role_expressions)['rows'],values)
            lo=evaluate(ir.reduction_start,values);hi=evaluate(ir.reduction_end,values)
            us=evaluate(ir.update_start,values);ue=evaluate(ir.update_end,values)
            rs=evaluate(ir.matrix.row_stride,values);cs=evaluate(ir.matrix.column_stride,values)
            vs=evaluate(ir.vector.column_stride,values);off=evaluate(ir.matrix.offset,values);vo=evaluate(ir.vector.offset,values)
        except (KeyError,TypeError):continue
        end=max(hi,ue);width=8 if shape.scalar_type=='float' else 4
        if ir.matrix.layout!='flat' or not (2<=rows<=1024 and 0<=lo<hi<=1048576 and hi-lo>=2*width and 0<=us<=ue<=1048576 and cs>0 and vs>0 and off>=0 and vo>=0):continue
        if not (rs>=(end-1)*cs+1 or rs==1 and cs>=rows):continue
        if off+(rows-1)*rs+(end-1)*cs+case['offset']>=capacity+8 or vo+(end-1)*vs+case['offset']>=capacity+8:continue
        union=(hi-lo)+(ue-us)-max(0,min(hi,ue)-max(lo,us))
        touched=(rows+1)*union*(4 if shape.scalar_type=='float' else 8)
        if touched<=0:continue
        count=max(2,math.ceil(4*llc/touched),calibration.get('batch_count',1))
        if count>32768 or allocation*(count+1)>512*1024**2:continue
        chunk=max(1,min(count,4*1024**2//max(1,output_bytes)))
        plans.append((touched,{'batch_count':count,'observation_chunk_count':chunk,'llc_bytes':llc,
            'max_batch_count':32768,'allocation_budget_bytes':512*1024**2,
            'touched_bytes_per_input_lower_bound':touched,'touched_bytes_lower_bound':touched*count,
            'allocated_bytes_lower_bound':allocation*count,'streaming_target_bytes':4*llc,
            'geometry':{'rows':rows,'n':hi,'start':lo,'row_stride':rs,'column_stride':cs,'vector_stride':vs},
            'region_offset':shape.loop_offset,'cache_regime':'beyond_llc','independent_inputs':True,
            'captured_scalar_values':values,
            'hardware_cache_misses_measured':False,'qualification':'every bank compared natively between complete original and candidate functions; all caller storage, return and FP environment'}))
    if not plans:return None,{'reason':'no_proved_streaming_row_geometry','llc_bytes':llc}
    _,plan=max(plans,key=lambda p:p[0])
    return {**case,**plan},plan


def streaming_dot_profile(exp,case,output_bytes,calibration,region):
    from .numeric_dot_regions import array_type
    from .checked_leading_vectors import numeric_config
    shape=region['shape'];dtype=shape.scalar_type;arrays={};values={};storage=0
    for p in exp.fn['parameters']:
        array=array_type(p['canonical_type'])
        if array:
            arrays[p['name']]=array;storage+=2*array[1]*(4 if array[0]=='float' else 8)
        elif scalar_kind(p)=='INT':
            values[p['name']]=case['n'];storage+=8
        else:return None,{'reason':'unsupported_dot_owner'}
    n=case['n'];width=numeric_config(dtype)['width']
    if not width<=n<=min(v[1] for v in arrays.values()):return None,{'reason':'dot_profile_outside_fixed_arrays'}
    llc=llc_size_bytes();touched=2*n*(4 if dtype=='float' else 8)
    count=max(2,math.ceil(4*llc/touched),calibration.get('batch_count',1))
    if count>1048576 or storage*(count+1)>512*1024**2:return None,{'reason':'dot_streaming_memory_budget','required_batch_count':count}
    plan={'batch_count':count,'max_batch_count':1048576,'llc_bytes':llc,'streaming_target_bytes':4*llc,
        'touched_bytes_per_input_lower_bound':touched,'touched_bytes_lower_bound':touched*count,
        'allocated_bytes_lower_bound':storage*count,'allocation_budget_bytes':512*1024**2,
        'region_offset':shape.loop_offset,'cache_regime':'beyond_llc','independent_inputs':True,
        'captured_scalar_values':values,'geometry':{'n':n,'fixed_arrays':arrays,'operation':'dot'},
        'hardware_cache_misses_measured':False,'qualification':'all caller array storage and scalar return of every independent streaming input compared natively'}
    return {**case,**plan},plan
