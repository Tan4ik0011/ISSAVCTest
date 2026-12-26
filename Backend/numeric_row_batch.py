"""Verify every streaming input in one bounded native comparison per build.

The two whole functions share the original translation unit and its helpers.
Their caller-owned storage, return, errno and floating-point flags are checked.
No observation is replaced by a checksum of rounded values.
"""
from __future__ import annotations
import json,re
from .numeric_harness import CPP_SUPPORT,scalar_kind,PRIMITIVE_KINDS
from .row_kernel_codegen import HEADER
from .row_portfolio_harness import instrument_generated_row_code
from .numeric_dot_regions import array_type
from .numeric_phase_codegen import instrument_phase_code


def build_streaming_verifier(exp,raw,profile,label):
    fn=exp.fn;source=exp.raw.decode();candidate=raw.decode();original=exp.raw
    if fn['usr'] in fn.get('callees',[]):raise ValueError('recursive whole-function comparison requires a separate observer')
    if re.search(r'\b(?:__func__|__FUNCTION__|__PRETTY_FUNCTION__)\b',source):raise ValueError('function name is observable')
    prefix='isac_numeric_owned_'
    while prefix in source:prefix+='x_'
    reference=prefix+'reference';fast=prefix+'fast';fallback=prefix+'fallback'
    # Offsets come from the original AST; every candidate only inserts text.
    tail=len(original)-fn['end'];end=len(raw)-tail if tail else len(raw)
    identifier=fn['name'].split('::')[-1]
    start=fn['start'];clone=original[start:fn['end']]
    # Use the actual AST location, never a signature-like comment.
    phase_profile=profile.get('phase_profile',False)
    region=None if phase_profile else next(r for r in exp.row_regions if r['function_usr']==fn['usr'] and r['shape'].loop_offset==profile['region_offset'])
    offset=(next(p['pattern']['function_offset'] for p in exp.phase_plans if p['pattern']['function_usr']==fn['usr']) if phase_profile else region['shape'].function_offset)-start
    if clone[offset:offset+len(identifier)]!=identifier.encode():raise ValueError('reference identifier mismatch')
    clone=clone[:offset]+reference.encode()+clone[offset+len(identifier):]
    if label.startswith('rows_'):
        candidate=instrument_generated_row_code(candidate,source,region['shape'])
        candidate=candidate.replace(' ++::fast_hits;',f' ++::{fast};').replace(' ++::fallback_hits;',f' ++::{fallback};')
        # Instrumentation inserts before the function end. Locate the original
        # suffix, which is byte-identical and may contain further declarations.
        end=len(candidate.encode())-tail if tail else len(candidate.encode())
    if label.startswith('phases_'):
        candidate=instrument_phase_code(candidate,source,'::'+fast,'::'+fallback)
        end=len(candidate.encode())-tail if tail else len(candidate.encode())
    combined=candidate.encode()[:end]+b'\n'+clone+b'\n'+candidate.encode()[end:]
    # These declarations precede the source, because checked regions count
    # native and fallback paths directly during qualification.
    combined=(f'static int {fast}=0,{fallback}=0;\n'.encode()+combined).decode()
    qualified_reference='::'.join([*fn['name'].split('::')[:-1],reference])
    fields=[];initial=[];setup=[];checks=[];snapshots=[]
    roles=fn['bound_parameter_roles']
    for i,p in enumerate(fn['parameters']):
        typ=p['canonical_type'].replace('__restrict','').replace('restrict','')
        fields.append(f'using V{i}=std::remove_cv_t<std::remove_reference_t<{typ}>>; isac_harness::Owner<V{i}> owner{i}; V{i} arg{i};')
        initial.append(f'arg{i}(owner{i}.get(offset))')
        if scalar_kind(p) in PRIMITIVE_KINDS:
            value=profile['captured_scalar_values'][p['name']]
            setup.append(f'arg{i}=static_cast<V{i}>({value});')
            snapshots.append(f'auto before{i}=a.arg{i};')
            checks.append(f'if(std::memcmp(&a.arg{i},&before{i},sizeof(a.arg{i})) || std::memcmp(&a.arg{i},&b.arg{i},sizeof(a.arg{i})))return 84;')
        elif array_type(p['canonical_type']):
            snapshots.append(f'auto before{i}=a.arg{i};')
            checks.append(f'for(std::size_t q=0;q<a.arg{i}.size();++q){{auto x=a.arg{i}[q],y=b.arg{i}[q];if(std::memcmp(&x,&before{i}[q],sizeof(x))==0){{if(std::memcmp(&x,&y,sizeof(x)))return 84;}}else if(!equal_value(x,y))return 85;}}')
        else:
            # The streaming planner admits only owned flat FP pointers.
            snapshots.append(f'using E{i}=std::remove_cv_t<std::remove_pointer_t<Case::V{i}>>; std::vector<E{i}> before{i}(a.owner{i}.data.get(),a.owner{i}.data.get()+a.owner{i}.extent);')
            checks.append(f'if(a.owner{i}.extent!=b.owner{i}.extent)return 83; for(std::size_t q=0;q<a.owner{i}.extent;++q){{auto x=a.owner{i}.data[q],y=b.owner{i}.data[q]; if(std::memcmp(&x,&before{i}[q],sizeof(x))==0){{if(std::memcmp(&x,&y,sizeof(x)))return 84;}}else if(!equal_value(x,y))return 85;}}')
    args=','.join(f'a.arg{i}' for i in range(len(fn['parameters'])))
    args_b=','.join(f'b.arg{i}' for i in range(len(fn['parameters'])))
    returned=fn['return_kind']!='VOID'
    call_a=('auto ra=' if returned else '')+f'{qualified_reference}({args});'
    call_b=('auto rb=' if returned else '')+f'{fn["name"]}({args_b});'
    return_check='if(!equal_value(ra,rb))return 86;' if returned else ''
    path_check=f'if({fast}<{profile["batch_count"]})return 88;' if label.startswith(('rows_','phases_')) else ''
    bank_activity_check=(f'\n#ifndef ISAC_NUMERIC_ORIGINAL\nif({fast}==before_fast)return 88;\n#endif\n' if label.startswith('phases_') else '')
    combined_path=exp.directory/(label+'-paired-source.cpp');combined_path.write_text(combined)
    # Keep the source in an include so __FILE__ remains mapped by build flags.
    code=CPP_SUPPORT+f'''
template<class T>static bool equal_value(T a,T b){{
 if constexpr(!std::is_floating_point_v<T>)return a==b;
 else {{if(std::isnan(a)||std::isnan(b))return std::isnan(a)&&std::isnan(b);
 if(std::isinf(a)||std::isinf(b))return a==b;
 return std::fabs(double(a)-double(b))<=(sizeof(T)==4?1e-6:1e-12)+(sizeof(T)==4?1e-5:1e-10)*std::fabs(double(a));}}
}}
#define main {prefix}unused_main
#include {json.dumps(str(combined_path))}
#undef main
int main(){{
 const int logical_n={profile['n']},count={profile['batch_count']};const std::size_t offset={profile['offset']};
 isac_harness::dim=std::max(logical_n,1);isac_harness::capacity=std::max<std::size_t>(64,(isac_harness::dim+4)*(isac_harness::dim+4));
 struct Case{{ {' '.join(fields)} Case(std::size_t offset):{','.join(initial)}{{ {' '.join(setup)} }} }};
 std::vector<std::unique_ptr<Case>> originals,candidates;
 isac_harness::state={profile['seed']};for(int i=0;i<count;++i)originals.emplace_back(new Case(offset));
 isac_harness::state={profile['seed']};for(int i=0;i<count;++i)candidates.emplace_back(new Case(offset));
 for(int i=0;i<count;++i){{auto&a=*originals[i];auto&b=*candidates[i]; {' '.join(snapshots)}
 errno=0;std::feclearexcept(FE_ALL_EXCEPT); {call_a} const int ae=errno,af=std::fetestexcept(FE_ALL_EXCEPT);
 const int before_fast={fast}; errno=0;std::feclearexcept(FE_ALL_EXCEPT); {call_b} const int be=errno,bf=std::fetestexcept(FE_ALL_EXCEPT);
 {bank_activity_check}
 if(ae!=be||af!=bf)return 87; {return_check} {' '.join(checks)}
 }}
 {path_check}
 std::printf("ISAC_STREAM_VERIFIED:%d:%d:%d\\n",count,{fast},{fallback});return 0;
}}
'''
    return code,combined_path


