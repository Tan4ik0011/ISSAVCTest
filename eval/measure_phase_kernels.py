"""Extracted phase microbenchmarks; never a whole-program release proof.

IR formulas are lowered to explicit independent (pointer,stride) views.
Strided banks interleave disjoint columns so unused padding is not counted
as touched data and does not consume one dense matrix per input.
"""
import argparse
import copy
import hashlib
import json
import math
import os
import re
import tempfile
from pathlib import Path

from Backend.benchmarker import BenchmarkEngine
from Backend.numeric_process import bounded_run
from Backend.numeric_phase_codegen import prepare_phase,generate_phase,scalar,walk,signature,PhaseRejected
from Backend.leading_vectors_conditions import comparison
from Backend.row_portfolio_harness import llc_size_bytes
from Backend.benchmarker import BenchmarkError

ROOT=Path(__file__).resolve().parents[1]


def lower_pattern(pattern,source,length=4096,column_stride=17):
    """Retain arithmetic/masks/types, parameterize each distinct memory view."""
    source_plan=prepare_phase(pattern,source)
    plan=copy.deepcopy(source_plan);p=plan['pattern'];ind=p['range']['induction_usr']
    original_inputs=list(source_plan['inputs'].values());dtype=plan['dtype']
    # Independent banks cannot represent two offset views of one buffer.
    # Comparing two identically decoupled formulas would hide a recurrence.
    bases=set()
    for e in original_inputs:
        base=copy.deepcopy(e['base'])
        for node in walk(base):
            if node['op']=='value':
                node.pop('reference',None);node.pop('name',None)
        identity=signature(base)
        if identity in bases:
            raise PhaseRejected('shared-buffer views require a shared-buffer benchmark')
        bases.add(identity)
        if not any(node.get('usr')==ind for node in walk(e)):
            raise PhaseRejected('broadcast access cannot become an independent streaming view')
    original_start=p['range']['start']
    original_end=p['range']['condition']['args'][1]
    has_masks=any(phase['masks'] for phase in p['phases'])
    def constant_start(e):
        if e['op']=='constant' and e.get('type') in {'int','unsigned int'}:
            literal=re.sub(r'[uUlL]+$','',e['source'])
            try:
                return int(literal,16 if literal.lower().startswith('0x') else 2 if literal.lower().startswith('0b') else 8 if len(literal)>1 and literal.startswith('0') else 10)
            except ValueError:
                raise PhaseRejected('masked logical start is not a literal integer') from None
        if e['op'] in {'unary+','unary-'}:
            v=constant_start(e['args'][0]);return v if e['op']=='unary+' else -v
        raise PhaseRejected('masked extraction needs a constant logical start')
    logical_start=constant_start(original_start) if has_masks else 0
    if has_masks and (logical_start<0 or logical_start+length>2147483647):
        raise PhaseRejected('masked logical range cannot be represented safely')
    end_values={n['usr'] for n in walk(original_end) if n['op']=='value'}
    mask_values={n['usr'] for phase in p['phases'] for mask in phase['masks'] for n in walk(mask) if n['op']=='value'}
    if has_masks and end_values & mask_values and original_end['op']!='value':
        raise PhaseRejected('masked extraction needs an explicit logical bound binding')
    layout=[];mapping={}
    for slot,e in enumerate(original_inputs):
        contiguous=source_plan['memory_contiguous'][signature(e)]
        # A column of a fixed C matrix retains its declared row stride. For
        # dynamic/nested containers use a documented representative stride.
        dimensions=re.findall(r'\[(\d+)\]',str(e['base']))
        stride=1 if contiguous else (int(dimensions[-1]) if dimensions else column_stride)
        if stride<1 or stride>4096:raise PhaseRejected('unsupported benchmark stride')
        base={'op':'value','name':f'kb_v{slot}','usr':f'bench:view:{slot}','type':dtype+' *',
              'declaration_type':dtype+' *','automatic':True}
        idx={'op':'value','name':p['range']['induction'],'usr':ind,'type':p['range']['induction_type']}
        if stride!=1:idx={'op':'*','args':[idx,{'op':'constant','source':str(stride),'type':'int'}],'type':'int'}
        mapping[signature(e)]={'op':'load','base':base,'index':idx,'type':dtype,'layout':'flat'}
        layout.append({'slot':slot,'stride':stride,'source_access':scalar(e),'original_layout':e['layout'],
                       'stride_provenance':'unit stride' if contiguous else 'fixed declared stride' if dimensions else 'representative dynamic stride'})
    def transform(e):
        if signature(e) in mapping:return copy.deepcopy(mapping[signature(e)])
        result=copy.deepcopy(e)
        for field in ('args',):
            if field in e:result[field]=[transform(a) for a in e[field]]
        for field in ('base','index'):
            if field in e:result[field]=transform(e[field])
        return result
    for phase in p['phases']:
        phase['expression']=transform(phase['expression']);phase['target']=transform(phase['target'])
        def rebase_mask(e):
            if original_end['op']=='value' and e.get('usr')==original_end['usr']:
                end={'op':'value','name':'kb_n','usr':'bench:n','type':'int'}
                shift=logical_start-(p['range']['condition']['op']=='<=')
                return {'op':'+','args':[end,{'op':'constant','source':str(shift),'type':'int'}],'type':e['type']} if shift else end
            if e.get('usr')==ind and logical_start:
                return {'op':'+','args':[copy.deepcopy(e),{'op':'constant','source':str(logical_start),'type':p['range']['induction_type']}],
                        'type':p['range']['induction_type']}
            result=copy.deepcopy(e)
            if 'args' in e:result['args']=[rebase_mask(a) for a in e['args']]
            return result
        phase['masks']=[rebase_mask(m) for m in phase['masks']]
    values={}
    scalar_names={}
    for phase in p['phases']:
        for e in [phase['expression'],phase['target'],*phase['masks']]:
            for node in walk(e):
                if node['op']=='value' and node['usr']!=ind and not node['usr'].startswith('bench:'):
                    if node.get('type','').replace('const ','') not in {'float','double','int','unsigned int'}:
                        raise PhaseRejected('nonprimitive extracted scalar')
                    scalar_names.setdefault(node['usr'],f'kb_scalar_{len(scalar_names)}')
                    node['name']=node['reference']=scalar_names[node['usr']]
                    values[node['usr']]=node
    decl=[];targets={phase['target'].get('usr') for phase in p['phases'] if phase['phase']=='reduction'}
    for usr,node in values.items():
        typ=node['type'].replace('const ','')
        val='kb_n/2' if 'int' in typ else '0.125' if usr in targets else '0.25'
        decl.append(f'{typ} {node["name"]}=({typ})({val});')
    ind_name=p['range']['induction'];r=p['range']
    r.update(initialization=f'{r["induction_type"]} {ind_name}=0;',declared=True,
             start={'op':'constant','source':'0','type':'int'},
             condition={'op':'<','args':[{'op':'value','name':ind_name,'usr':ind,'type':r['induction_type']},
                                        {'op':'value','name':'kb_n','usr':'bench:n','type':'int'}],'type':'bool'})
    statements=[]
    for phase in p['phases']:
        expr=phase['expression'];target=scalar(phase['target'])
        if phase.get('recurrent'):
            stmt=f'{target}{expr["op"]}={scalar(expr["args"][0])};'
        else:stmt=f'{target}={scalar(expr)};'
        for mask in reversed(phase['masks']):stmt=f'if({scalar(mask)}){{{stmt}}}'
        statements.append(stmt)
    body='{'+''.join(statements)+'}'
    loop=f'for({r["initialization"]}{scalar(r["condition"])};{r["increment"]}){body}'
    p.update(body_source=body,loop_offset=0,end_offset=len(loop.encode()),auxiliary_inductions=[],escaped_reduction_targets=[])
    lowered=prepare_phase(p,loop)
    lowered['ordered_reduction']=pattern.get('reduction_order','').startswith('original scalar')
    lowered['dtype']=dtype
    aliases=''.join(f'{dtype}* kb_v{x["slot"]}=kb_bank.v[{x["slot"]}];' for x in layout)
    outputs=''.join(f'kb_bank.out[{j}]={scalar(phase["target"])};' for j,phase in enumerate(p['phases']) if phase['phase']=='reduction')
    return {'loop':loop,'plan':lowered,'layout':layout,'declarations':aliases+''.join(decl),
            'outputs':outputs,'dtype':dtype,'length':length,
            'outputs_count':sum(phase['phase']=='reduction' for phase in p['phases']),
            'logical_start':logical_start,
            'scope':'adapted extracted formula; independent views; not original whole-program execution'}


