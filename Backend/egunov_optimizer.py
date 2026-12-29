"""Generic compiler-controlled numerical portfolio and Egunov metric evidence.

Run compilation/execution only inside the existing networkless runner. Native
discovery and metrics are independent of learner filenames and source digests.
The original remains the released result until strict performance confirmation.
"""
from __future__ import annotations
import argparse
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from .benchmarker import BenchmarkEngine, BenchmarkError
from .compiler_report import CompilerReportEngine
from .egunov_compiler_cost import parse_gcc_cost_models, match_cost_to_loop, compare_compiler_costs
from .leading_vectors_conditions import comparison
from .numeric_discovery import CompilationContext, discover_numeric_loops, build_compiler_tuning_candidate
from .numeric_harness import select_harness_function, select_program_harness, build_function_harness, build_program_harness, compare_observables, scalar_kind,PRIMITIVE_KINDS
from .numeric_process import bounded_run
from .numeric_profile import plan_measurement_batch
from .numeric_row_regions import discover_row_regions,region_candidate,region_record
from .numeric_row_profile import streaming_row_profile
from .numeric_row_batch import verify_streaming_batch
from .numeric_kernel_patterns import discover_kernel_patterns, selected_function_scope
from .numeric_phase_codegen import prepare_phase,generate_phase_candidate,PhaseRejected
from .numeric_phase_batch import verify_phase_activity,streaming_phase_profile

PORTFOLIO = (("vector_unroll_2",2,"balanced"),("vector_unroll_4",4,"balanced"),("loop_distribution",4,"distribution"))
COMPILERS = (("GCC","gcc","g++"),("Clang","clang++","clang++"))


def digest(raw: bytes) -> str:return hashlib.sha256(raw).hexdigest()


def function_assembly(text: str, symbol: str) -> dict:
    match=re.search(r"(?m)^"+re.escape(symbol)+r":[^\n]*\n([\s\S]*?)^\s*\.size\s+"+re.escape(symbol)+r"\s*,",text)
    if not match:return {"available":False,"instruction_sha256":None,"packed_fp_instructions":0}
    instructions=[];packed=0
    for row in match.group(1).splitlines():
        row=row.strip()
        if not row or row.startswith((".","#")) or row.endswith(":"):continue
        row=re.sub(r"\.L(?:C|FB|FE|VL)?\d+", ".LLABEL",row)
        row=re.sub(r"\s+"," ",row.split("#",1)[0].strip())
        instructions.append(row)
        if re.match(r"v?(?:add|sub|mul|div|sqrt|fmadd\w*|max|min)(?:ps|pd)\b",row):packed+=1
    return {"available":True,"instruction_sha256":digest("\n".join(instructions).encode()),
            "instruction_count":len(instructions),"packed_fp_instructions":packed}


