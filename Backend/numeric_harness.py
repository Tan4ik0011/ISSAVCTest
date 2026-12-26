"""Separate random-input harnesses for callable educational C/C++ functions.

No source repairs. Supported inputs: primitive scalars, flat/constant-row
pointers, and C++ vector/valarray/array containers. Unknown input/output
contracts are refused, rather than guessed from a particular filename.
"""
from __future__ import annotations
import json
import re


PRIMITIVE_KINDS = {"FLOAT","DOUBLE","INT","UINT","LONG","ULONG","LONGLONG","ULONGLONG","SHORT","USHORT","BOOL"}
PRIMITIVE_RE = r"(?:const\s+)?(?:float|double|(?:unsigned\s+|signed\s+)?(?:long\s+long|long|short|int)|bool)"

def scalar_kind(p):
    return p["element_kind"] if p["kind"]=="LVALUEREFERENCE" and not p.get("dimensions") and p.get("element_kind") in PRIMITIVE_KINDS else p["kind"]


def select_harness_function(inventory: dict, language: str) -> dict:
    if inventory.get("include_harness_main_collisions"):
        raise ValueError("main_identifier_effects_require_linked_harness")
    offered = {l["function_usr"] for l in inventory["loops"] if l["compiler_tuning_candidate"]}
    errors = []
    loops=inventory["loops"]
    functions=sorted(inventory.get("function_records",[]),key=lambda f:(sum(l["compiler_tuning_candidate"] for l in loops if l["function_usr"]==f["usr"]),sum(l["direct_fp_operations"] for l in loops if l["function_usr"]==f["usr"])),reverse=True)
    for fn in functions:
        if fn["usr"] not in offered or fn["name"] == "main" or fn["kind"] != "FUNCTION_DECL" or fn["template_parameters"]:
            continue
        if not fn["parameters"]:
            continue
        if fn.get("file_effects"):
            errors.append("function_file_effects_need_observer");continue
        if fn.get("hidden_state"):
            errors.append("mutable_global_or_private_static_needs_observer");continue
        if fn["return_kind"] not in PRIMITIVE_KINDS | {"VOID"} and not (language == "c++" and _container(fn["return_type"], result=True)):
            errors.append("unbounded_or_unknown_return"); continue
        if all(_supported_arg(p,language) for p in fn["parameters"]):
            return fn
        errors.append("unsupported_argument_contract")
    raise ValueError("no supported callable numeric function: " + ",".join(sorted(set(errors))))


def select_program_harness(inventory: dict) -> dict:
    mains=[f for f in inventory.get("function_records",[]) if f["name"]=="main" and f["kind"]=="FUNCTION_DECL"]
    if len(mains)!=1:raise ValueError("one standalone main required for program harness")
    fn=mains[0]
    if any(f.get("file_effects") for f in inventory.get("function_records",[])):
        raise ValueError("program file effects require an explicit input/output-file contract")
    if fn["parameters"]:raise ValueError("command-line main requires an explicit input contract")
    if fn["return_kind"]!="INT":raise ValueError("standard int main required")
    return {**fn,"program_harness":True,"mangled_name":"main"}


def build_program_harness(source_path,fn,language):
    """Unchanged standalone program, deterministic stdin, complete stdout.

    Baseline qualification must reject invalid/hanging inputs. File/network
    effects are isolated by the existing runner; this route observes console
    output and exit status, never pretends to expose main's local matrices.
    """
    # main keeps its language-defined implicit return. Renaming main in a
    # source include would turn falling off it into undefined behaviour.
    code=r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <time.h>