def touched_elements(kernel):
    """Union of actually accessed lane positions per independent memory view."""
    p=kernel['plan']['pattern'];ind=p['range']['induction_usr'];n=kernel['length']
    targets={phase['target'].get('usr') for phase in p['phases'] if phase['phase']=='reduction'}
    def value(e,lane):
        op=e['op'];args=e.get('args',[])
        if op=='constant':return int(e['source'])
        if op=='value':return lane if e['usr']==ind else n if e['usr']=='bench:n' else n//2
        a,b=(value(x,lane) for x in args)
        if op=='!=':return a!=b
        if op=='==':return a==b
        if op=='<':return a<b
        if op=='<=':return a<=b
        if op=='>':return a>b
        if op=='>=':return a>=b
        if op=='+':return a+b
        if op=='-':return a-b
        if op=='*':return a*b
        raise PhaseRejected('unsupported footprint mask')
    seen=[set() for _ in kernel['layout']]
    for phase in p['phases']:
        slots={int(node['base']['usr'].split(':')[-1]) for e in [phase['expression'],phase['target']] for node in walk(e)
               if node['op']=='load' and node['base'].get('usr','').startswith('bench:view:')}
        for lane in range(n):
            if all(value(mask,lane) for mask in phase['masks']):
                for slot in slots:seen[slot].add(lane)
    return sum(len(s) for s in seen)