class NumericExperiment:
    def __init__(self,source: Path,context: CompilationContext,directory: Path, *, function_usr: str | None = None):
        self.original_path=source.resolve();self.raw=source.read_bytes();self.directory=directory
        directory.mkdir(exist_ok=True);os.chown(directory,10002,10002)
        self.language="c++" if source.suffix.lower() in (".cpp",".cc",".cxx") else "c"
        self.source=directory/source.name;self.source.write_bytes(self.raw)
        flags=(*context.arguments,"-I",str(source.parent))
        self.context=CompilationContext(tuple(flags),context.directory,context.origin)
        self.inventory=discover_numeric_loops(self.source,self.context)
        if not self.inventory["parse_success"]:raise ValueError("parse_failed: "+"; ".join(self.inventory["errors"][:3]))
        offered_rows,offered_refusals=discover_row_regions(self.source,self.context) if self.language=='c++' else ([],[{'reason':'row_generators_require_cpp'}])
        preferred={r['function_usr'] for r in offered_rows}
        row_functions=[f for f in self.inventory['function_records'] if f['usr'] in preferred]
        try:
            self.fn=select_harness_function({**self.inventory,'function_records':row_functions},self.language)
        except ValueError:
            try:self.fn=select_harness_function(self.inventory,self.language)
            except ValueError:self.fn=select_program_harness(self.inventory)
        if function_usr and self.fn["usr"]!=function_usr:
            choices=[f for f in self.inventory["function_records"] if f["usr"]==function_usr]
            if len(choices)!=1:raise ValueError("frozen function missing")
            # Re-run the same harness contracts on the frozen choice.
            scoped={**self.inventory,"function_records":choices}
            self.fn=select_program_harness(scoped) if choices[0]["name"]=="main" else select_harness_function(scoped,self.language)
        self.starts=tuple(l["start"] for l in self.inventory["loops"] if l["compiler_tuning_candidate"] and (self.fn.get("program_harness") or l["function_usr"]==self.fn["usr"]))
        builder=build_program_harness if self.fn.get("program_harness") else build_function_harness
        if not self.fn.get("program_harness") and (b"__BASE_FILE__" in self.raw or b"__INCLUDE_LEVEL__" in self.raw):
            raise ValueError("translation-unit-sensitive macros require a separate linked harness")
        dot_timing=any(r.get('family')=='dot' and r['function_usr']==self.fn['usr'] for r in offered_rows)
        code,self.harness_metadata=builder(str(self.source),self.fn,self.language,**({'consume_return':True} if dot_timing else {}))
        self.harness=directory/("harness.cpp" if self.language=="c++" else "harness.c");self.harness.write_text(code)
        self.engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002)
        self.builds=[];self.binaries={};self.proofs=[]
        self.row_regions=[r for r in offered_rows if self.fn.get('program_harness') or r['function_usr']==self.fn['usr']]
        self.row_refusals=offered_refusals
        self.kernel_patterns=discover_kernel_patterns(self.source,self.context,
            function_usrs=selected_function_scope(self.inventory,self.fn))
        ready={r['shape'].loop_offset for r in self.row_regions}
        self.phase_plans=[]
        for pattern in self.kernel_patterns['patterns']:
            if pattern['loop_offset'] in ready:
                pattern['status']='generator_available'
                pattern['generator_available']=True
            else:
                overlaps=any(r['shape'].loop_offset<=pattern['loop_offset']<r['shape'].end_offset for r in self.row_regions)
                try:
                    if overlaps:raise PhaseRejected('enclosing row region has a generator')
                    plan=prepare_phase(pattern,self.raw.decode())
                    plan['ordered_reduction']=bool(self.fn.get('program_harness'))
                    pattern['reduction_order']='original scalar chain; SIMD terms' if plan['ordered_reduction'] or plan['dtype']=='float' or plan['requires_ordered_reduction'] else 'SIMD partial sums; validated tolerance'
                    self.phase_plans.append(plan)
                    pattern['status']='generator_available'
                    pattern['generator_available']=True
                    pattern['available_variants']=plan['variants']
                    pattern['rewrite_authorized']=True
                    pattern['qualification_required']=True
                except PhaseRejected as exc:
                    pattern['generator_available']=False
                    pattern['generator_refusal']=str(exc)
        # Read-only phase returns must contribute to the timed operation.
        if self.phase_plans and not self.fn.get('program_harness') and self.fn['return_kind'] in PRIMITIVE_KINDS:
            code,self.harness_metadata=build_function_harness(str(self.source),self.fn,self.language,consume_return=True)
            self.harness.write_text(code)
        self.require_beyond_llc=True

    def run(self,command,*,san=False,timeout=30):
        return bounded_run(self.engine,command,cwd=self.directory,timeout=timeout,
                           memory_limit=None if san else 1536*1024*1024)

    def build(self,label,raw,compiler,mode="optimized"):
        self.source.write_bytes(raw)
        name,c,cpp=compiler;driver=cpp if self.language=="c++" else c
        san=mode in ("asan_ubsan","forced_fallback")
        flags=[*self.context.arguments,"-O1" if san else "-O3","-mavx2","-ffp-contract=off"]
        flags += [f"-fmacro-prefix-map={self.source}={self.original_path}"]
        if san:flags += ["-fsanitize=address,undefined","-fno-omit-frame-pointer","-fno-pie","-no-pie"]
        if mode=="forced_fallback":flags += ["-DISAC_NUMERIC_ORIGINAL=1"]
        exe=self.directory/f"{label}-{name}-{mode}"
        report=[]
        dump=self.directory/f"{label}-{name}-{mode}.vect"
        if not san:
            report=[f"-fdump-tree-vect-details={dump}","-fopt-info-vec-all"] if name=="GCC" else ["-Rpass=loop-(vectorize|unroll|distribute)","-Rpass-missed=loop-(vectorize|unroll|distribute)","-Rpass-analysis=loop-(vectorize|unroll|distribute)"]
        inputs=[str(self.harness)]
        if self.fn.get("program_harness"):inputs += [str(self.source),"-Wl,--wrap=main"]
        r=self.run([driver,*flags,*report,*inputs,"-lm","-o",str(exe)],timeout=90)
        record={"label":label,"compiler":name,"mode":mode,"source_sha256":digest(raw),"compile_ok":r.returncode==0,
                "flags":flags,"compile_error":r.stderr[-3000:] if r.returncode else ""}
        record["remarks"]=[asdict(x) for x in CompilerReportEngine()._parse_remarks(r.stderr,name)] if not san else []
        record["gcc_cost_models"]=parse_gcc_cost_models(dump.read_text(),provenance="GCC 12 chosen vectorizer cost model") if name=="GCC" and dump.exists() else []
        for model in record["gcc_cost_models"]:
            if model["file"]==str(self.original_path):
                model["reported_file"]=model["file"];model["file"]=str(self.source)
        if not r.returncode and not san:
            assembly=self.directory/f"{label}-{name}.s"
            assembly_source=self.source if self.fn.get("program_harness") else self.harness
            ar=self.run([driver,*flags,"-S",str(assembly_source),"-o",str(assembly)],timeout=90)
            record["function_assembly"]=function_assembly(assembly.read_text(),self.fn["mangled_name"]) if not ar.returncode else {"available":False}
        self.builds.append(record)
        if not r.returncode:self.binaries[(label,name,mode)]=exe
        return record

    def execute(self,label,compiler,mode,case,*,measure=False,repeats=1):
        exe=self.binaries[(label,compiler,mode)]
        args=[str(exe),str(case["n"]),str(case["seed"]),str(case["offset"]),str(case.get("alias",0)),str(repeats)]
        if measure:args+= ["measure"]
        elif case.get("batch_count",1)>1:args[5]=str(case["batch_count"]);args += ["verify_batch"]
        elif case.get("zero_argument") is not None:args += ["verify",str(case["zero_argument"])]
        if case.get('observation_window') is not None:
            while len(args)<8:args.append('-1' if len(args)==7 else 'verify_batch')
            args += [str(x) for x in case['observation_window']]
        # argv[6] selects timing. A zero-bound test uses an explicit verify
        # marker, so the generated wrapper must distinguish it from measure.
        return self.run(args,san=mode!="optimized",timeout=12)

    def cases(self):
        extents=[*self.harness_metadata["pointer_fixed_extents"],*self.harness_metadata["local_fixed_extents"]]
        maximum=min([33,*[x for x in extents if x>0]])
        sizes=sorted(set(min(x,maximum) for x in (0,1,3,7,8,9,17,33)))
        cases=[{"n":n,"seed":20261002+i,"offset":i%2,"alias":0} for i,n in enumerate(sizes)]
        if self.harness_metadata["alias_inputs_supported"]:
            cases += [{"n":min(7,maximum),"seed":20261021,"offset":1,"alias":a} for a in (1,2)]
        upper=set(self.fn["bound_parameter_roles"]["upper"])
        cases += [{"n":min(3,maximum),"seed":20261029,"offset":0,"alias":0,"zero_argument":i}
                  for i,p in enumerate(self.fn["parameters"]) if p["usr"] in upper and scalar_kind(p) in ("INT","UINT","LONG","ULONG")]
        return cases

    def candidate(self,factor,strategy):
        # Every tested/exported candidate uses the original source filename.
        # The reference's __FILE__ is mapped to the same name by the compiler.
        bound={**self.inventory,"source":str(self.original_path)}
        return build_compiler_tuning_candidate(self.raw,bound,factor=factor,strategy=strategy,selected_starts=self.starts)

    def candidate_portfolio(self,profile=None):
        for region in self.row_regions:
            if profile and profile.get('region_offset')!=region['shape'].loop_offset:continue
            for variant in ('N1','N4','MVV'):
                measured=profile if profile and profile.get('region_offset')==region['shape'].loop_offset else None
                yield f'rows_{variant}_{region["shape"].loop_offset}',lambda r=region,v=variant,p=measured:region_candidate(self.raw.decode('utf-8'),r,v,profile=p)
        if profile and not profile.get('phase_profile') or self.row_regions:return
        if self.phase_plans:
            for variant in ('N1','N4','MVV'):
                if any(variant in p['variants'] for p in self.phase_plans):
                    yield f'phases_{variant}',lambda v=variant,p=profile:generate_phase_candidate(self.raw.decode(),self.phase_plans,v,profile=p)
            return
        for label,factor,strategy in PORTFOLIO:
            yield label,lambda f=factor,s=strategy:self.candidate(f,s)

    def baseline(self,cases):
        outputs={};valid=[];failures=[]
        for compiler in COMPILERS:
            for mode in ("optimized","asan_ubsan"):
                built=self.build("original",self.raw,compiler,mode)
                if not built["compile_ok"]:return {"qualified":False,"reason":"baseline_build_failed","builds":self.builds,"failures":[]},{}
        for i,case in enumerate(cases):
            trials=[];ok=True
            for compiler in COMPILERS:
                for mode in ("optimized","asan_ubsan"):
                    try:r=self.execute("original",compiler[0],mode,case)
                    except BenchmarkError as exc:ok=False;trials.append({"compiler":compiler[0],"mode":mode,"error":str(exc)});continue
                    clean=r.returncode==0 and "ISAC_AFTER" in r.stdout
                    ok &= clean
                    trials.append({"compiler":compiler[0],"mode":mode,"clean":clean,"returncode":r.returncode,"stderr":r.stderr[-2000:] if not clean else ""})
                    if clean:outputs[(compiler[0],mode,i)]=r.stdout+"\nISAC_STDERR\n"+r.stderr
                    if not clean:break
                if not ok:break
            # Undefined/precondition-violating baseline inputs never become
            # transformation failures or silent positive numerical proofs.
            if ok:
                ref=outputs[("GCC","optimized",i)]
                checks=[compare_observables(ref,outputs[(c,m,i)]) for c in ("GCC","Clang") for m in ("optimized","asan_ubsan")]
                ok=all(x["correct"] for x in checks)
                if not ok:trials.append({"cross_compiler_observations":checks})
            if ok:valid.append(i)
            else:failures.append({"case":case,"trials":trials})
        return {"qualified":bool(valid),"valid_case_indices":valid,"invalid_baseline_inputs":failures,
                "scope":"standalone main console output and return" if self.fn.get("program_harness") else "tested function return and all caller argument storage; opaque global state not observed"},outputs

    def verify(self,label,raw,cases,valid,outputs):
        checks=[]
        for compiler in COMPILERS:
            for mode in ("optimized","asan_ubsan","forced_fallback"):
                built=self.build(label,raw,compiler,mode)
                if not built["compile_ok"]:return {"correct":False,"reason":"candidate_build_failed","checks":checks}
                for i in valid:
                    try:r=self.execute(label,compiler[0],mode,cases[i])
                    except BenchmarkError as exc:return {"correct":False,"reason":"candidate_timeout","error":str(exc),"checks":checks}
                    ref=outputs[(compiler[0],"optimized",i)]
                    check=compare_observables(ref,r.stdout+"\nISAC_STDERR\n"+r.stderr) if not r.returncode else {"correct":False,"reason":"candidate_runtime","stderr":r.stderr[-2000:]}
                    checks.append({"compiler":compiler[0],"mode":mode,"case":cases[i],**check})
                    if not check["correct"]:return {"correct":False,"reason":check["reason"],"checks":checks}
        result={"correct":True,"checks":checks,"numerical_checks":len(checks)}
        if label.startswith('phases_'):
            activity=verify_phase_activity(self,label,raw,cases,valid,outputs,COMPILERS)
            result['phase_activity']=activity
            if not activity['correct']:result.update(correct=False,reason=activity['reason'])
        return result

    def measure(self,label,case,samples=31):
        result={}
        for compiler in COMPILERS:
            original=[];candidate=[]
            for i in range(samples):
                order=("original",label) if i%2==0 else (label,"original")
                values={}
                for name in order:
                    try:run=self.execute(name,compiler[0],"optimized",case,measure=True,repeats=case.get("batch_count",1))
                    except BenchmarkError as exc:
                        return {"accepted":False,"reason":"timing_timeout","error":str(exc),"compilers":result}
                    found=re.findall(r"(?m)^TIME:([0-9.eE+-]+)$",run.stdout)
                    if run.returncode or len(found)!=1:return {"accepted":False,"reason":"timing_run_failed","compilers":result}
                    values[name]=float(found[0])
                original.append(values["original"]);candidate.append(values[label])
            result[compiler[0]]=comparison(original,candidate)
        minimum=2000 if case.get('cache_regime')=='beyond_llc' else 1
        long_enough=all(min(*r['original_samples_us'],*r['optimized_samples_us'])>=minimum for r in result.values())
        return {"accepted":long_enough and all(r["status"]=="confirmed_gain" for r in result.values()),"compilers":result,
                'reason':None if long_enough else 'timed_batch_too_short','minimum_timed_batch_us':minimum,
                "scope":"complete function calls on independently prepared inputs; internal preparation and compiler guards included",
                "batch_count":case.get("batch_count",1),"timer_values_are":"total batch microseconds; threshold applies to actual timed interval",
                "samples":samples,"fresh_process_per_call":True,"input_setup_outside_timed_function":True,
                'cache_regime':case.get('cache_regime','unproved'),
                'llc_bytes':case.get('llc_bytes'),'touched_bytes_lower_bound':case.get('touched_bytes_lower_bound'),
                'hardware_cache_misses_measured':False}

    def metric_evidence(self,label):
        originals=[b for b in self.builds if b["label"]=="original" and b["compiler"]=="GCC" and b["mode"]=="optimized"]
        candidates=[b for b in self.builds if b["label"]==label and b["compiler"]=="GCC" and b["mode"]=="optimized"]
        if not originals or not candidates:return {"regressed":False,"loops":[],"reason":"compiler_cost_unavailable"}
        before,after=originals[-1],candidates[-1];loops=[]
        for loop in ([] if label.startswith(('rows_','phases_')) else self.inventory["loops"]):
            if loop["start"] not in self.starts:continue
            a=match_cost_to_loop(before["gcc_cost_models"],loop,self.inventory["loops"])
            b=match_cost_to_loop(after["gcc_cost_models"],loop,self.inventory["loops"])
            loops.append({"loop_start":loop["start"],"line":loop["line"],"before":a,"after":b,
                          "change":compare_compiler_costs(a,b)})
        applied={}
        for compiler in COMPILERS:
            a=[b for b in self.builds if b["label"]=="original" and b["compiler"]==compiler[0] and b["mode"]=="optimized"]
            b=[b for b in self.builds if b["label"]==label and b["compiler"]==compiler[0] and b["mode"]=="optimized"]
            x,y=(a[-1].get("function_assembly",{}),b[-1].get("function_assembly",{})) if a and b else ({},{})
            applied[compiler[0]]={"available":bool(x.get("available") and y.get("available")),
                                  "function_instructions_changed":bool(x.get("available") and y.get("available") and x["instruction_sha256"]!=y["instruction_sha256"]),
                                  "before":x,"after":y}
        return {"regressed":any(l["change"]["decision"]=="metric_regression" for l in loops),"loops":loops,
                "compiler_application":applied,"measured_speedup":None,
                "alignment_status":"runtime alignment not inferred from unaligned-load mnemonics",
                "need_decision":"compiler model filters known regressions; unknown costs require measurement"}