#include <unistd.h>
static unsigned long long isac_state;
static unsigned long long isac_random(void){isac_state^=isac_state<<13;isac_state^=isac_state>>7;isac_state^=isac_state<<17;return isac_state;}
#ifdef __cplusplus
extern "C" int __real_main(void);
extern "C"
#else
extern int __real_main(void);
#endif
int __wrap_main(int argc,char **argv){
 int n=argc>1?atoi(argv[1]):3;
 isac_state=argc>2?strtoull(argv[2],0,10):1;
 if(!isac_state)isac_state=1;
 const int measure=argc>6 && strcmp(argv[6],"measure")==0;
 FILE *input=tmpfile();if(!input)return 80;
 fprintf(input,"%d\n",n);
 for(int i=0;i<32768;++i)fprintf(input,"%llu\n",1+isac_random()%5);
 fflush(input);rewind(input);
 if(dup2(fileno(input),STDIN_FILENO)<0)return 81;
 clearerr(stdin);
 if(!measure)printf("ISAC_BEFORE\nISAC_CALL\n");
 int (*volatile invoke)(void)=__real_main;
 struct timespec begin,end;clock_gettime(CLOCK_MONOTONIC,&begin);
 int result=invoke();
 clock_gettime(CLOCK_MONOTONIC,&end);
 fflush(stdout);
 if(measure)printf("\nTIME:%.17g\n",(end.tv_sec-begin.tv_sec)*1e6+(end.tv_nsec-begin.tv_nsec)/1e3);
 else printf("\nRESULT\nI:%d\nISAC_AFTER\n",result);
 fclose(input);
 return result;
}
'''
    return code,{"function":"main","function_usr":fn["usr"],"program_harness":True,
                 "all_argument_storage_observed":False,"return_observed":True,"alias_inputs_supported":False,
                 "local_fixed_extents":fn.get("local_fixed_extents",[]),"pointer_fixed_extents":[],
                 "random_inputs":"stdin: first integer is n; subsequent seeded integers in [1,5]",
                 "limitations":["console output and exit code only; local arrays are not external outputs","stdin schema is qualified against original, never repaired","file side effects and mutable globals are not separately observed"]}


def _container(typ: str, result=False) -> bool:
    typ=re.sub(r"^(?:const\s+|volatile\s+)+","",typ.strip())
    if result and typ.rstrip().endswith(("&","*")):return False
    compact=re.sub(r"\s+","",typ)
    prefixes=("std::vector<","std::array<","std::valarray<") + (("std::pair<","std::complex<") if result else ())
    if not compact.startswith(prefixes): return False
    if re.search(r"\blong\s+double\b",typ) or "vector<bool" in compact:return False
    # Reject dependent dimensions, user-defined elements and iterators. This is
    # harness capability, not a rejection by the numerical-loop analyzer.
    if re.search(r"\b(?:float|double|int|unsigned|long|short|bool)\b",typ) is None:return False
    return not re.search(r"\b(?:iterator|const_iterator|T|N|M|_Tp)\b",typ)


def _supported_arg(p, language):
    if scalar_kind(p) in PRIMITIVE_KINDS:return p["kind"]!="LVALUEREFERENCE" or language=="c++"
    if p["kind"] == "POINTER":
        if p["canonical_type"].count("*")> (1 if language=="c" else 2):return False
        typ=re.sub(r"\b(?:const|restrict|__restrict|__restrict__|volatile)\b","",p["canonical_type"])
        return bool(re.fullmatch(r"\s*"+PRIMITIVE_RE+r"\s*\(?(?:\s*\*)+\s*\)?(?:\s*\[\s*\d+\s*\])*\s*",typ))
    if language == "c++" and p["kind"] in ("LVALUEREFERENCE","RECORD"):
        return _container(p["element_type"])
    return False


CPP_SUPPORT = r'''
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <complex>
#include <cerrno>
#include <cfenv>
#include <cstdint>
#include <cstring>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <type_traits>
#include <utility>
#include <valarray>
#include <vector>
namespace isac_harness {
static unsigned long long state;
static std::size_t dim, capacity;
static unsigned long long random_bits(){state^=state<<13;state^=state>>7;state^=state<<17;return state;}
template<class T>void fill(std::complex<T>&);
template<class T>void emit(const std::complex<T>&);
template<class A,class B>void emit(const std::pair<A,B>&);
template<class>inline constexpr bool unsupported=false;
template<class T> void fill(T& v){ if constexpr(std::is_floating_point_v<T>) v=static_cast<T>(1.0+(random_bits()%1000)/2000.0); else if constexpr(std::is_integral_v<T>)v=static_cast<T>(1+random_bits()%5); else static_assert(unsupported<T>,"unsupported input observer type"); }
template<class T,std::size_t N> void fill(T (&a)[N]){for(auto&x:a)fill(x);}
template<class T,std::size_t N> void fill(std::array<T,N>&a){for(auto&x:a)fill(x);}
template<class T,class A> void fill(std::vector<T,A>&a){a.resize(dim);for(auto&x:a)fill(x);}
template<class T> void fill(std::valarray<T>&a){a.resize(dim);for(std::size_t i=0;i<a.size();++i)fill(a[i]);}
template<class T>void fill(std::complex<T>&v){T a,b;fill(a);fill(b);v={a,b};}
template<class T> void emit(const T&v){
 if constexpr(std::is_floating_point_v<T>) std::printf(sizeof(T)==4?"F32:%a\n":"F64:%a\n",static_cast<double>(v));
 else if constexpr(std::is_integral_v<T> && std::is_signed_v<T>)std::printf("I:%lld\n",static_cast<long long>(v));
 else if constexpr(std::is_integral_v<T>)std::printf("U:%llu\n",static_cast<unsigned long long>(v));
 else static_assert(unsupported<T>,"unsupported output observer type");
}
template<class T,std::size_t N> void emit(const T(&a)[N]){std::printf("S:%zu\n",N);for(const auto&x:a)emit(x);}
template<class T,std::size_t N> void emit(const std::array<T,N>&a){std::printf("S:%zu\n",N);for(const auto&x:a)emit(x);}
template<class T,class A> void emit(const std::vector<T,A>&a){std::printf("S:%zu\n",a.size());for(const auto&x:a)emit(x);}
template<class T> void emit(const std::valarray<T>&a){std::printf("S:%zu\n",a.size());for(std::size_t i=0;i<a.size();++i)emit(a[i]);}
template<class A,class B>void emit(const std::pair<A,B>&p){emit(p.first);emit(p.second);}
template<class T>void emit(const std::complex<T>&p){emit(p.real());emit(p.imag());}
template<class P,bool Pointer=std::is_pointer_v<P>>struct Owner {
 using Value=std::remove_cv_t<P>; Value value{};
 Owner(){fill(value);} Value&get(std::size_t){return value;}
 void dump()const{emit(value);}void consume()const{}
};
template<class P>struct Owner<P,true>{
 using Child=std::remove_cv_t<std::remove_pointer_t<P>>;
 std::size_t extent;std::unique_ptr<Child[]>data;std::vector<std::unique_ptr<Owner<Child>>>children;
 Owner():extent((std::is_pointer_v<Child>||std::is_array_v<Child>)?dim+8:capacity+8),data(new Child[extent]{}){
  for(std::size_t i=0;i<extent;++i){
   if constexpr(std::is_pointer_v<Child>){children.emplace_back(new Owner<Child>());data[i]=children.back()->get(0);}
   else fill(data[i]);
  }
 }
 P get(std::size_t off){return data.get()+off;}
 void dump()const{std::printf("S:%zu\n",extent);for(std::size_t i=0;i<extent;++i){
  if constexpr(std::is_pointer_v<Child>)children[i]->dump();else emit(data[i]);
 }}void consume()const{}
};
static volatile unsigned long long sink=0;
template<class T>void consume_result(T value){
 static_assert(sizeof(T)<=sizeof(unsigned long long));unsigned long long bits=0;
 std::memcpy(&bits,&value,sizeof(T));sink=sink^bits;
}
}
'''


def build_function_harness(source_path: str, fn: dict, language: str, *, consume_return=False) -> tuple[str,dict]:
    if language == "c":return _c_harness(source_path,fn)
    if language != "c++":raise ValueError("C or C++ required")
    declarations=[];arguments=[];dumps=[];aliases=[];batch_fields=[];batch_initializers=[];batch_setup=[]
    roles=fn.get("bound_parameter_roles",{})
    for i,p in enumerate(fn["parameters"]):
        if not _supported_arg(p,language):raise ValueError("unsupported argument contract")
        typ=p["canonical_type"].replace("__restrict","").replace("restrict","")
        declarations.append(f"using P{i}={typ}; using V{i}=std::remove_cv_t<std::remove_reference_t<P{i}>>; isac_harness::Owner<V{i}> owner{i}; auto arg{i}=owner{i}.get(offset);")
        batch_fields.append(f"isac_harness::Owner<V{i}> owner{i}; V{i} arg{i};")
        batch_initializers.append(f"arg{i}(owner{i}.get(offset))")
        if scalar_kind(p) in PRIMITIVE_KINDS:
            value="0" if p["usr"] in roles.get("lower",[]) and p["usr"] not in roles.get("upper",[]) else "1" if p["usr"] in roles.get("step",[]) and p["usr"] not in roles.get("upper",[]) else "logical_n" if scalar_kind(p) not in ("FLOAT","DOUBLE","BOOL") else "0.5"
            declarations.append(f"arg{i}=static_cast<V{i}>({value});")
            batch_setup.append(f"arg{i}=static_cast<V{i}>({value});")
        arguments.append(f"arg{i}")
        if p["kind"] == "POINTER":dumps.append(f' std::printf("ARG:{i}\\n");owner{i}.dump();')
        elif p["kind"] in ("LVALUEREFERENCE","RECORD"):dumps.append(f' std::printf("ARG:{i}\\n");isac_harness::emit(arg{i});')
    pointer_params=[(i,p) for i,p in enumerate(fn["parameters"]) if p["kind"]=="POINTER"]
    if len(pointer_params)>=2:
        a,pa=pointer_params[0];b,pb=pointer_params[1]
        ta=re.sub(r"\b(?:const|restrict|__restrict|__restrict__)\b|\s+","",pa["canonical_type"])
        tb=re.sub(r"\b(?:const|restrict|__restrict|__restrict__)\b|\s+","",pb["canonical_type"])
        if ta==tb and not pa["restrict"] and not pb["restrict"]:
            aliases.append(f"if(alias_mode) arg{b}=owner{a}.get(offset+(alias_mode==2?1:0));")
    signature=fn["return_type"]+" (*)("+",".join(p["canonical_type"].replace("restrict","") for p in fn["parameters"])+")"
    call=f"invoke({','.join(arguments)})"
    result_call=call+";" if fn["return_kind"]=="VOID" else "auto result="+call+";"
    result_dump="" if fn["return_kind"]=="VOID" else 'std::printf("RESULT\\n");isac_harness::emit(result);'
    call_b="invoke("+",".join(f"bank[b]->arg{i}" for i in range(len(fn["parameters"])))+")"
    measured_call=f'isac_harness::consume_result({call})' if consume_return else call
    measured_call_b=f'isac_harness::consume_result({call_b})' if consume_return else call_b
    dumps_b=" ".join(dumps)
    for i in reversed(range(len(fn["parameters"]))):
        dumps_b=re.sub(rf"\bowner{i}\b",f"bank[b]->owner{i}",dumps_b)
        dumps_b=re.sub(rf"\barg{i}\b",f"bank[b]->arg{i}",dumps_b)
    code_batch=f'''if(repeats>1 && (measure || (argc>6 && std::strcmp(argv[6],"verify_batch")==0))){{
 struct Case{{ {' '.join(batch_fields)} Case(std::size_t offset,int logical_n,int alias_mode):{','.join(batch_initializers)}{{ {' '.join(batch_setup)} {' '.join(aliases)} }} }};
 isac_harness::state=seed?seed:1;
 std::vector<std::unique_ptr<Case>> bank;for(int b=0;b<repeats;++b)bank.emplace_back(new Case(offset,logical_n,alias_mode));
 const int observed_begin=argc>8?std::atoi(argv[8]):0;
 const int observed_end=argc>9?std::min(repeats,observed_begin+std::atoi(argv[9])):repeats;
 if(!measure){{std::printf("ISAC_BEFORE\\n");for(int b=observed_begin;b<observed_end;++b){{std::printf("BANK:%d\\n",b);{dumps_b}}}std::printf("ISAC_CALL\\n");}}
 errno=0;std::feclearexcept(FE_ALL_EXCEPT);
 auto begin=std::chrono::steady_clock::now();
 for(int b=0;b<repeats;++b){{
  if(measure){{ {measured_call_b}; }}
  else{{ {'auto result='+call_b+';' if fn['return_kind']!='VOID' else call_b+';'} const int saved_errno=errno,saved_fp=std::fetestexcept(FE_ALL_EXCEPT); if(b>=observed_begin && b<observed_end){{ {result_dump} std::printf("ENV:%d:%d\\n",saved_errno,saved_fp); }} }}
 }}
 auto end=std::chrono::steady_clock::now();
 if(measure)std::printf("TIME:%.17g\\n",std::chrono::duration<double,std::micro>(end-begin).count());
 else{{std::printf("ISAC_AFTER\\n");for(int b=observed_begin;b<observed_end;++b){{std::printf("BANK:%d\\n",b);{dumps_b}}}}}
 return 0;
}}'''
    code=f'\n#define main isac_unused_source_main\n#include {json.dumps(source_path)}\n#undef main\n'+CPP_SUPPORT
    code+=f'''int main(int argc,char**argv){{
 const int logical_n=argc>1?std::atoi(argv[1]):3;
 const unsigned long long seed=argc>2?std::strtoull(argv[2],nullptr,10):1;
 const std::size_t offset=argc>3?std::strtoul(argv[3],nullptr,10):0;
 const int alias_mode=argc>4?std::atoi(argv[4]):0;
 const int repeats=argc>5?std::atoi(argv[5]):1;
 const bool measure=argc>6 && std::strcmp(argv[6],"measure")==0;
 isac_harness::dim=static_cast<std::size_t>(std::max(logical_n,1));
 isac_harness::capacity=std::max<std::size_t>(64,(isac_harness::dim+4)*(isac_harness::dim+4));
 isac_harness::state=seed?seed:1;
 {' '.join(declarations)}
 {' '.join(f'if(argc>7 && std::atoi(argv[7])=={i})arg{i}=0;' for i,p in enumerate(fn['parameters']) if scalar_kind(p) in PRIMITIVE_KINDS)}
 {' '.join(aliases)}
 using Fn={signature}; Fn volatile invoke=static_cast<Fn>(&{fn['name']});
 {code_batch}
 errno=0;std::feclearexcept(FE_ALL_EXCEPT);
 if(measure){{
  const auto begin=std::chrono::steady_clock::now();
  for(int r=0;r<repeats;++r){{ {measured_call}; }}
  const auto end=std::chrono::steady_clock::now();
  const double us=std::chrono::duration<double,std::micro>(end-begin).count()/repeats;
  std::printf("TIME:%.17g\\n",us);
 }}else{{ std::printf("ISAC_BEFORE\\n"); {' '.join(dumps)} std::printf("ISAC_CALL\\n"); errno=0;std::feclearexcept(FE_ALL_EXCEPT); {result_call} const int saved_errno=errno,saved_fp=std::fetestexcept(FE_ALL_EXCEPT); {result_dump} std::printf("ENV:%d:%d\\n",saved_errno,saved_fp); std::printf("ISAC_AFTER\\n"); {' '.join(dumps)} }}
 return 0;
}}'''
    return code,{"function":fn["name"],"function_usr":fn["usr"],"all_argument_storage_observed":True,
                 "return_consumed_in_timing":consume_return,
                 "return_observed":fn["return_kind"]!="VOID","alias_inputs_supported":bool(aliases),
                 "random_inputs":"deterministic xorshift; positive bounded values; explicit scalar bounds",
                 "bound_roles":roles,"local_fixed_extents":fn.get("local_fixed_extents",[]),
                 "pointer_fixed_extents":[d for p in fn["parameters"] for d in (*p["dimensions"],*[int(v) for v in re.findall(r",\s*(\d+)\s*>",p["canonical_type"]) if "std::array<" in p["canonical_type"]])],
                 "limitations":["opaque mutable global state not observed","function input preconditions require baseline validation","methods and templates not invoked"]}


def _c_harness(source_path,fn):
    roles=fn.get("bound_parameter_roles",{}); decl=[];dumps=[];args=[];ptrs=[]
    for i,p in enumerate(fn["parameters"]):
        if not _supported_arg(p,"c"):raise ValueError("unsupported C argument contract")
        if p["kind"] in PRIMITIVE_KINDS:
            value="0" if p["usr"] in roles.get("lower",[]) and p["usr"] not in roles.get("upper",[]) else "1" if p["usr"] in roles.get("step",[]) and p["usr"] not in roles.get("upper",[]) else "logical_n" if p["kind"] not in ("FLOAT","DOUBLE","BOOL") else "0.5"
            decl.append(f"{p['canonical_type']} arg{i}=({value});")
        else:
            # Flat and pointer-to-fixed-row storage. T** is currently a C++
            # harness capability; refusing its C harness is explicit.
            base=re.sub(r"\b(?:const|restrict|__restrict|__restrict__)\b","",p["element_type"]).strip()
            if base not in ("float","double","int","unsigned int","long","unsigned long"):
                raise ValueError("unsupported C pointer element")
            ext=p["dimensions"];suffix="".join(f"[{d}]" for d in ext)
            extent="(d+8)" if ext else "(capacity+8)"
            decl.append(f"{base} owner{i}[{extent}]{suffix};")
            count=extent+("*"+"*".join(str(d) for d in ext) if ext else "")
            decl.append(f"for(size_t q=0;q<{count};++q)(({base}*)owner{i})[q]=({base})(1.0+(isac_random()%1000)/2000.0);")
            decl.append(f"__typeof__(owner{i}+0) arg{i}=owner{i}+offset;")
            floating=base in ("float","double")
            dumps.append(f'printf("ARG:{i}\\n");for(size_t q=0;q<{count};++q)printf("'+('F32:%a' if base=="float" else 'F64:%a' if floating else 'I:%lld')+f'\\n",'+(f'(double)(({base}*)owner{i})[q]' if floating else f'(long long)(({base}*)owner{i})[q]')+');')
            ptrs.append((i,p,base,ext))
        args.append(f"arg{i}")
    aliases=""
    if len(ptrs)>=2:
        a,pa,base,ext=ptrs[0];b,pb,bb,be=ptrs[1]
        if base==bb and ext==be and not pa["restrict"] and not pb["restrict"]:
            aliases=f"if(alias_mode)arg{b}=owner{a}+offset+(alias_mode==2?1:0);"
    call="invoke("+",".join(args)+")"
    result=call+";" if fn["return_kind"]=="VOID" else f"{fn['return_type']} result={call};"
    result_print="" if fn["return_kind"]=="VOID" else ('printf("RESULT\\n'+('F32' if fn["return_kind"]=="FLOAT" else 'F64')+':%a\\n",(double)result);' if fn["return_kind"] in ("FLOAT","DOUBLE") else 'printf("RESULT\\nI:%lld\\n",(long long)result);')
    signature=fn["return_type"]+" (*isac_call_type)("+",".join(p["canonical_type"] for p in fn["parameters"])+")"
    fields=[];setup=[];cleanup=[]
    for i,p in enumerate(fn["parameters"]):
        fields.append(f"__typeof__(arg{i}) arg{i};")
        if p["kind"]=="POINTER":
            entry=next(x for x in ptrs if x[0]==i);_,_,base,ext=entry
            count="(d+8)"+("*"+"*".join(map(str,ext)) if ext else "") if ext else "(capacity+8)"
            fields.append(f"__typeof__(owner{i}+0) owner{i};")
            setup.append(f"bank[b].owner{i}=malloc(sizeof(owner{i}));if(!bank[b].owner{i})return 82;for(size_t q=0;q<{count};++q)(({base}*)bank[b].owner{i})[q]=({base})(1.0+(isac_random()%1000)/2000.0);bank[b].arg{i}=bank[b].owner{i}+offset;")
            cleanup.append(f"free(bank[b].owner{i});")
        else:setup.append(f"bank[b].arg{i}=arg{i};")
    aliases_b=aliases
    dumps_b=" ".join(dumps)
    for i in reversed(range(len(fn["parameters"]))):
        for token in ("owner","arg"):
            pattern=rf"\b{token}{i}\b";target=f"bank[b].{token}{i}"
            aliases_b=re.sub(pattern,target,aliases_b);dumps_b=re.sub(pattern,target,dumps_b)
    call_b="invoke("+",".join(f"bank[b].arg{i}" for i in range(len(fn["parameters"])))+")"
    code_batch=f'''if(repeats>1 && (measure || (argc>6 && strcmp(argv[6],"verify_batch")==0))){{
 struct Case{{ {' '.join(fields)} }};struct Case*bank=calloc((size_t)repeats,sizeof(struct Case));if(!bank)return 82;
 isac_state=seed?seed:1;for(int b=0;b<repeats;++b){{ {' '.join(setup)} {aliases_b} }}
 if(!measure){{printf("ISAC_BEFORE\\n");for(int b=0;b<repeats;++b){{printf("BANK:%d\\n",b);{dumps_b}}}printf("ISAC_CALL\\n");}}
 errno=0;feclearexcept(FE_ALL_EXCEPT);struct timespec begin,end;clock_gettime(CLOCK_MONOTONIC,&begin);
 for(int b=0;b<repeats;++b){{
  if(measure){{ {call_b}; }}
  else{{ {fn['return_type']+' result='+call_b+';' if fn['return_kind']!='VOID' else call_b+';'} int saved_errno=errno,saved_fp=fetestexcept(FE_ALL_EXCEPT);{result_print}printf("ENV:%d:%d\\n",saved_errno,saved_fp); }}
 }}
 clock_gettime(CLOCK_MONOTONIC,&end);
 if(measure)printf("TIME:%.17g\\n",(end.tv_sec-begin.tv_sec)*1e6+(end.tv_nsec-begin.tv_nsec)/1e3);
 else{{printf("ISAC_AFTER\\n");for(int b=0;b<repeats;++b){{printf("BANK:%d\\n",b);{dumps_b}}}}}
 for(int b=0;b<repeats;++b){{ {' '.join(cleanup)} }}free(bank);return 0;
}}'''
    code=f'''#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <time.h>