HARNESS=r'''
#include <immintrin.h>
#include <stdint.h>
#include <vector>
#include <cstdio>
#include <cstdlib>
#include <cmath>
#include <cstring>
#include <cerrno>
#include <cfenv>
#include <chrono>
#include <sched.h>
using T=KTYPE;
constexpr int NV=KINPUTS,NO=KOUTPUTS;
struct Bank {T* v[NV];T* pack[NV]{};T out[NO?NO:1]{};};
static const int strides[NV]={KSTRIDES};
KFUNCTIONS
using Fn=void(*)(Bank&,int);
static Fn funcs[]={kb_original,kb_N1,kb_N4,KMVVFUNC,kb_core};
static volatile double observer;
static bool eq(T a,T b){return (a!=0||b!=0||std::signbit(a)==std::signbit(b))&&std::isfinite(a)&&std::isfinite(b)&&std::fabs(a-b)<=ATOL+RTOL*std::fabs(a);}
int main(int argc,char**argv){
 int n=argc>1?atoi(argv[1]):4096,count=argc>2?atoi(argv[2]):2,which=argc>3?atoi(argv[3]):0;
 const char* mode=argc>4?argv[4]:"verify";int shift=argc>5?atoi(argv[5]):0;
 cpu_set_t allowed;CPU_ZERO(&allowed);if(sched_getaffinity(0,sizeof(allowed),&allowed)==0){int cpu=-1;for(int i=0;i<CPU_SETSIZE;++i)if(CPU_ISSET(i,&allowed))cpu=i;if(cpu>=0){cpu_set_t one;CPU_ZERO(&one);CPU_SET(cpu,&one);sched_setaffinity(0,sizeof(one),&one);}}
 std::vector<T> pools[NV],refs[NV];std::vector<Bank> banks(count),reference(count);
 bool verify=strcmp(mode,"verify")==0;
 for(int s=0;s<NV;++s){size_t stride=strides[s],groups=(count+stride-1)/stride;
  pools[s].resize(groups*n*stride+shift+8);for(size_t i=0;i<pools[s].size();++i)pools[s][i]=(T)((int)((i*37+s*11)%101)-50)/(T)128;
  if(verify)refs[s]=pools[s];
  for(int k=0;k<count;++k){size_t pos=(k/stride)*(size_t)n*stride+k%stride+shift;banks[k].v[s]=pools[s].data()+pos;if(verify)reference[k].v[s]=refs[s].data()+pos;}
 }
 if(verify){
  for(int k=0;k<count;++k){if(which==4)kb_prepare(banks[k],n);errno=0;feclearexcept(FE_ALL_EXCEPT);kb_original(reference[k],n);int oe=errno,of=fetestexcept(FE_ALL_EXCEPT);
   errno=0;feclearexcept(FE_ALL_EXCEPT);funcs[which](banks[k],n);if(oe!=errno||of!=fetestexcept(FE_ALL_EXCEPT)){printf("FP_STATE_FAIL:%d\n",k);return 4;}
   for(int j=0;j<NO;++j)if(!eq(reference[k].out[j],banks[k].out[j])){printf("RESULT_FAIL:%d:%d\n",k,j);return 5;}if(which==4)kb_free(banks[k],n);}
  for(int s=0;s<NV;++s)for(size_t i=0;i<pools[s].size();++i){T initial=(T)((int)((i*37+s*11)%101)-50)/(T)128;
   bool unchanged=memcmp(&refs[s][i],&initial,sizeof(T))==0;
   if(unchanged?memcmp(&refs[s][i],&pools[s][i],sizeof(T))!=0:!eq(refs[s][i],pools[s][i])){printf("MEMORY_FAIL:%d:%zu\n",s,i);return 6;}}
  printf("OK\n");return 0;
 }
 bool core=strcmp(mode,"core")==0,prep=strcmp(mode,"prepare")==0;
 if(KHASMVV&&which==3&&core)for(int k=0;k<count;++k)kb_prepare(banks[k],n);
 Fn invoke=(KHASMVV&&which==3&&core)?kb_core:funcs[which];
 auto start=std::chrono::steady_clock::now();
 if(prep){for(int k=0;k<count;++k){kb_prepare(banks[k],n);kb_free(banks[k],n);}}
 else for(int k=0;k<count;++k)invoke(banks[k],n);
 auto end=std::chrono::steady_clock::now();
 if(KHASMVV&&which==3&&core)for(int k=0;k<count;++k)kb_free(banks[k],n);
 double sum=0;for(int k=0;k<count;++k){for(int j=0;j<NO;++j)sum+=banks[k].out[j];for(int s=0;s<NV;++s)sum+=banks[k].v[s][(n-1)*strides[s]];}observer=sum;
 printf("TIME:%.17g\n",std::chrono::duration<double,std::micro>(end-start).count());return 0;
}
'''