def prepare_measurement_profile(exp,case,output_bytes):
    """Calibrate on the original; expensive and tiny functions use one policy."""
    if case is None:return None,{"reason":"no_qualified_nonempty_input"}
    if exp.fn.get("program_harness"):
        if getattr(exp,'require_beyond_llc',False):return None,{'reason':'no_proved_streaming_input_for_whole_program'}
        return case,{"batch_count":1,"reason":"standalone_main_remains_single_call"}
    times=[]
    for compiler in COMPILERS:
        try:trial=exp.execute("original",compiler[0],"optimized",case,measure=True)
        except BenchmarkError as exc:
            return None,{"reason":"profile_calibration_timeout","error":str(exc)}
        matches=re.findall(r"(?m)^TIME:([0-9.eE+-]+)$",trial.stdout)
        if trial.returncode or len(matches)!=1:
            return None,{"reason":"profile_calibration_failed","compiler":compiler[0]}
        times.append(float(matches[0]))
    try:plan=plan_measurement_batch(output_bytes,times)
    except ValueError as exc:return None,{"reason":"invalid_profile_calibration","error":str(exc)}
    if getattr(exp,'require_beyond_llc',False):
        if getattr(exp,'phase_plans',[]) and not exp.row_regions:
            profile,stream=streaming_phase_profile(exp,case,plan)
            return profile,{'calibration':plan,**stream}
        profile,stream=streaming_row_profile(exp,case,output_bytes,plan)
        return profile,{'calibration':plan,**stream}
    return {**case,"batch_count":plan["batch_count"]},plan


