"""Choose verified variants per geometry, including an LLC-exceeding regime."""
from __future__ import annotations
import math
from .benchmark_stats import summarize_paired_timings
from .checked_row_simd import ROW_VARIANTS

REGIMES=("in_cache","beyond_llc")
BENCH_SHAPES=tuple((64,n,pad,1,offset) for n in (64,1024,8193,32769) for pad in (0,1) for offset in (1,))


def geometries(shape):
    ir=shape.kernel_ir
    column_major=ir.matrix.layout=="flat" and ir.matrix.row_stride==("constant",1)
    return tuple((rows,n,(rows if column_major else n)+pad,start,offset) for rows,n,pad,start,offset in BENCH_SHAPES)


def select_geometry_candidates(performance,shape):
    configs=geometries(shape); choices=[]; evaluations={}
    if not isinstance(performance,list): performance=[]
    for geometry in configs:
        winners=[]; detail={}
        for variant in ROW_VARIANTS:
            rows=[r for r in performance if isinstance(r,dict) and r.get("variant")==variant and
                  tuple(r.get(k) for k in ("rows","n","lda","start","offset"))==geometry]
            reasons=[]; scores=[]; lows=[]
            keys=[(r.get("compiler"),r.get("regime")) for r in rows]
            expected={(compiler,regime) for compiler in ("GCC","Clang") for regime in REGIMES}
            if any(not all(isinstance(v,str) for v in key) for key in keys) or len(keys)!=len(expected) or set(keys)!=expected: reasons.append("incomplete_measurements")
            for row in rows:
                try:
                    a,b=row["original_samples_us"],row["optimized_samples_us"]
                    elapsed=row["sample_batch_us"]
                    if row.get("valid") is not True or len(a)<15 or len(a)%2!=1 or len(elapsed)!=len(a) or any(not math.isfinite(x) or x<1000 for x in elapsed):
                        raise ValueError("insufficient timed work")
                    if row["regime"]=="beyond_llc":
                        llc=row["llc_bytes"]
                        if type(llc) is not int or llc<=0 or row["working_set_bytes"]<4*llc or row.get("independent_inputs") is not True:
                            raise ValueError("working set must exceed LLC")
                    elif row.get('allocated_batch_bytes',row.get('working_set_bytes',0))>row.get('llc_bytes',0):
                        raise ValueError('in-cache allocation exceeds LLC')
                    stats=summarize_paired_timings(a,b)
                    if stats["speedup_cv"]>0.10: reasons.append("unstable")
                    if stats["speedup_ci_low"]<=1: reasons.append("no_confirmed_gain")
                    scores.append(stats["speedup"]);lows.append(stats["speedup_ci_low"])
                except (KeyError,ValueError,TypeError,OverflowError): reasons.append("invalid_samples")
            eligible=not reasons and len(scores)==len(expected)
            score=math.exp(sum(math.log(s) for s in scores)/len(scores)) if scores else None
            detail[variant]={"eligible":eligible,"reasons":sorted(set(reasons)),"geometric_mean_speedup":score,"worst_ci_low":min(lows) if lows else None}
            if eligible: winners.append((score,-ROW_VARIANTS.index(variant),variant))
        winner=max(winners)[2] if winners else "original"
        choices.append({"geometry":list(geometry),"variant":winner})
        evaluations["/".join(map(str,geometry))]=detail
    if shape.kernel_ir.matrix.layout=='row_pointers':
        # The owned T** table uses max(lda, offset+max_end*step+8).
        # Both padding labels therefore describe the same physical pitch.
        # Require agreement across both repetitions rather than accepting the
        # favourable repetition and emitting indistinguishable guards.
        for index in range(0,len(choices),2):
            pair=choices[index:index+2];winners=[]
            for variant in ROW_VARIANTS:
                details=[evaluations['/'.join(map(str,c['geometry']))][variant] for c in pair]
                if all(d['eligible'] for d in details):
                    winners.append((math.prod(d['geometric_mean_speedup'] for d in details),-ROW_VARIANTS.index(variant),variant))
            winner=max(winners)[2] if winners else 'original'
            for choice in pair:choice['variant']=winner
    chosen={c["variant"] for c in choices if c["variant"]!="original"}
    selected="adaptive" if chosen else "original"
    return {"selected_variant":selected,"decision":"confirmed_geometry_gain" if chosen else "keep_original",
        "reason":f"Подтверждён выигрыш для {sum(c['variant']!='original' for c in choices)} из {len(choices)} геометрий на GCC/Clang, в кэше и на серии больше LLC. Для остальных входов сохранён оригинал.",
        "geometry_choices":choices,"candidates":evaluations,
        "scope":{"compilers":["GCC","Clang"],"regimes":list(REGIMES),"geometries":[list(g) for g in configs],
                 "criterion":"each geometry: all CI low > 1, CV <= .10, >=15 odd paired samples; native batch >=1ms, dispatcher batch >=20ms; beyond_llc >=4*LLC",
                 "generalizes_to_unmeasured_inputs":False,"preparation_in_timing":True}}