def build_harness(kernel):
    loop=kernel['loop'];plan=kernel['plan'];decl=kernel['declarations'];out=kernel['outputs']
    functions=[f'__attribute__((noinline)) static void kb_original(Bank& kb_bank,int kb_n){{{decl}{loop}{out}}}']
    mvv='MVV' in plan['variants'];parts={}
    for variant in plan['variants']:
        candidate=generate_phase(loop,plan,variant,parts=parts if variant=='MVV' else None)
        functions.append(f'__attribute__((noinline)) static void kb_{variant}(Bank& kb_bank,int kb_n){{{decl}\n{candidate}\n{out}}}')
    if mvv:
        prefix=parts['prefix'];slots=parts['pack_slots']
        prep=parts['setup']+parts['preparation']
        prep+=' if(!'+prefix+'fast)std::abort();'
        prep+=''.join(f'kb_bank.pack[{s}]={prefix}pack{s};' for s in slots)+'}'
        external=''.join(f'T* {prefix}pack{s}=kb_bank.pack[{s}];' for s in slots)
        core=parts['setup']+external+parts['compute']+'}'
        free=''.join(f'_mm_free(kb_bank.pack[{s}]);kb_bank.pack[{s}]=nullptr;' for s in slots)
        functions += [f'__attribute__((noinline)) static void kb_prepare(Bank& kb_bank,int kb_n){{{decl}{prep}}}',
                      f'__attribute__((noinline)) static void kb_core(Bank& kb_bank,int kb_n){{{decl}\n#ifdef ISAC_NUMERIC_ORIGINAL\n{loop}\n#else\n{core}\n#endif\n{out}}}',
                      f'__attribute__((noinline)) static void kb_free(Bank& kb_bank,int kb_n){{{free}}}']
    else:
        functions += ['static void kb_prepare(Bank&,int){}','static void kb_core(Bank&,int){}','static void kb_free(Bank&,int){}']
    substitutions={'KTYPE':kernel['dtype'],'KINPUTS':str(len(kernel['layout'])),'KOUTPUTS':str(kernel['outputs_count']),
        'KSTRIDES':','.join(str(x['stride']) for x in kernel['layout']),'KFUNCTIONS':'\n'.join(functions),
        'KMVVFUNC':'kb_MVV' if mvv else 'nullptr','KHASMVV':'true' if mvv else 'false',
        'ATOL':'1e-6' if kernel['dtype']=='float' else '1e-12','RTOL':'1e-5' if kernel['dtype']=='float' else '1e-10'}
    result=HARNESS
    for key in sorted(substitutions,key=len,reverse=True):result=result.replace(key,substitutions[key])
    return result


