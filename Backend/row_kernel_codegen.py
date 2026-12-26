"""N1/N4/MVV generators sharing explicit dot, coefficient and tiled update IR."""
from __future__ import annotations
import re
from .row_kernel_ir import cpp

MAX_ROW_ELEMENTS = 1_048_576
HEADER = "#include <immintrin.h>\n#include <cstdint>\n"


def generate_row_candidate(source, shape, variant):
    from .checked_leading_vectors import numeric_config
    ir=shape.kernel_ir; config=numeric_config(shape.scalar_type); W=config["width"]
    t=shape.scalar_type; suffix="ps" if t=="float" else "pd"; reg="__m256" if t=="float" else "__m256d"
    intrinsic=lambda op: f"_mm256_{op}_{suffix}"
    values={"ROWMATRIX":ir.matrix.parameter,"ROWVECTOR":ir.vector.parameter}
    a,v="ROWMATRIX","ROWVECTOR"
    for name,expr in zip(("ROWRS","ROWCS","ROWOFFSET","ROWVS","ROWVO"),
                         (ir.matrix.row_stride,ir.matrix.column_stride,ir.matrix.offset,ir.vector.column_stride,ir.vector.offset)):
        values[name]=cpp(expr,wide=True)
    rs,cs,off,vs,vo="ROWRS","ROWCS","ROWOFFSET","ROWVS","ROWVO"
    roles=dict(shape.role_expressions)
    rows,start,n,gamma="ROWCOUNT","ROWSTART","ROWEND","ROWGAMMA"
    values.update({name:cpp(roles[k]) for name,k in zip((rows,start,n,gamma),("rows","start","n","gamma"))})
    # Keep the actual typed local coefficient rather than re-evaluating its
    # initializer with different floating-point promotions.
    values[gamma]=shape.gamma
    separate_ranges=ir.reduction_start!=ir.update_start or ir.reduction_end!=ir.update_end
    write_start,write_end,access_end=('Pustart','Puend','Paccessend') if separate_ranges else ('Pstart','Pn','Pn')
    range_setup=''
    if separate_ranges:
        values['ROWUSTART']=cpp(ir.update_start);values['ROWUEND']=cpp(ir.update_end)
        range_setup='\n    const int Pustart=ROWUSTART, Puend=ROWUEND; const int Paccessend=Pn>Puend ? Pn : Puend;'
    prefix=f"isac_rows_{shape.loop_offset}_"
    while re.search(r"\b"+re.escape(prefix)+r"\w*",source): prefix+="x_"
    raw=source.encode();original=raw[shape.loop_offset:shape.end_offset].decode()

    def load(pointer,index,stride):
        gather=intrinsic("set")+"("+", ".join(f"{pointer}[({index})+{lane}*{stride}]" for lane in reversed(range(W)))+")"
        return f"({stride}==1 ? {intrinsic('loadu')}({pointer}+({index})) : {gather})"

    vector_load=load(v,"Pvo+Pi*Pvs","Pvs")
    matrix_load=load("Prow","Pi*Pcs","Pcs")
    dot=[]
    accumulators=4 if variant=="N4" else 1
    for j in range(accumulators): dot.append(f"{reg} Ps{j}={intrinsic('setzero')}();")
    if variant=="N4":
        dot.append(f"for (; Pi<=Pn-{4*W}; Pi+={4*W}) {{")
        for j in range(4):
            ml=load("Prow",f"(Pi+{j*W})*Pcs","Pcs")
            vl=load(v,f"Pvo+(Pi+{j*W})*Pvs","Pvs")
            dot.append(f"Ps{j}={intrinsic('add')}(Ps{j},{intrinsic('mul')}({ml},{vl}));")
        dot.append("}")
    if variant=="MVV":
        # Leading vectors are prepared for actual address residues, including
        # strided vectors. The complete dot precedes every update tile.
        dot.append(f"for (int Pj=0;Pj<Pwidth;Pj+={W}) {{")
        dot.append(f"Pi=Pstart-Pleft+Pj; const {reg} Pu={intrinsic('load')}(Pleaders+Pslot*Ppitch+Pj); {reg} Px;")
        dot.append(f"if(Pi>=Pstart && Pi<=Pn-{W}) Px=Pcs==1 ? {intrinsic('load')}(Prow+Pi) : {matrix_load};")
        dot.append(f"else {{ alignas(32) {t} Pedge[{W}]={{0}}; for(int Pl=0;Pl<{W};++Pl) if(Pi+Pl>=Pstart && Pi+Pl<Pn) Pedge[Pl]=Prow[(Pi+Pl)*Pcs]; Px={intrinsic('load')}(Pedge); }}")
        dot.append(f"Ps0={intrinsic('add')}(Ps0,{intrinsic('mul')}(Px,Pu)); }} Pi=Pn;")
    else:
        dot.append(f"for (; Pi<=Pn-{W}; Pi+={W}) Ps0={intrinsic('add')}(Ps0,{intrinsic('mul')}({matrix_load},{vector_load}));")
    if accumulators==4:
        dot.append(f"Ps0={intrinsic('add')}({intrinsic('add')}(Ps0,Ps1),{intrinsic('add')}(Ps2,Ps3));")
    dot.append(f"alignas(32) {t} Planes[{W}]; {intrinsic('store')}(Planes,Ps0);")
    lane_sum="((Planes[0]+Planes[1])+(Planes[2]+Planes[3]))"
    if W==8: lane_sum="("+lane_sum+"+((Planes[4]+Planes[5])+(Planes[6]+Planes[7])))"
    dot.append(f"{t} Pscalar={lane_sum};")
    dot.append(f"for (; Pi<Pn; ++Pi) Pscalar+=Prow[Pi*Pcs]*{v}[Pvo+Pi*Pvs];")
    dot.append(f"Pscalar*=({gamma});")
    dot.append(f"const {reg} Pscale={intrinsic('set1')}(Pscalar);")
    # Update tiles share one complete coefficient. No partial dot/update calls.
    update=f"""
        /* ISAC_ROW_UPDATE */
        for (int Ptile={write_start}; Ptile<{write_end};) {{
            const int Pend=Ptile+({write_end}-Ptile<8192 ? {write_end}-Ptile : 8192);
            Pi=Ptile;
            for (; Pi<=Pend-{W}; Pi+={W}) {{
                const {reg} Pnext={intrinsic('sub')}({matrix_load},{intrinsic('mul')}(Pscale,{vector_load}));
                if (Pcs==1) {intrinsic('storeu')}(Prow+Pi,Pnext);
                else {{ {intrinsic('store')}(Planes,Pnext); for(int Pl=0;Pl<{W};++Pl) Prow[(Pi+Pl)*Pcs]=Planes[Pl]; }}
            }}
            for (;Pi<Pend;++Pi) Prow[Pi*Pcs]-=Pscalar*{v}[Pvo+Pi*Pvs];
            Ptile=Pend;
        }}"""
    matrix_extent=f"(Prows-1)*Prs+({access_end}-1)*Pcs+Poff+1"
    rowptr=ir.matrix.layout=="row_pointers"
    matrix_base=f"{a}[Pr]+Poff" if rowptr else f"{a}+Poff+Pr*Prs"
    guard=f"""
    const long long Prs={rs}, Pcs={cs}, Poff={off}, Pvs={vs}, Pvo={vo};
    const int Prows={rows}, Pstart={start}, Pn={n};{range_setup}
    bool Pfast=Prows>=2 && Prows<=1024 && Pstart>=0 && Pstart<Pn && Pn<={MAX_ROW_ELEMENTS}
        && Pn-Pstart>={2*W} && Pcs>0 && Pcs<=1048576 && Pvs>0 && Pvs<=1048576
        && Poff>=0 && Poff<=2147483647 && Pvo>=0 && Pvo<=2147483647
        && Prs>=0 && Prs<=1048576;
    if(Pfast) Pfast=({matrix_extent})<=2147483647LL && Pvo+({access_end}-1)*Pvs<2147483647LL;
    const auto Pv=reinterpret_cast<std::uintptr_t>({v});
    std::uintptr_t Pvb=0;
    if(Pfast) {{
        Pvb=static_cast<std::uintptr_t>(Pvo+({access_end}-1)*Pvs+1)*sizeof({t});
        Pfast=Pv<=UINTPTR_MAX-Pvb;
    }}
    """
    if separate_ranges:
        guard+=f'\n    Pfast=Pfast && {write_start}>=0 && {write_end}>={write_start} && {write_end}<={MAX_ROW_ELEMENTS};\n'
    if rowptr:
        guard+=f"""
    if(Pfast) {{
        const auto Ptable=reinterpret_cast<std::uintptr_t>({a});
        const auto Ptb=static_cast<std::uintptr_t>(Prows)*sizeof({t}*);
        Pfast=Ptable<=UINTPTR_MAX-Ptb;
        for(int Pr=0;Pfast && Pr<Prows;++Pr) {{
            const auto Pa=reinterpret_cast<std::uintptr_t>({a}[Pr]);
            const auto Pab=static_cast<std::uintptr_t>(Poff+({access_end}-1)*Pcs+1)*sizeof({t});
            Pfast=Pa<=UINTPTR_MAX-Pab && (Pa+Pab<=Pv || Pv+Pvb<=Pa)
                && (Pa+Pab<=Ptable || Ptable+Ptb<=Pa);
            for(int Pother=0;Pfast && Pother<Pr;++Pother) {{
                const auto Pb=reinterpret_cast<std::uintptr_t>({a}[Pother]);
                Pfast=Pa+Pab<=Pb || Pb+Pab<=Pa;
            }}
        }}
    }}"""
    else:
        guard+=f"""
    if(Pfast) {{
        const auto Pa=reinterpret_cast<std::uintptr_t>({a});
        const auto Pab=static_cast<std::uintptr_t>({matrix_extent})*sizeof({t});
        // Prove independence for row-major or column-major affine layouts.
        Pfast=(Prs>=({access_end}-1)*Pcs+1 || (Prs==1 && Pcs>=Prows))
            && Pa<=UINTPTR_MAX-Pab && (Pa+Pab<=Pv || Pv+Pvb<=Pa);
    }}"""
    prepare="";release=""
    if variant=="MVV":
        prepare=f"""
    const int Ppitch=Pfast ? ((Pn-Pstart+{2*W-1})/{W})*{W} : 0;
    {t}* Pleaders=nullptr;
    if(Pfast) {{
        Pleaders=static_cast<{t}*>(_mm_malloc(static_cast<std::size_t>(Ppitch)*{W}*sizeof({t}),32));
        Pfast=Pleaders!=nullptr;
    }}
    if(Pfast) {{
        /* ISAC_MVV_PREPARE */
        bool Pused[{W}]={{false}};
        for(int Pr=0;Pr<Prows;++Pr) {{ auto* Prow={matrix_base}; Pused[(reinterpret_cast<std::uintptr_t>(Prow+Pstart*Pcs)%32)/sizeof({t})]=true; }}
        for(int Pslot=0;Pslot<{W};++Pslot) if(Pused[Pslot])
            for(int Pj=0;Pj<Ppitch;++Pj)
                Pleaders[Pslot*Ppitch+Pj]=(Pj>=Pslot && Pj<Pslot+Pn-Pstart) ? {v}[Pvo+(Pstart+Pj-Pslot)*Pvs] : 0;
    }}"""
        release="if(Pleaders) _mm_free(Pleaders);"
    prepare_row=""
    if variant=="MVV":
        prepare_row=f"const int Pslot=(reinterpret_cast<std::uintptr_t>(Prow+Pstart*Pcs)%32)/sizeof({t}), Pleft=Pslot, Pwidth=((Pleft+Pn-Pstart+{W-1})/{W})*{W};"
    row_body=f"""auto* Prow={matrix_base};
            {prepare_row}
            int Pi=Pstart;
            /* ISAC_ROW_DOT */
            {' '.join(dot)}
            {update}"""
    fast_body=f'''for(int Pr=0;Pr<Prows;++Pr) {{
            auto* Prow={matrix_base};
            {prepare_row}
            int Pi=Pstart;
            /* ISAC_ROW_DOT */
            {' '.join(dot)}
            {update}
        }}'''
    if variant in {'N1','N4'} and ir.matrix.layout=='flat' and ir.matrix.row_stride==('constant',1):
        # Column-major: SIMD lanes represent independent rows. Each lane keeps
        # the original order of additions; columns are never partially updated
        # before their complete coefficients have been formed.
        def group(count):
            parts=[f'{reg} Pc{j}={intrinsic("setzero")}();' for j in range(count)]
            parts.append('/* ISAC_ROW_DOT: independent rows */ for(int Pi=Pstart;Pi<Pn;++Pi) {')
            parts.append(f'const {reg} Pu={intrinsic("set1")}({v}[Pvo+Pi*Pvs]);')
            for j in range(count):
                address=f'{a}+Poff+Pr+{j*W}+Pi*Pcs'
                parts.append(f'Pc{j}={intrinsic("add")}(Pc{j},{intrinsic("mul")}({intrinsic("loadu")}({address}),Pu));')
            parts.append('}')
            for j in range(count):parts.append(f'Pc{j}={intrinsic("mul")}(Pc{j},{intrinsic("set1")}({gamma}));')
            parts.append(f'/* ISAC_ROW_UPDATE */ for(int Ptile={write_start};Ptile<{write_end};) {{ const int Pend=Ptile+({write_end}-Ptile<8192 ? {write_end}-Ptile : 8192); for(int Pi=Ptile;Pi<Pend;++Pi) {{')
            parts.append(f'const {reg} Pu={intrinsic("set1")}({v}[Pvo+Pi*Pvs]);')
            for j in range(count):
                address=f'{a}+Poff+Pr+{j*W}+Pi*Pcs'
                parts.append(f'{intrinsic("storeu")}({address},{intrinsic("sub")}({intrinsic("loadu")}({address}),{intrinsic("mul")}(Pc{j},Pu)));')
            parts.append('} Ptile=Pend; }')
            return ' '.join(parts)
        fast_body='int Pr=0;'
        if variant=='N4':fast_body+=f'for(;Pr<=Prows-{4*W};Pr+={4*W}) {{ {group(4)} }}'
        fast_body+=f'for(;Pr<=Prows-{W};Pr+={W}) {{ {group(1)} }} for(;Pr<Prows;++Pr) {{ {row_body} }}'
    fast_marker="ISAC_MVV_FAST_PATH" if variant=="MVV" else "ISAC_ROW_SIMD_FAST_PATH"
    fallback_marker="ISAC_MVV_FALLBACK" if variant=="MVV" else "ISAC_ROW_SIMD_FALLBACK"
    code=f"""{{
    // ISAC_ROW_PHASES: complete dot -> coefficient -> tiled update; {variant}
    {guard}
    {prepare}
    if(Pfast) {{
        /* {fast_marker} */
        {fast_body}
    }} else {{
        /* {fallback_marker} */
        ROWORIGINAL
    }}
    {release}
}}"""
    # Substitute before inserting user code, so parameter names remain data.
    code=re.sub(r"\bP([A-Za-z]\w*)\b",lambda m:prefix+m[1],code)
    values["ROWORIGINAL"]=original
    code=re.sub(r"\b(?:"+"|".join(values)+r")\b",lambda m:values[m[0]],code)
    return HEADER+(raw[:shape.loop_offset]+code.encode()+raw[shape.end_offset:]).decode()