def evaluate_experiment(exp: NumericExperiment, *, artifacts: Path | None = None) -> dict:
    previous=os.sched_getaffinity(0) if hasattr(os,'sched_getaffinity') else None
    try:
        if previous:os.sched_setaffinity(0,{max(previous)})
        return _evaluate_experiment(exp,artifacts=artifacts)
    finally:
        if previous:os.sched_setaffinity(0,previous)


def _evaluate_experiment(exp: NumericExperiment, *, artifacts: Path | None = None) -> dict:
    """One public route for CLI, corpus and API; acceptance thresholds fixed."""
    cases=exp.cases();baseline,outputs=exp.baseline(cases);attempts=[];raw_candidates={}
    if artifacts:
        artifacts.mkdir(parents=True,exist_ok=True)
        (artifacts/("original"+exp.source.suffix)).write_bytes(exp.raw)
    active=[cases[i] for i in baseline.get("valid_case_indices",[]) if cases[i].get("zero_argument") is None and cases[i]["n"]>0]
    base_profile=max(active,key=lambda c:c["n"]) if active else None
    output_bytes=len(outputs[("GCC","optimized",cases.index(base_profile))].encode()) if base_profile else 0
    prepared_profile,profile_planning=prepare_measurement_profile(exp,base_profile,output_bytes) if baseline["qualified"] else (None,{"reason":"baseline_not_qualified"})
    if baseline["qualified"]:
        offered=exp.candidate_portfolio(prepared_profile) if hasattr(exp,'candidate_portfolio') else ((label,lambda f=f,s=s:exp.candidate(f,s)) for label,f,s in PORTFOLIO)
        for label,generate in offered:
            try:raw=generate()
            except ValueError as exc:
                attempts.append({"strategy":label,"correctness":{"correct":False,"reason":"candidate_not_offered","detail":str(exc)},"timing":None});continue
            if artifacts:(artifacts/(label+exp.source.suffix)).write_bytes(raw)
            proof=exp.verify(label,raw,cases,baseline["valid_case_indices"],outputs)
            metrics=exp.metric_evidence(label)
            profile=dict(prepared_profile) if prepared_profile else None
            batch_proof=None
            if profile and not exp.fn.get("program_harness"):
                count=profile["batch_count"]
                if count>1 and proof['correct'] and profile.get('cache_regime')=='beyond_llc':
                    try:batch_proof=verify_streaming_batch(exp,label,raw,profile,COMPILERS)
                    except BenchmarkError as exc:batch_proof={'correct':False,'reason':'streaming_observer_timeout','detail':str(exc),'checks':[]}
                    if not batch_proof['correct']:profile=None
                elif count>1 and proof["correct"]:
                    reference={};batch_checks=[]
                    chunk=profile.get('observation_chunk_count',count)
                    windows=[(i,min(chunk,count-i)) for i in range(0,count,chunk)]
                    for compiler,window in ((c,w) for c in COMPILERS for w in windows):
                        observed={**profile,'observation_window':window} if len(windows)>1 else profile
                        try:original=exp.execute("original",compiler[0],"optimized",observed)
                        except BenchmarkError as exc:
                            batch_checks.append({"compiler":compiler[0],"mode":"original","correct":False,"reason":"batch_reference_timeout","error":str(exc)});break
                        if original.returncode:
                            batch_checks.append({"compiler":compiler[0],"mode":"original","correct":False,"reason":"batch_reference_runtime_failed"});break
                        reference[compiler[0]]=original.stdout+"\nISAC_STDERR\n"+original.stderr
                        for mode in ("optimized","asan_ubsan","forced_fallback"):
                            try:trial=exp.execute(label,compiler[0],mode,observed)
                            except BenchmarkError as exc:
                                batch_checks.append({"compiler":compiler[0],"mode":mode,"correct":False,"reason":"batch_candidate_timeout","error":str(exc)});break
                            check=compare_observables(reference[compiler[0]],trial.stdout+"\nISAC_STDERR\n"+trial.stderr) if not original.returncode and not trial.returncode else {"correct":False,"reason":"batch_runtime_failed"}
                            batch_checks.append({"compiler":compiler[0],"mode":mode,'window':window,**check})
                            if not check["correct"]:break
                        if batch_checks and not batch_checks[-1]["correct"]:break
                    batch_proof={"correct":len(batch_checks)==6*len(windows) and all(c["correct"] for c in batch_checks),"checks":batch_checks,"batch_count":count,'observed_banks':count,'windows':windows}
                    if not batch_proof["correct"]:profile=None
            timing=exp.measure(label,profile) if proof["correct"] and profile and not metrics["regressed"] else None
            attempts.append({"strategy":label,"correctness":proof,"batch_correctness":batch_proof,"metrics":metrics,"timing":timing,"candidate_sha256":digest(raw),"profile":profile})
            raw_candidates[label]=raw
    result={"source_sha256":digest(exp.raw),"inventory":exp.inventory,"harness":exp.harness_metadata,"cases":cases,"baseline":baseline,"profile_planning":profile_planning,"attempts":attempts,"builds":exp.builds,
            "released_variant":"original", "original_preserved":True,"criterion":"unchanged: >=1us, speedup CV<=0.10, CI lower bound>1, both GCC and Clang, independent confirmation"}
    result['row_regions']=[region_record(r) for r in getattr(exp,'row_regions',[])]
    result['row_region_refusals']=getattr(exp,'row_refusals',[])
    result['kernel_patterns']=getattr(exp,'kernel_patterns',{'patterns':[],'recognition_only':True})
    result['release_requires_beyond_llc']=getattr(exp,'require_beyond_llc',False)
    winners=[a for a in attempts if a["timing"] and a["timing"]["accepted"]]
    if winners:
        winner=max(winners,key=lambda a:min(x["speedup"] for x in a["timing"]["compilers"].values()))
        confirmation=exp.measure(winner["strategy"],winner["profile"])
        result["independent_confirmation"]=confirmation
        if confirmation["accepted"]:result["released_variant"]=winner["strategy"]
    exported=raw_candidates.get(result["released_variant"],exp.raw)
    result["selected_code"]=exported.decode("utf-8")
    result["selected_source_sha256"]=digest(exported)
    if artifacts:
        selected=artifacts/("selected"+exp.source.suffix);selected.write_bytes(exported)
        result["selected_source"]=str(selected)
        (artifacts/"report.json").write_text(json.dumps(result,indent=2))
    return result