def collect_patterns():
    summary=json.loads((ROOT/'work/phase-generators-v1/final-corpus-summary.json').read_text(encoding='utf-8'))
    manifest=json.loads((ROOT/'eval/egunov_numeric_corpus/frozen-50.json').read_text(encoding='utf-8'))
    frozen={r['id']:r for r in manifest['records']};items=[]
    for row in summary['records']:
        if not row['vector_path_exercised']:continue
        report_path=ROOT/f'work/egunov-phases-v{row["version"]}'/row['id']/'report.json'
        report=json.loads(report_path.read_text(encoding='utf-8'));source=(ROOT/row['source']).read_text(encoding='utf-8')
        assert hashlib.sha256(source.encode()).hexdigest()==frozen[row['id']]['source']['sha256']
        for p in report['kernel_patterns']['patterns']:
            if p.get('generator_available'):
                items.append({'id':row['id'],'source':row['source'],'pattern':p,'source_code':source})
    return items


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',default='/results');parser.add_argument('--preflight',action='store_true');parser.add_argument('--ids',nargs='*');parser.add_argument('--samples',type=int,default=31);parser.add_argument('--length',type=int,default=4096)
    parser.add_argument('--column-stride',type=int,default=17);parser.add_argument('--strided-only',action='store_true')
    args=parser.parse_args();output=Path(args.output);output.mkdir(parents=True,exist_ok=True)
    items=collect_patterns();results=[];llc=llc_size_bytes()
    measured_by_hash={}
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002)
    with tempfile.TemporaryDirectory() as tmp:
        directory=Path(tmp);os.chown(directory,10002,10002)
        def run(cmd,san=False):return bounded_run(engine,cmd,cwd=directory,timeout=90 if cmd[0] in ('g++','clang++') else 45,memory_limit=None if san else 1536*1024**2)
        for item in items:
            if args.ids and item['id'] not in args.ids:continue
            p=item['pattern'];key=item['id']+'-'+str(p['loop_offset']);artifact=output/key;artifact.mkdir(exist_ok=True)
            old=json.loads((artifact/'report.json').read_text()) if (artifact/'report.json').exists() and not args.preflight else None
            record={'id':item['id'],'key':key,'function':p['function'],'line':p['line'],'family':p['family'],
                    'source':item['source'],'original_block_sha256':p['source_sha256'],'kernel_scope_only':True,
                    'whole_program_gain':None,'samples':args.samples,'compilers':{}}
            try:
                kernel=lower_pattern(p,item['source_code'],args.length,args.column_stride);code=build_harness(kernel)
                if args.strided_only and all(x['stride']==1 for x in kernel['layout']):continue
                nv=len(kernel['layout']);size=4 if kernel['dtype']=='float' else 8;n=args.length
                touched=touched_elements(kernel)*size
                if not touched:raise PhaseRejected('empty extracted footprint')
                count=math.ceil(4*llc/touched)
                allocated=sum(((count+x['stride']-1)//x['stride'])*n*x['stride']*size for x in kernel['layout'])+count*(nv*16+max(1,kernel['outputs_count'])*size)
                if allocated*2>1024*1024**2:raise PhaseRejected('memory budget including optional packed workspace')
                record.update(layout=kernel['layout'],length=n,batch_count=count,dtype=kernel['dtype'],
                              touched_bytes_per_input=touched,touched_bytes_lower_bound=count*touched,llc_bytes=llc,allocated_bytes=allocated,
                              hardware_cache_misses_measured=False,scalar_order=kernel['plan']['ordered_reduction'] or kernel['dtype']=='float' or kernel['plan']['requires_ordered_reduction'],
                              geometry_changed=True,variants=kernel['plan']['variants'],lowered_loop=kernel['loop'],
                              harness_sha256=hashlib.sha256(code.encode()).hexdigest(),
                              preparation_accounting='MVV core prepacked outside timer; preparation includes allocation, packing, and free; total directly measured per call')
                if old is not None:
                    if any(old.get(x)!=record[x] for x in ('length','batch_count','touched_bytes_lower_bound','samples','harness_sha256')):
                        raise RuntimeError('existing artifact geometry or harness differs; use a new output directory')
                    if old.get('status')!='measured' or set(old.get('compilers',{}))!={'GCC','Clang'} or 'independent_confirmation' not in old:
                        raise RuntimeError('existing artifact is incomplete; preserve it and use a new output directory')
                    results.append(old);measured_by_hash[old['harness_sha256']]=old;continue
                src=directory/'kernel.cpp';src.write_text(code);(artifact/'kernel.cpp').write_text(code)
                original=item['source_code'].encode()[p['loop_offset']:p['end_offset']]
                assert hashlib.sha256(original).hexdigest()==p['source_sha256']
                (artifact/'original-block.txt').write_bytes(original)
                if args.preflight:record['status']='constructed'
                elif record['harness_sha256'] in measured_by_hash:
                    previous=measured_by_hash[record['harness_sha256']]
                    assert all(previous[x]==record[x] for x in ('length','batch_count','touched_bytes_lower_bound','samples'))
                    record.update(status='measured',compilers=copy.deepcopy(previous['compilers']),
                                  reused_identical_harness_from=previous['key'])
                else:
                    record['status']='measured'
                    executables_by_compiler={}
                    for compiler,driver in [('GCC','g++'),('Clang','clang++')]:
                        cr={'checks':[],'variants':{}};record['compilers'][compiler]=cr
                        executables={}
                        for mode in ['optimized','asan_ubsan','forced_fallback']:
                            exe=directory/f'kernel-{compiler}-{mode}';flags=['-std=c++17','-mavx2','-ffp-contract=off','-O3' if mode=='optimized' else '-O1']
                            if mode!='optimized':flags+=['-fsanitize=address,undefined','-fno-sanitize-recover=all','-fno-pie','-no-pie']
                            if mode=='forced_fallback':flags+=['-DISAC_NUMERIC_ORIGINAL=1']
                            built=run([driver,*flags,str(src),'-lm','-o',str(exe)])
                            if built.returncode:raise RuntimeError('build '+compiler+' '+mode+': '+built.stderr[-3000:])
                            executables[mode]=str(exe)
                            for variant in kernel['plan']['variants']:
                                vi={'N1':1,'N4':2,'MVV':3}[variant]
                                for length,offset in [(3,0),(17,1),(n,0)]:
                                    for checked_vi in ([vi,4] if variant=='MVV' and length>=17 else [vi]):
                                        checked=run([str(exe),str(length),'3',str(checked_vi),'verify',str(offset)],san=mode!='optimized')
                                        cr['checks'].append({'mode':mode,'variant':variant,'core_only':checked_vi==4,'n':length,'offset':offset,'correct':checked.returncode==0,'output':checked.stdout[-500:],'error':checked.stderr[-1000:]})
                                        if checked.returncode:raise RuntimeError('qualification failed '+compiler+' '+variant+' '+mode+' '+checked.stdout+checked.stderr[-1000:])
                        executables_by_compiler[compiler]=executables['optimized']
                        for variant in kernel['plan']['variants']:
                            vi={'N1':1,'N4':2,'MVV':3}[variant]
                            for checked_vi in ([vi,4] if variant=='MVV' else [vi]):
                                checked=run([executables['optimized'],str(n),str(count),str(checked_vi),'verify','1'])
                                cr['checks'].append({'mode':'optimized_streaming_all_inputs','variant':variant,'core_only':checked_vi==4,
                                                    'n':n,'batch_count':count,'correct':checked.returncode==0,'output':checked.stdout[-500:]})
                                if checked.returncode:raise RuntimeError('all-input qualification failed '+compiler+' '+variant+checked.stdout+checked.stderr[-1000:])
                        # Compile all modes before any timing; never run heavy
                        # builds/tests concurrently with measurements.
                        def timed(vi,mode):
                            trial=run([executables['optimized'],str(n),str(count),str(vi),mode,'1'])
                            if trial.returncode:raise RuntimeError('timing runtime: '+trial.stderr[-1000:])
                            found=re.search(r'TIME:([0-9.eE+-]+)',trial.stdout)
                            if not found:raise RuntimeError('missing timer')
                            return float(found[1])
                        for variant in kernel['plan']['variants']:
                            vi={'N1':1,'N4':2,'MVV':3}[variant];vr={};cr['variants'][variant]=vr
                            for regime in (['total','core'] if variant=='MVV' else ['total']):
                                before=[];after=[]
                                for sample in range(args.samples):
                                    if sample%2:opt=timed(vi,regime);orig=timed(0,'total')
                                    else:orig=timed(0,'total');opt=timed(vi,regime)
                                    before.append(orig);after.append(opt)
                                stats=comparison(before,after)
                                if min(before+after)<2000:stats.update(status='clock_limited_batch')
                                vr[regime]={'original_samples_us':before,'optimized_samples_us':after,**stats}
                            if variant=='MVV':vr['preparation_and_free_samples_us']=[timed(vi,'prepare') for _ in range(args.samples)]
                        (artifact/'report.json').write_text(json.dumps(record,indent=2));print(json.dumps({'key':key,'compiler':compiler,'status':'measured'}),flush=True)
                    # Confirm the best total-time candidate and any gain of
                    # prepacked MVV independently after primary selection.
                    choices=[]
                    for variant in kernel['plan']['variants']:
                        if all(record['compilers'][c]['variants'][variant]['total']['status']=='confirmed_gain' for c in ('GCC','Clang')):
                            choices.append((min(record['compilers'][c]['variants'][variant]['total']['speedup'] for c in ('GCC','Clang')),variant,'total'))
                    selected=[max(choices)] if choices else []
                    if 'MVV' in kernel['plan']['variants'] and all(record['compilers'][c]['variants']['MVV']['core']['status']=='confirmed_gain' for c in ('GCC','Clang')):
                        selected.append((0,'MVV','core'))
                    record['independent_confirmation']={}
                    for _,variant,regime in selected:
                        confirmed={};record['independent_confirmation'][variant+'_'+regime]=confirmed
                        vi={'N1':1,'N4':2,'MVV':3}[variant]
                        for compiler in ('GCC','Clang'):
                            before=[];after=[]
                            def confirmation_time(index,channel):
                                trial=run([executables_by_compiler[compiler],str(n),str(count),str(index),channel,'1'])
                                if trial.returncode:raise RuntimeError('confirmation runtime: '+trial.stderr[-1000:])
                                return float(re.search(r'TIME:([0-9.eE+-]+)',trial.stdout)[1])
                            for sample in range(args.samples):
                                if sample%2:opt=confirmation_time(vi,regime);orig=confirmation_time(0,'total')
                                else:orig=confirmation_time(0,'total');opt=confirmation_time(vi,regime)
                                before.append(orig);after.append(opt)
                            stats=comparison(before,after)
                            if min(before+after)<2000:stats.update(status='clock_limited_batch')
                            confirmed[compiler]={'original_samples_us':before,'optimized_samples_us':after,**stats}
                    print(json.dumps({'key':key,'confirmed_variants':list(record['independent_confirmation'])}),flush=True)
            except (ValueError,RuntimeError,BenchmarkError) as exc:
                if old is not None:raise
                record.update(status='refused_or_failed',reason=str(exc))
            if record['status']=='measured':measured_by_hash[record['harness_sha256']]=record
            (artifact/'report.json').write_text(json.dumps(record,indent=2));results.append(record)
            print(json.dumps({'key':key,'status':record['status'],'reason':record.get('reason')}),flush=True)
    summary={'scope':'adapted extracted kernels from 14 vector-exercised sources; not whole-program gains',
             'records':results,'source_count':len({r['id'] for r in results}),'block_count':len(results),
             'measured_blocks':sum(r['status']=='measured' for r in results),'preflight':args.preflight}
    (output/'summary.json').write_text(json.dumps(summary,indent=2));print(json.dumps({k:v for k,v in summary.items() if k!='records'}),flush=True)


if __name__=='__main__':main()