def verify_streaming_batch(exp,label,raw,profile,compilers):
    checks=[]
    try:code,combined=build_streaming_verifier(exp,raw,profile,label)
    except ValueError as exc:return {'correct':False,'reason':'streaming_observer_unavailable','detail':str(exc),'checks':[]}
    harness=exp.directory/(label+'-paired.cpp');harness.write_text(code)
    for name,c,cpp in compilers:
        for mode in ('optimized','asan_ubsan','forced_fallback'):
            flags=[*exp.context.arguments,'-O3' if mode=='optimized' else '-O1','-mavx2','-ffp-contract=off',f'-fmacro-prefix-map={combined}={exp.original_path}']
            if mode!='optimized':flags+=['-fsanitize=address,undefined','-fno-sanitize-recover=all','-fno-omit-frame-pointer','-fno-pie','-no-pie']
            if mode=='forced_fallback':flags+=['-DISAC_NUMERIC_ORIGINAL=1']
            # The forced original has no SIMD hit; it must observe every input.
            src=harness
            if mode=='forced_fallback':
                src=exp.directory/(label+'-paired-fallback.cpp');src.write_text(re.sub(r'if\('+re.escape('isac_numeric_owned_')+r'\w*fast<\d+\)return 88;', '',code))
            exe=exp.directory/f'{label}-paired-{name}-{mode}'
            built=exp.run([cpp,*flags,str(src),'-lm','-o',str(exe)],timeout=90)
            check={'compiler':name,'mode':mode,'compile_ok':built.returncode==0,'correct':False}
            if not built.returncode:
                trial=exp.run([str(exe)],san=mode!='optimized',timeout=120)
                matches=re.findall(r'^ISAC_STREAM_VERIFIED:(\d+):(\d+):(\d+)$',trial.stdout,re.M)
                check.update(correct=trial.returncode==0 and len(matches)==1 and int(matches[0][0])==profile['batch_count'],
                             returncode=trial.returncode,stderr=trial.stderr[-2000:])
                if matches:check.update(observed_banks=int(matches[0][0]),fast_calls=int(matches[0][1]),fallback_calls=int(matches[0][2]))
            else:check['stderr']=built.stderr[-2000:]
            checks.append(check)
            if not check['correct']:return {'correct':False,'reason':'streaming_batch_verification_failed','checks':checks}
    return {'correct':True,'checks':checks,'batch_count':profile['batch_count'],'observed_banks':profile['batch_count'],
            'scope':'all storage of every owned streaming input, return, errno and FP flags; whole functions'}