def build_geometry_dispatch(source,plan,selection,scalar_bindings=None):
    import re
    from .checked_leading_vectors import analyze_leading_vectors
    from .checked_row_simd import build_row_candidates
    from .row_kernel_codegen import HEADER
    from .row_kernel_ir import cpp
    shape=analyze_leading_vectors(source,loop_offset=plan.loop_offset)
    candidates=build_row_candidates(source,plan)
    prefix=f'isac_rows_{shape.loop_offset}_'
    while re.search(r'\b'+re.escape(prefix)+r'\w*',source):prefix+='x_'
    raw=source.encode();start,end=shape.loop_offset,shape.end_offset
    def fragment(code):
        data=code.encode();return data[len(HEADER.encode())+start:len(data)-(len(raw)-end) if end<len(raw) else len(data)].decode()
    roles=dict(shape.role_expressions);parts=[]
    for choice in selection["geometry_choices"]:
        variant=choice["variant"]
        if variant=="original": continue
        rows,n,lda,start_value,offset=choice["geometry"]
        conditions=[f"({cpp(roles[k])})=={value}" for k,value in (("rows",rows),("n",n),("start",start_value))]
        if "lda" in roles: conditions.append(f"({cpp(roles['lda'])})=={lda}")
        # The harness owns aligned storage, so this is the actual measured base
        # residue rather than an assumption about a std::vector allocator.
        width=8 if shape.scalar_type=="float" else 4
        pointer=shape.matrix+"[0]" if shape.kernel_ir.matrix.layout=="row_pointers" else shape.matrix
        conditions.append(f"(reinterpret_cast<std::uintptr_t>({pointer})%32)=={offset%width}*sizeof({shape.scalar_type})")
        conditions.append(f"(reinterpret_cast<std::uintptr_t>({shape.vector})%32)==0")
        if shape.kernel_ir.matrix.layout=='row_pointers':
            ir=shape.kernel_ir
            access_end=f'(({cpp(ir.reduction_end,wide=True)})>({cpp(ir.update_end,wide=True)}) ? ({cpp(ir.reduction_end,wide=True)}) : ({cpp(ir.update_end,wide=True)}))'
            pitch=f'(({cpp(ir.matrix.offset,wide=True)})+{access_end}*({cpp(ir.matrix.column_stride,wide=True)})+8LL)'
            conditions.append(f'([&]() {{ for(int {prefix}check_row=1;{prefix}check_row<{rows};++{prefix}check_row) if(reinterpret_cast<std::uintptr_t>({shape.matrix}[{prefix}check_row])-reinterpret_cast<std::uintptr_t>({shape.matrix}[0])!=static_cast<std::uintptr_t>({prefix}check_row*{pitch}*sizeof({shape.scalar_type}))) return false; return true; }}())')
        for name,value in (scalar_bindings or {}).items():
            scalar_type=dict(shape.parameter_types)[name]
            literal=f'static_cast<float>({value!r})' if scalar_type=='float' else repr(value)
            conditions.append(f"{name}=={literal}")
        branch=fragment(candidates[variant])
        branch=branch.replace("/* ISAC_ROW_SIMD_FAST_PATH */","/* ISAC_MVV_FAST_PATH */").replace("/* ISAC_ROW_SIMD_FALLBACK */","/* ISAC_MVV_FALLBACK */")
        parts.append(("if" if not parts else "else if")+" ("+" && ".join(conditions)+") "+branch)
    original=raw[start:end].decode()
    body="{\n"+"\n".join(parts)+("\nelse " if parts else "")+"{ /* ISAC_MVV_FALLBACK */ /* "+prefix+"dispatch_fallback */\n"+original+"\n}\n}"
    return HEADER+(raw[:start]+body.encode()+raw[end:]).decode()


