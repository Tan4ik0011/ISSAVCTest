"""Trusted N1/N4 generators for the checked FP64/FP32 row kernel."""
from __future__ import annotations

import re

from .checked_leading_vectors import analyze_leading_vectors, build_leading_vectors_candidate, numeric_config
from .checked_transformations import PlanRejected

ROW_VARIANTS = ("N1", "N4", "MVV")


def build_row_simd_candidate(source, plan, variant):
    if variant not in {"N1", "N4"}:
        raise PlanRejected("unknown_variant", "requires N1 or N4")
    # Repeat source hash, offsets and semantic checks through the existing generator.
    build_leading_vectors_candidate(source, plan)
    shape = analyze_leading_vectors(source,loop_offset=plan.loop_offset)
    from .row_kernel_codegen import generate_row_candidate
    return generate_row_candidate(source,shape,variant)


def _legacy_row_simd_candidate(source, shape, variant):
    config = numeric_config(shape.scalar_type)
    W = config["width"]
    raw = source.encode("utf-8")
    prefix = f"isac_native_{shape.loop_offset}_"
    while re.search(r"\b"+re.escape(prefix)+r"\w*",source):
        prefix += "x_"
    roles = (shape.matrix,shape.vector,shape.rows,shape.lda,shape.start,shape.upper,shape.gamma)
    a,v,rows,lda,start,n,gamma = (f"NROLE{i}" for i in range(7))
    dot = f"""
            for (; Pi + {W} <= {n}; Pi += {W})
                Ps0 = _mm256_add_pd(Ps0, _mm256_mul_pd(_mm256_loadu_pd({a}+Pbase+Pi), _mm256_loadu_pd({v}+Pi)));
            if (Pi < {n}) {{
                alignas(32) double Px[{W}] = {{0}}, Pu[{W}] = {{0}};
                for (int Pl=0; Pl<{W} && Pi+Pl<{n}; ++Pl) {{ Px[Pl]={a}[Pbase+Pi+Pl]; Pu[Pl]={v}[Pi+Pl]; }}
                Ps0 = _mm256_add_pd(Ps0, _mm256_mul_pd(_mm256_load_pd(Px), _mm256_load_pd(Pu)));
            }}"""
    if variant == "N4":
        dot = f"""
            __m256d Ps1=Ps0, Ps2=Ps0, Ps3=Ps0;
            for (; Pi + {4*W} <= {n}; Pi += {4*W}) {{
                Ps0 = _mm256_add_pd(Ps0, _mm256_mul_pd(_mm256_loadu_pd({a}+Pbase+Pi), _mm256_loadu_pd({v}+Pi)));
                Ps1 = _mm256_add_pd(Ps1, _mm256_mul_pd(_mm256_loadu_pd({a}+Pbase+Pi+{W}), _mm256_loadu_pd({v}+Pi+{W})));
                Ps2 = _mm256_add_pd(Ps2, _mm256_mul_pd(_mm256_loadu_pd({a}+Pbase+Pi+{2*W}), _mm256_loadu_pd({v}+Pi+{2*W})));
                Ps3 = _mm256_add_pd(Ps3, _mm256_mul_pd(_mm256_loadu_pd({a}+Pbase+Pi+{3*W}), _mm256_loadu_pd({v}+Pi+{3*W})));
            }}
            if (Pi+{W}<={n}) {{ Ps0=_mm256_add_pd(Ps0,_mm256_mul_pd(_mm256_loadu_pd({a}+Pbase+Pi),_mm256_loadu_pd({v}+Pi))); Pi+={W}; }}
            if (Pi+{W}<={n}) {{ Ps1=_mm256_add_pd(Ps1,_mm256_mul_pd(_mm256_loadu_pd({a}+Pbase+Pi),_mm256_loadu_pd({v}+Pi))); Pi+={W}; }}
            if (Pi+{W}<={n}) {{ Ps2=_mm256_add_pd(Ps2,_mm256_mul_pd(_mm256_loadu_pd({a}+Pbase+Pi),_mm256_loadu_pd({v}+Pi))); Pi+={W}; }}
            if (Pi<{n}) {{
                alignas(32) double Px[{W}]={{0}}, Pu[{W}]={{0}};
                for (int Pl=0; Pl<{W} && Pi+Pl<{n}; ++Pl) {{ Px[Pl]={a}[Pbase+Pi+Pl]; Pu[Pl]={v}[Pi+Pl]; }}
                const __m256d Pt=_mm256_mul_pd(_mm256_load_pd(Px),_mm256_load_pd(Pu));
                switch (((Pi-{start})/{W})%4) {{
                    case 0: Ps0=_mm256_add_pd(Ps0,Pt); break;
                    case 1: Ps1=_mm256_add_pd(Ps1,Pt); break;
                    case 2: Ps2=_mm256_add_pd(Ps2,Pt); break;
                    case 3: Ps3=_mm256_add_pd(Ps3,Pt); break;
                }}
            }}
            Ps0=_mm256_add_pd(_mm256_add_pd(Ps0,Ps1),_mm256_add_pd(Ps2,Ps3));"""
    code = f"""{{
    // ISAC_ROW_SIMD_POLICY: {variant}; {shape.scalar_type}; atol={config['atol']} rtol={config['rtol']}; -mavx2 -ffp-contract=off
    bool Pfast={rows}>=2 && {lda}>0 && {start}>=0 && {start}<{n}
        && {n}<={lda} && {n}<=8192 && {n}-{start}>={2*W}
        && static_cast<long long>({rows})*{lda}<={2147483647-W}LL;
    if (Pfast) {{
        const auto Pa=reinterpret_cast<std::uintptr_t>({a}), Pv=reinterpret_cast<std::uintptr_t>({v});
        const auto Pab=static_cast<std::uintptr_t>({rows})*{lda}*sizeof(double);
        const auto Pvb=static_cast<std::uintptr_t>({n})*sizeof(double);
        Pfast=Pa<=UINTPTR_MAX-Pab && Pv<=UINTPTR_MAX-Pvb && (Pa+Pab<=Pv || Pv+Pvb<=Pa);
    }}
    if (Pfast) {{
        /* ISAC_ROW_SIMD_FAST_PATH */
        for (int Pr=0; Pr<{rows}; ++Pr) {{
            const int Pbase=Pr*{lda};
            int Pi={start};
            __m256d Ps0=_mm256_setzero_pd();
            {dot}
            alignas(32) double Planes[{W}]; _mm256_store_pd(Planes,Ps0);
            const __m256d Pscale=_mm256_set1_pd({"((Planes[0]+Planes[1])+(Planes[2]+Planes[3]))" if W==4 else "(((Planes[0]+Planes[1])+(Planes[2]+Planes[3]))+((Planes[4]+Planes[5])+(Planes[6]+Planes[7])))"}*{gamma});
            for (Pi={start}; Pi+{W}<={n}; Pi+={W})
                _mm256_storeu_pd({a}+Pbase+Pi,_mm256_sub_pd(_mm256_loadu_pd({a}+Pbase+Pi),_mm256_mul_pd(Pscale,_mm256_loadu_pd({v}+Pi))));
            if (Pi<{n}) {{
                alignas(32) double Px[{W}]={{0}}, Pu[{W}]={{0}};
                for (int Pl=0; Pl<{W} && Pi+Pl<{n}; ++Pl) {{ Px[Pl]={a}[Pbase+Pi+Pl]; Pu[Pl]={v}[Pi+Pl]; }}
                _mm256_store_pd(Px,_mm256_sub_pd(_mm256_load_pd(Px),_mm256_mul_pd(Pscale,_mm256_load_pd(Pu))));
                for (int Pl=0; Pl<{W} && Pi+Pl<{n}; ++Pl) {a}[Pbase+Pi+Pl]=Px[Pl];
            }}
        }}
    }} else {{
        /* ISAC_ROW_SIMD_FALLBACK */
        NORIGINAL
    }}
}}"""
    fallback = raw[shape.loop_offset:shape.end_offset].decode("utf-8")
    if shape.scalar_type=="float":
        code = re.sub(r"\bdouble\b","float",code).replace("__m256d","__m256").replace("_pd(","_ps(")

    def substitute(match):
        if match.group(0) == "NORIGINAL":
            return fallback
        if match.group(2) is not None:
            return roles[int(match.group(2))]
        return prefix+match.group(1)

    code = re.sub(r"\b(?:P([A-Za-z]\w*)|NROLE([0-6])|NORIGINAL)\b",substitute,code)
    return "#include <immintrin.h>\n#include <cstdint>\n"+(raw[:shape.loop_offset]+code.encode()+raw[shape.end_offset:]).decode()


def build_row_candidates(source,plan):
    return {"N1":build_row_simd_candidate(source,plan,"N1"),
            "N4":build_row_simd_candidate(source,plan,"N4"),
            "MVV":build_leading_vectors_candidate(source,plan)}