#include <string.h>
#include <errno.h>
#include <fenv.h>
#define main isac_unused_source_main
#include {json.dumps(source_path)}
#undef main
static unsigned long long isac_state;
static unsigned long long isac_random(void){{isac_state^=isac_state<<13;isac_state^=isac_state>>7;isac_state^=isac_state<<17;return isac_state;}}
int main(int argc,char**argv){{
 int logical_n=argc>1?atoi(argv[1]):3;
 unsigned long long seed=argc>2?strtoull(argv[2],0,10):1;
 size_t offset=argc>3?strtoul(argv[3],0,10):0;
 int alias_mode=argc>4?atoi(argv[4]):0;
 int repeats=argc>5?atoi(argv[5]):1;
 int measure=argc>6 && strcmp(argv[6],"measure")==0;
 size_t d=logical_n>0?(size_t)logical_n:1,capacity=(d+4)*(d+4);if(capacity<64)capacity=64;
 isac_state=seed?seed:1;
 {' '.join(decl)} {aliases}
 {' '.join(f'if(argc>7 && atoi(argv[7])=={i})arg{i}=0;' for i,p in enumerate(fn['parameters']) if p['kind'] in PRIMITIVE_KINDS)}
 typedef {signature}; isac_call_type volatile invoke=&{fn['name']};
 {code_batch}
 errno=0;feclearexcept(FE_ALL_EXCEPT);
 if(measure){{struct timespec a,b;clock_gettime(CLOCK_MONOTONIC,&a);for(int r=0;r<repeats;++r){{ {call}; }}clock_gettime(CLOCK_MONOTONIC,&b);printf("TIME:%.17g\\n",((b.tv_sec-a.tv_sec)*1e6+(b.tv_nsec-a.tv_nsec)/1e3)/repeats);}}
 else{{printf("ISAC_BEFORE\\n"); {' '.join(dumps)} printf("ISAC_CALL\\n"); errno=0;feclearexcept(FE_ALL_EXCEPT); {result} int saved_errno=errno,saved_fp=fetestexcept(FE_ALL_EXCEPT); {result_print} printf("ENV:%d:%d\\n",saved_errno,saved_fp); printf("ISAC_AFTER\\n"); {' '.join(dumps)}}}
 return 0;
}}'''
    return code,{"function":fn["name"],"function_usr":fn["usr"],"all_argument_storage_observed":True,
                 "return_observed":fn["return_kind"]!="VOID","alias_inputs_supported":bool(aliases),"bound_roles":roles,
                 "local_fixed_extents":fn.get("local_fixed_extents",[]),
                 "pointer_fixed_extents":[d for p in fn["parameters"] for d in p["dimensions"]],
                 "random_inputs":"deterministic xorshift; positive bounded values; explicit scalar bounds",
                 "limitations":["opaque mutable global state not observed","function input preconditions require baseline validation"]}


def compare_observables(reference: str, candidate: str) -> dict:
    """Compare whole harness output, integer/shape exact, FP with user tolerances.

    Caller storage unchanged by the reference must remain bitwise unchanged.
    C's hexadecimal floating-point output preserves finite float/double values.
    """
    import math
    separator="\nISAC_STDERR\n"
    ra,_,re=reference.rpartition(separator);ca,_,ce=candidate.rpartition(separator)
    if separator in reference or separator in candidate:
        if separator not in reference or separator not in candidate or re!=ce:return {"correct":False,"reason":"stderr_changed"}
        reference,candidate=ra,ca
    a,b=reference.splitlines(),candidate.splitlines()
    if len(a)!=len(b):return {"correct":False,"reason":"observable_output_shape","reference_lines":len(a),"candidate_lines":len(b)}
    try:
        begin=a.index("ISAC_BEFORE")+1;end=a.index("ISAC_CALL");after=a.index("ISAC_AFTER")+1
        before=a[begin:end]
    except ValueError:return {"correct":False,"reason":"missing_complete_observation"}
    compared=0;unchanged=0
    for i,(x,y) in enumerate(zip(a,b)):
        if len(a)-after==len(before) and i>=after and i-after<len(before) and x==before[i-after]:
            unchanged+=1
            if x!=y:return {"correct":False,"reason":"unchanged_storage_modified","line":i}
        if x==y:continue
        if not x.startswith(("F32:","F64:")):
            if compare_numeric_console_line(x,y):continue
            return {"correct":False,"reason":"integer_shape_or_text_changed","line":i,"reference":x[:100],"candidate":y[:100]}
        if x.split(":",1)[0]!=y.split(":",1)[0]:
            return {"correct":False,"reason":"integer_shape_or_text_changed","line":i,"reference":x[:100],"candidate":y[:100]}
        try:v=float.fromhex(x.split(":",1)[1]);w=float.fromhex(y.split(":",1)[1])
        except ValueError:return {"correct":False,"reason":"invalid_numeric_observer","line":i}
        atol,rtol=(1e-6,1e-5) if x.startswith("F32:") else (1e-12,1e-10)
        if v==0 and w==0 and math.copysign(1,v)!=math.copysign(1,w):
            return {"correct":False,"reason":"signed_zero_changed","line":i}
        equal=(math.isnan(v) and math.isnan(w)) or (math.isinf(v) and v==w) or (math.isfinite(v) and math.isfinite(w) and abs(v-w)<=atol+rtol*abs(v))
        if not equal:return {"correct":False,"reason":"numeric_tolerance","line":i,"reference":v,"candidate":w}
        compared+=1
    return {"correct":True,"observable_lines":len(a),"changed_fp_values_compared":compared,"unchanged_storage_lines":unchanged,
            "storage_shape_changed":after+len(before)!=len(a),
            "double_tolerance":{"atol":1e-12,"rtol":1e-10},"float_tolerance":{"atol":1e-6,"rtol":1e-5}}


def compare_numeric_console_line(a: str,b: str) -> bool:
    """Same console layout/integers; decimal real tokens use strict double tol.

    Untyped text never receives the wider float tolerance. A changed format,
    label, integer, pointer address or integer/real category is refused.
    """
    import math
    token=re.compile(r"(?<![\w.])[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?(?![\w.])|(?<!\w)[+-]?(?:inf|nan)(?!\w)",re.I)
    xs=list(token.finditer(a));ys=list(token.finditer(b))
    if not xs or len(xs)!=len(ys):return False
    if token.sub("<NUMBER>",a)!=token.sub("<NUMBER>",b):return False
    changed=False
    for x,y in zip(xs,ys):
        p,q=x.group(),y.group()
        if p==q:continue
        real=lambda s:bool(re.search(r"[.eE]|inf|nan",s,re.I))
        if not real(p) or not real(q):return False
        v,w=float(p),float(q)
        if v==0 and w==0 and math.copysign(1,v)!=math.copysign(1,w):return False
        equal=(math.isnan(v) and math.isnan(w)) or (math.isinf(v) and v==w) or (math.isfinite(v) and math.isfinite(w) and abs(v-w)<=1e-12+1e-10*abs(v))
        if not equal:return False
        changed=True
    return changed