def confirm_dispatch_selection(selection,performance):
    """The actual generated dispatcher must also win, including its guards."""
    from copy import deepcopy
    result=deepcopy(selection);failures=[];details=[]
    if not isinstance(performance,list):performance=[]
    for choice in selection['geometry_choices']:
        if choice['variant']=='original':continue
        geometry=tuple(choice['geometry'])
        rows=[r for r in performance if isinstance(r,dict) and tuple(r.get(k) for k in ('rows','n','lda','start','offset'))==geometry]
        expected={(c,mode) for c in ('GCC','Clang') for mode in REGIMES}
        keys=[(r.get('compiler'),r.get('regime')) for r in rows]
        valid=len(rows)==4 and all(isinstance(x,str) for key in keys for x in key) and set(keys)==expected
        lows=[]
        for r in rows:
            try:
                a,b=r['original_samples_us'],r['optimized_samples_us']
                stats=summarize_paired_timings(a,b)
                elapsed=r['sample_batch_us']
                valid=valid and r.get('variant')=='adaptive' and r.get('valid') is True and len(a)>=15 and len(a)%2==1 and len(elapsed)==len(a) and all(math.isfinite(x) and x>=20000 for x in elapsed)
                valid=valid and stats['speedup_ci_low']>1 and stats['speedup_cv']<=.10
                if r['regime']=='beyond_llc':valid=valid and r['llc_bytes']>0 and r['working_set_bytes']>=4*r['llc_bytes'] and r['independent_inputs'] is True
                else:valid=valid and r.get('allocated_batch_bytes',r.get('working_set_bytes',0))<=r.get('llc_bytes',0)
                lows.append(stats['speedup_ci_low'])
            except (KeyError,TypeError,ValueError,OverflowError):valid=False
        details.append({'geometry':list(geometry),'confirmed':bool(valid),'worst_ci_low':min(lows) if lows else None})
        if not valid:failures.append(list(geometry))
    result['dispatcher_validation']=details;result['dispatcher_confirmed']=bool(details) and not failures
    if failures:
        result['geometry_choices']=[{'geometry':c['geometry'],'variant':'original' if c['geometry'] in failures else c['variant']} for c in selection['geometry_choices']]
        remaining=sum(c['variant']!='original' for c in result['geometry_choices'])
        result['selected_variant']='adaptive' if remaining else 'original'
        result['decision']='remeasure_pruned_dispatcher' if remaining else 'keep_original'
        result['reason']=(f'Исключены неподтверждённые геометрии; осталось {remaining}. Изменённый диспетчер требует повторной проверки и измерения.'
            if remaining else 'Ни одна геометрия готового диспетчера не подтвердила устойчивый выигрыш; исходник сохранён.')
    elif details:
        result['reason']=f"Готовый диспетчер подтвердил выигрыш для {len(details)} из {len(selection['geometry_choices'])} геометрий на GCC/Clang, в кэше и вне LLC; остальные входы используют оригинал."
    return result


def finish_dispatch_selection(selection,attempt_count):
    from copy import deepcopy
    if selection.get('dispatcher_confirmed') or selection['selected_variant']=='original':return selection
    result=deepcopy(selection);result['selected_variant']='original';result['decision']='keep_original'
    result['geometry_choices']=[{'geometry':c['geometry'],'variant':'original'} for c in selection['geometry_choices']]
    result['reason']=f'После {attempt_count} проверок изменённого диспетчера устойчивый выбор не завершён; исходник сохранён.'
    return result


def replay_dispatch_selection(selection,attempts):
    for attempt in attempts:selection=confirm_dispatch_selection(selection,attempt['performance'])
    return finish_dispatch_selection(selection,len(attempts))
