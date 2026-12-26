"""Lossless N1/N4/leading-vector candidates for independent typed phases.

Every candidate retains the exact original loop as its bounded/alias fallback.
Compiler and full-operation qualification decide whether it can be released.
"""
import json
import re


class PhaseRejected(ValueError):
    pass


def walk(e):
    yield e
    for a in e.get('args', []):
        yield from walk(a)
    for field in ('base','index'):
        if field in e:
            yield from walk(e[field])


def uses(e, usr):
    return any(n.get('usr')==usr for n in walk(e))


def scalar(e, replacements=None):
    replacements=replacements or {}
    op=e['op']
    if op=='value':return replacements.get(e['usr'],e.get('reference',e['name']))
    if op=='constant':return e['source']
    if op=='load':return f'({scalar(e["base"],replacements)})[{scalar(e["index"],replacements)}]'
    if op=='convert':return f'(({e["type"]})({scalar(e["args"][0],replacements)}))'
    args=e.get('args',[])
    if len(args)==1:return f'({op.replace("unary","")}({scalar(args[0],replacements)}))'
    if len(args)==2:return f'({scalar(args[0],replacements)} {op} {scalar(args[1],replacements)})'
    raise PhaseRejected('unsupported scalar expression')


def signature(e):
    return json.dumps(e,sort_keys=True)


def prepare_phase(pattern,source):
    r=pattern['range'];ind=r['induction_usr'];dtype=pattern['phases'][0]['scalar_type']
    if dtype not in {'float','double'} or any(p['scalar_type']!=dtype for p in pattern['phases']):
        raise PhaseRejected('mixed destination precision')
    if r['induction_type'] not in {'int','unsigned int'} or '--' in r['increment']:
        raise PhaseRejected('generator requires forward int induction')
    if pattern['auxiliary_inductions']:raise PhaseRejected('coupled induction needs a separate generator')
    if 'coupled_reduction_accumulators' in pattern['proof_obligations']:raise PhaseRejected('coupled reductions')
    if pattern.get('escaped_reduction_targets'):raise PhaseRejected('reference or call exposes a reduction destination')
    if re.search(r'\b(?:__LINE__|__COUNTER__|__INCLUDE_LEVEL__|__BASE_FILE__|__builtin_LINE|__builtin_COLUMN|source_location|ISAC_NUMERIC_ORIGINAL|ISAC_PHASE_FAST_PATH|ISAC_PHASE_FALLBACK|ISAC_PHASE_ACTIVITY)\b',source):
        raise PhaseRejected('source position or reserved macro is observable')
    start=r['start'];end=r['condition']['args'][1]
    if start.get('type','').replace('const ','') not in {'int','unsigned int'} or end.get('type','').replace('const ','') not in {'int','unsigned int'}:
        raise PhaseRejected('integer range arithmetic required')
    if uses(start,ind) or uses(end,ind) or any(n['op']=='load' for e in (start,end) for n in walk(e)):
        raise PhaseRejected('mutable or memory-valued range')
    phases=pattern['phases'];mode=phases[0]['phase']
    if mode=='update' and len(phases)!=1:raise PhaseRejected('multiple writes need a separate dependence proof')
    inputs={};invariants={}
    for phase in phases:
        target=phase['target']
        if mode=='reduction':
            if target['op']!='value' or not target.get('automatic'):
                raise PhaseRejected('reduction requires an automatic scalar destination')
            if '&' in target.get('declaration_type',''):raise PhaseRejected('reference reduction destination can alias input storage')
            if re.search(r'&\s*\b'+re.escape(target['name'])+r'\b',source):
                raise PhaseRejected('reduction address escapes')
        elif phase['masks']:raise PhaseRejected('masked writes need a separate generator')
        def operands(e):
            if e['op']=='load':
                if e.get('type') not in {dtype,'const '+dtype}:raise PhaseRejected('mixed input precision')
                inputs[signature(e)]=e
                return
            if not uses(e,ind) and not any(n['op']=='load' for n in walk(e)):
                for n in walk(e):
                    if n['op']=='value' and n.get('type','').replace('const ','') in {'float','double'}:invariants[n['usr']]=n
                return
            if e['op']=='value':raise PhaseRejected('induction-valued FP arithmetic needs a conversion generator')
            if e.get('type',dtype).replace('const ','')!=dtype:raise PhaseRejected('mixed intermediate precision')
            for a in e.get('args',[]):operands(a)
        operands(phase['expression'])
        if mode=='update':inputs[signature(target)]=target
    # An automatic reduction value must not be read through an escaped alias.
    # Pointers may only refer to caller data; unknown address-producing calls
    # and mutable overloaded getters never reach this representation.
    targets={p['target']['usr'] for p in phases if mode=='reduction' and p['target']['op']=='value'}
    repeated_target=mode=='reduction' and len(targets)<len(phases)
    if any(n.get('usr') in targets for p in phases for mask in p['masks'] for n in walk(mask)):
        raise PhaseRejected('mask reads a changing reduction destination')
    if any(n.get('usr') in targets for e in inputs.values() for n in walk(e)):
        raise PhaseRejected('reduction target used in an input address')
    def contiguous(e):
        if uses(e['base'],ind):return False
        idx=e['index']
        if idx.get('usr')==ind:return True
        if idx['op'] in {'+','-'} and len(idx.get('args',[]))==2:
            a,b=idx['args']
            # Widening an int/uint affine offset is safe for the guard; wider
            # or otherwise promoted arithmetic needs its own range proof.
            return (a.get('usr')==ind and not uses(b,ind) and not any(n['op']=='load' for n in walk(b))
                    and idx.get('type') in {'int','unsigned int'}
                    and b.get('type','').replace('const ','') in {'int','unsigned int'})
        return False
    layouts={s:contiguous(e) for s,e in inputs.items()}
    memory_layouts=dict(layouts)
    if any(p['masks'] for p in phases):
        # Even taking &a[first] may be undefined for a masked-out first lane.
        # Gather only inside blocks whose masks are all true; copy masked
        # blocks scalarly without creating any speculative element address.
        layouts={s:False for s in inputs}
    if mode=='update' and not all(layouts.values()):raise PhaseRejected('writes require contiguous unit-stride input and output views')
    # Gather-only reductions remain row-serial. A gather is materialized at
    # precisely the scalar addresses and is never called a contiguous load.
    return {'pattern':pattern,'dtype':dtype,'inputs':inputs,'contiguous':layouts,'memory_contiguous':memory_layouts,'invariants':invariants,
            'requires_ordered_reduction':repeated_target,
            'variants':['N1','N4']+(['MVV'] if all(layouts.values()) and len(inputs)>=2 and not any(p['masks'] for p in phases) else [])}