def run_numeric_portfolio_job(engine: BenchmarkEngine, source: str, language: str) -> dict:
    """Runner-only self-contained source contract; no client compiler flags."""
    if language not in ("c","c++"):raise ValueError("C or C++ required")
    if not source.strip() or len(source.encode())>engine.max_code_bytes:raise ValueError("source size invalid")
    # The general route allows console I/O and standard headers, while retaining
    # the isolated runner and refusing process/network/assembly entry points.
    if re.search(r"\b(?:system|popen|fork|vfork|exec\w*|dlopen|socket|connect|asm|__asm__?)\s*\(",source):
        raise ValueError("process, network and assembly effects are outside the source contract")
    with tempfile.TemporaryDirectory(prefix="isac-numeric-job-") as tmp:
        root=Path(tmp);os.chown(root,10002,10002)
        src=root/("input.cpp" if language=="c++" else "input.c");src.write_text(source)
        flags=["-x",language,"-std=c++17" if language=="c++" else "-std=c99","-D_DEFAULT_SOURCE"]
        if language=="c++":flags += ["-isystem","/usr/include/c++/12","-isystem","/usr/include/x86_64-linux-gnu/c++/12"]
        exp=NumericExperiment(src,CompilationContext(tuple(flags),str(root),"standalone_harness"),root/"experiment")
        result=evaluate_experiment(exp)
        result["success"]=True
        # The spool carries a compact review result, not full compiler dumps.
        for build in result["builds"]:build.pop("gcc_cost_models",None)
        return result


def main():
    p=argparse.ArgumentParser();p.add_argument("source");p.add_argument("--context",required=True);p.add_argument("--inspect",action="store_true");p.add_argument("--output",default="numeric-result.json");args=p.parse_args()
    ctx=CompilationContext(**json.loads(Path(args.context).read_text()))
    if args.inspect:
        result=discover_numeric_loops(Path(args.source),ctx)
    else:
        if not Path("/.dockerenv").exists():raise RuntimeError("execute with the isolated networkless benchmark runner")
        with tempfile.TemporaryDirectory(prefix="isac-numeric-") as tmp:
            os.chown(tmp,10002,10002)
            exp=NumericExperiment(Path(args.source),ctx,Path(tmp)/"case")
            result=evaluate_experiment(exp,artifacts=Path(args.output).with_suffix(".artifacts"))
            exported=result["selected_code"].encode()
            selected=Path(args.output).with_suffix(".selected"+exp.source.suffix)
            selected.write_bytes(exported);result["selected_source"]=str(selected);result["selected_source_sha256"]=digest(exported)
    Path(args.output).write_text(json.dumps(result,indent=2));print(json.dumps({"output":args.output,"released_variant":result.get("released_variant")}))


if __name__=="__main__":main()