def instrument_phase_code(source, original, fast, fallback):
    if 'ISAC_PHASE_FAST_PATH' in original or 'ISAC_PHASE_FALLBACK' in original:
        raise PhaseRejected('reserved activity marker in original')
    return source.replace('/* ISAC_PHASE_FAST_PATH */',f'/* ISAC_PHASE_FAST_PATH */ ++{fast};').replace(
        '/* ISAC_PHASE_FALLBACK */',f'/* ISAC_PHASE_FALLBACK */ ++{fallback};')


def generate_phase(source,plan,variant,*,parts=None):
    if variant not in plan['variants']:raise PhaseRejected('variant unavailable for these memory views')
    p=plan['pattern'];r=p['range'];t=plan['dtype'];W=8 if t=='float' else 4
    suff='ps' if t=='float' else 'pd';reg='__m256' if t=='float' else '__m256d'
    intr=lambda op:f'_mm256_{op}_{suff}'
    prefix=f'isac_phase_{p["loop_offset"]}_'
    while prefix in source:prefix+='x_'
    ind=r['induction_usr'];mode=p['phases'][0]['phase']
    ordered=mode=='reduction' and (t=='float' or plan.get('ordered_reduction',False)
                                  or plan.get('requires_ordered_reduction',False))
    # Shield user identifiers before substituting generated identifiers. A
    # user's Pi/Plo/Plane names and strings must survive byte-for-byte.
    shields={name:f'{prefix}user_token_{i}' for i,name in enumerate(sorted(set(re.findall(r'\bP[A-Za-z]\w*',source))))}
    def shield(text):return re.sub(r'\bP[A-Za-z]\w*',lambda m:shields.get(m[0],m[0]),text)
    def render(e,replacements=None):
        refs={n['usr']:shield(n.get('reference',n['name'])) for n in walk(e) if n['op']=='value'}
        refs.update(replacements or {})
        return scalar(e,refs)
    def index_at(position):
        return f'(({r["induction_type"]})({position}))'
    name=shields.get(r['induction'],r['induction'])
    uid={s:i for i,s in enumerate(plan['inputs'])};maps=plan['inputs'];phases=p['phases']
    count=4 if variant=='N4' else 1
    start=render(r['start']);end=render(r['condition']['args'][1]);inclusive=r['condition']['op']=='<='
    if r['condition']['op'] not in {'<','<='}:raise PhaseRejected('forward upper bound required')
    # Bounds are evaluated with their original C arithmetic, before widening.
    code=f'{{ {shield(r["initialization"])}; long long Plo=(long long)({start}), Phi=(long long)({end});'
    code+=f' int Pfast=Plo>=0 && Phi>=Plo && Phi<2147483647LL;'
    if inclusive:code+=' if(Pfast)++Phi;'
    code+=f' Pfast=Pfast && Phi-Plo>={W} && Phi-Plo<=1048576; long long Pi=Plo;'
    addresses=[]
    for s,e in maps.items():
        i=uid[s]
        if plan['contiguous'][s]:
            idx=e['index']
            if idx['op'] in {'+','-'}:
                offset=render(idx['args'][1]);op=idx['op']
                minimum='0LL' if idx['type']=='unsigned int' else '(-2147483647LL-1LL)'
                maximum='4294967295LL' if idx['type']=='unsigned int' else '2147483647LL'
                code+=f' if(Pfast){{long long Pd{i}=(long long)({offset}); Pfast=Plo{op}Pd{i}>={minimum} && (Phi-1){op}Pd{i}<={maximum};}}'
            # Only form an in-bounds element address after the range guard.
            code+=f' const {t}* Pa{i}=0; uintptr_t Pu{i}=0; if(Pfast){{Pa{i}=&({render(e,{ind:index_at("Plo")})});Pu{i}=(uintptr_t)Pa{i};Pfast=Pu{i}<=UINTPTR_MAX-(uintptr_t)(Phi-Plo)*sizeof({t});}}'
            addresses.append(i)
    if mode=='update':
        for phase in phases:
            oi=uid[signature(phase['target'])]
            for ii in addresses:
                if oi==ii:continue
                code+=f' if(Pfast) Pfast=Pu{oi}==Pu{ii} || Pu{oi}+(uintptr_t)(Phi-Plo)*sizeof({t})<=Pu{ii} || Pu{ii}+(uintptr_t)(Phi-Plo)*sizeof({t})<=Pu{oi};'
            for value in plan['invariants'].values():
                # A C register parameter cannot have its address taken or
                # alias caller storage. References still need the guard.
                if not value.get('addressable',True):continue
                code+=f' if(Pfast){{uintptr_t Pc=(uintptr_t)&({render(value)}); Pfast=Pc<=UINTPTR_MAX-sizeof({value["type"]}) && (Pc+sizeof({value["type"]})<=Pu{oi} || Pu{oi}+(uintptr_t)(Phi-Plo)*sizeof({t})<=Pc);}}'
    prep=release=''
    primary=next(iter(addresses),None)
    if mode=='update':primary=uid[signature(phases[0]['target'])]
    if variant=='MVV':
        code+=f' int Ppeel=0; if(Pfast){{Ppeel=(int)(((32-Pu{primary}%32)%32)/sizeof({t}));Pfast=(Pu{primary}%sizeof({t}))==0 && Phi-Plo-Ppeel>={W};}}'
        for ii in addresses:
            if ii==primary:continue
            prep+=f' {t}* Ppack{ii}=0; if(Pfast){{Ppack{ii}=({t}*)_mm_malloc((size_t)(Phi-Plo)*sizeof({t}),32);Pfast=Ppack{ii}!=0;}}'
            prep+=f' if(Pfast)for(long long Pq=Plo+Ppeel;Pq<Phi;++Pq)Ppack{ii}[Pq-Plo-Ppeel]=Pa{ii}[Pq-Plo];'
            release+=f' _mm_free(Ppack{ii});'
    setup=code
    code+=prep
    raw=source.encode();replacement_end=p['end_offset']
    if not p['body_source'].lstrip().startswith('{'):
        match=re.match(rb'\s*;',raw[replacement_end:])
        if not match:raise PhaseRejected('statement terminator missing')
        replacement_end+=match.end()
    original=shield(raw[p['loop_offset']:replacement_end].decode())
    # The scalar body is copied exactly for tails, masked chunks and alignment
    # peeling; its induction variable remains the original declared type.
    body=shield(p['body_source']) if p.get('body_source') is not None else None
    if body is None:raise PhaseRejected('lossless body interval missing')
    scalar_step=f'{{ {name}=({r["induction_type"]})Pi; {body}; ++Pi; }}'
    def vex(e,lane,loads):
        op=e['op']
        if op=='load':return loads[signature(e)]
        if not uses(e,ind) and not any(n['op']=='load' for n in walk(e)):
            return f'{intr("set1")}(({t})({render(e)}))'
        args=e.get('args',[])
        if op=='convert' and e['type']==t:return vex(args[0],lane,loads)
        if len(args)==1:
            value=vex(args[0],lane,loads)
            return value if op in {'+','unary+'} else f'{intr("xor")}({intr("set1")}(-0.0{"f" if t=="float" else ""}),{value})'
        if op not in {'+','-','*','/'}:raise PhaseRejected('unsupported vector expression')
        return f'{intr({"+":"add","-":"sub","*":"mul","/":"div"}[op])}({vex(args[0],lane,loads)},{vex(args[1],lane,loads)})'
    def chunk(lane):
        at=f'Pi+{lane*W}';loads={};out=''
        for s,e in maps.items():
            ii=uid[s];v=f'Pv{lane}_{ii}';loads[s]=v
            if plan['contiguous'][s]:
                ptr=f'Pa{ii}+({at})-Plo'
                load='loadu'
                if variant=='MVV':
                    load='load'
                    if ii!=primary:ptr=f'Ppack{ii}+({at})-Plo-Ppeel'
                out+=f' {reg} {v}={intr(load)}({ptr});'
            else:
                out+=f' {t} Pg{lane}_{ii}[{W}] __attribute__((aligned(32)));'
                out+=f' for(int Pl=0;Pl<{W};++Pl)Pg{lane}_{ii}[Pl]={render(e,{ind:index_at(f"({at}+Pl)")})};'
                out+=f' {reg} {v}={intr("load")}(Pg{lane}_{ii});'
        for j,phase in enumerate(phases):
            value=vex(phase['expression'],lane,loads)
            if mode=='reduction' and ordered:
                expression=phase['expression'];op=expression['op']
                if op not in {'+','-'} or len(expression.get('args',[]))!=1:raise PhaseRejected('ordered reduction requires one additive term')
                value=vex(expression['args'][0],lane,loads)
                out+=f' {t} Po{j}_{lane}[{W}] __attribute__((aligned(32))); {intr("store")}(Po{j}_{lane},{value});'
            elif mode=='reduction':out+=f' Ps{j}_{lane}={intr("add")}(Ps{j}_{lane},{value});'
            else:
                oi=uid[signature(phase['target'])]
                if phase.get('recurrent'):
                    expression=phase['expression']
                    if expression['op'] not in {'+','-'} or len(expression.get('args',[]))!=1:raise PhaseRejected('one additive write term required')
                    term=vex(expression['args'][0],lane,loads)
                    value=f'{intr("add" if expression["op"]=="+" else "sub")}({loads[signature(phase["target"])]},{term})'
                out+=f' {intr("storeu")}(({t}*)(Pa{oi}+({at})-Plo),{value});'
        if mode=='reduction' and ordered:
            # Several phases may update the same destination. Keep the
            # original per-element statement order, not phase-major sums.
            out+=f' for(int Pl=0;Pl<{W};++Pl){{'
            for j,phase in enumerate(phases):
                out+=f'{render(phase["target"])}{phase["expression"]["op"]}=Po{j}_{lane}[Pl];'
            out+='}'
        return ' /* ISAC_PHASE_FAST_PATH */ '+out
    fast=''
    if variant=='MVV':fast+=f' for(;Pi<Plo+Ppeel;) {scalar_step}'
    if mode=='reduction' and not ordered:
        fast+=''.join(f' {reg} Ps{j}_{a}={intr("setzero")}();' for j in range(len(phases)) for a in range(count))
    # A diagonal-excluded block is handled scalarly. No ignored element is
    # loaded or multiplied, including NaN/Inf that would change FP flags.
    masks=[m for phase in phases for m in phase['masks']]
    def loop_block(lanes):
        size=lanes*W;part=f' for(;Pi<=Phi-{size};){{'
        if masks:
            mask=' && '.join(render(m,{ind:index_at('(Pi+Pl)')}) for m in masks)
            part+=f' int Pmask=1;for(int Pl=0;Pl<{size};++Pl)if(!({mask}))Pmask=0; if(!Pmask){{long long Pstop=Pi+{size};for(;Pi<Pstop;){scalar_step}}}else{{'
        part+=''.join(chunk(a) for a in range(lanes))+f' Pi+={size};'
        if masks:part+='}'
        return part+'}'
    if count==4:fast+=loop_block(4)
    fast+=loop_block(1)
    if mode=='reduction' and not ordered:
        for j,phase in enumerate(phases):
            value=f'Ps{j}_0'
            if count==4:value=f'{intr("add")}({intr("add")}(Ps{j}_0,Ps{j}_1),{intr("add")}(Ps{j}_2,Ps{j}_3))'
            fast+=f' {t} Plane{j}[{W}] __attribute__((aligned(32)));{intr("store")}(Plane{j},{value});'
            total='((PlaneJ[0]+PlaneJ[1])+(PlaneJ[2]+PlaneJ[3]))'
            if W==8:total=f'({total}+((PlaneJ[4]+PlaneJ[5])+(PlaneJ[6]+PlaneJ[7])))'
            fast+=f' {render(phase["target"])}+={total.replace("PlaneJ",f"Plane{j}")};'
    fast+=f' for(;Pi<Phi;){scalar_step} {name}=({r["induction_type"]})Phi;'
    if parts is not None:
        def names(text):
            text=re.sub(r'\bP([A-Za-z]\w*)\b',lambda m:prefix+m[1],text)
            for user,placeholder in shields.items():text=text.replace(placeholder,user)
            return text
        parts.update(setup=names(setup),preparation=names(prep),release=names(release),
                     compute=names(f' if(Pfast){{ {fast} }}else{{ {original} }}'),
                     prefix=prefix,pack_slots=[ii for ii in addresses if ii!=primary] if variant=='MVV' else [])
    code+=f' if(Pfast){{ {fast} }}else{{ /* ISAC_PHASE_FALLBACK */ {original} }} {release} }}'
    # Fresh identifiers are isolated from user declarations and macros.
    code=re.sub(r'\bP([A-Za-z]\w*)\b',lambda m:prefix+m[1],code)
    for user,placeholder in shields.items():code=code.replace(placeholder,user)
    for user,placeholder in shields.items():original=original.replace(placeholder,user)
    return '\n#ifdef ISAC_NUMERIC_ORIGINAL\n'+original+'\n#else\n'+code+'\n#endif\n'


def generate_phase_candidate(source,plans,variant,profile=None):
    selected=[p for p in plans if variant in p['variants']]
    if not selected:raise PhaseRejected('no supported phase for variant')
    raw=source.encode()
    for plan in sorted(selected,key=lambda p:p['pattern']['loop_offset'],reverse=True):
        p=plan['pattern'];replacement=generate_phase(source,plan,variant)
        end=p['end_offset']
        if not p['body_source'].lstrip().startswith('{'):
            match=re.match(rb'\s*;',source.encode()[end:])
            if not match:raise PhaseRejected('statement terminator missing')
            end+=match.end()
        if profile:
            checks=' && '.join(f'(({name})==({value}))' for name,value in profile['captured_scalar_values'].items())
            original=source.encode()[p['loop_offset']:end].decode()
            replacement='{ if('+checks+') {\n'+replacement+'\n} else {\n'+original+'\n} }'
        raw=raw[:p['loop_offset']]+replacement.encode()+raw[end:]
    return b'#include <immintrin.h>\n#include <stdint.h>\n'+raw
