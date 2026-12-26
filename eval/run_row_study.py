"""Controlled study. Compile/run only inside the networkless runner container.

One invocation prepares and verifies binaries, then launches each independent
measurement as a new uid-10002 process. Training cannot execute held-out inputs.
"""
import argparse
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time
from collections import Counter

from Backend.benchmarker import BenchmarkEngine
from Backend.checked_leading_vectors import discover_leading_vectors_plans, analyze_leading_vectors
from Backend.checked_row_simd import build_row_candidates
from Backend.leading_vectors_runner import _harness, FLAGS
from Backend.leading_vectors_conditions import comparison
from Backend.row_simd_selection import select_row_candidate, ROW_VARIANTS

ROOT=Path(__file__).resolve().parents[1]
PROTOCOL=ROOT/'eval/row_study_protocol.json'
def sha(data): return hashlib.sha256(data).hexdigest()
def read_json(path): return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def geometries(mode, precision, protocol):
    if mode=='repeat': return [(64,n,p,1,5,0,1) for n in (64,256,1024) for p in (0,1,2)]
    p=protocol['training' if mode=='train' else 'holdout'];w=4 if precision=='double' else 8
    offsets=((0,w-1),(w-1,0)) if mode=='train' else p['offset_pairs']
    result=[(r,n,pad,s,a,v,profile) for r,n,pad,s,(a,v),profile in itertools.product(p['rows'],p['n'],p['pad'],p['start'],offsets,p['profiles'])]
    if mode=='holdout': result+=list(map(tuple,protocol['outside_controls']))
    return result

def counters():
    table={}
    for line in Path('/proc/stat').read_text().splitlines():
        if re.match(r'cpu(?:\d+)? ',line):
            fields=line.split();table[fields[0]]=list(map(int,fields[1:9]))
    return table

def quiet_window(protocol):
    p=protocol['load_gate']; probes=[];cpu=protocol['cpu']
    for _ in range(p['attempts']):
        before=counters();time.sleep(p['probe_seconds']);after=counters()
        idle={}
        for key in ('cpu',f'cpu{cpu}'):
            delta=[b-a for a,b in zip(before[key],after[key])]
            idle[key]=(delta[3]+delta[4])/sum(delta) if sum(delta) else 0
        valid=idle[f'cpu{cpu}']>=p['target_idle_fraction_min'] and 1-idle['cpu']<=p['aggregate_busy_fraction_max']
        probes.append({'idle_fraction':idle,'valid':valid})
        if valid: break
    return {'valid':valid,'probes':probes,'limitation':'Linux guest idle observation; Windows host interference is not excluded'}

def cgroup():
    return {p:Path('/sys/fs/cgroup/'+p).read_text().strip() for p in ('cpu.max','cpu.stat') if Path('/sys/fs/cgroup/'+p).exists()}

def bench_template(precision, gs, samples):
    # Owned template: replace only the timing/benchmark section of the checked harness.
    values=','.join('{'+','.join(map(str,g))+'}' for g in gs)
    code=r'''
static volatile T study_sink=0;
static double study_timed(Kernel f,const std::vector<T>& input,std::vector<T>& work,
 const std::vector<T>& v,int rows,int lda,int start,int n,int ao,int vo) {
 double total=0;
 for(int i=0;i<4;++i){
  std::copy(input.begin(),input.end(),work.begin());
  asm volatile("" : : "g"(work.data()) : "memory");
  auto t0=std::chrono::steady_clock::now();
  f(work.data()+ao,v.data()+vo,rows,lda,start,n,T(0.13/n));
  asm volatile("" : : "g"(work.data()) : "memory");
  auto t1=std::chrono::steady_clock::now();
  total+=std::chrono::duration<double,std::micro>(t1-t0).count();study_sink+=work[ao+i];
 }
 return total/4;
}
static void bench(){
 const Kernel variants[]={baseline,native_N1,native_N4,transformed};
 const char* names[]={"original","N1","N4","MVV"};
 const int geometry[][7]={GEOMETRY};
 std::cout<<"[";bool comma=false;
 for(auto& g:geometry){
  int rows=g[0],n=g[1],lda=n+g[2],start=g[3],ao=g[4],vo=g[5],profile=g[6];
  std::vector<T> input(rows*lda+ao+16),work(input.size()),v(n+vo+16);
  for(std::size_t j=0;j<input.size();++j)input[j]=value(j,profile);
  for(std::size_t j=0;j<v.size();++j)v[j]=value(j+71,profile);
  // Verify exactly the new sizes, offsets, data and guards before each timed run.
  auto ref=input;baseline(ref.data()+ao,v.data()+vo,rows,lda,start,n,T(0.13/n));
  for(int k=1;k<4;++k){
   work=input;auto saved_v=v;variants[k](work.data()+ao,v.data()+vo,rows,lda,start,n,T(0.13/n));
   if(std::memcmp(v.data(),saved_v.data(),v.size()*sizeof(T)))std::exit(5);
   for(std::size_t i=0;i<input.size();++i){
    int rel=int(i)-ao;bool active=rel>=0 && rel/lda<rows && rel%lda>=start && rel%lda<n;
    bool ok=active ? equal_number(ref[i],work[i]) : std::memcmp(&ref[i],&work[i],sizeof(T))==0;
    if(!ok){std::cerr<<"study correctness failed";std::exit(4);}
   }
  }
  for(int w=0;w<3;++w)for(auto f:variants)study_timed(f,input,work,v,rows,lda,start,n,ao,vo);
  std::array<std::vector<double>,4> samples;
  for(int j=0;j<SAMPLES;++j){
   double times[4]={};
   for(int pass=0;pass<2;++pass)for(int pos=0;pos<4;++pos){
    int k=(j+(pass?3-pos:pos))%4;
    times[k]+=study_timed(variants[k],input,work,v,rows,lda,start,n,ao,vo)/2;
   }
   for(int k=0;k<4;++k)samples[k].push_back(times[k]);
  }
  if(comma)std::cout<<",";comma=true;
  std::cout<<"{\"rows\":"<<rows<<",\"n\":"<<n<<",\"lda\":"<<lda<<",\"start\":"<<start
   <<",\"matrix_offset\":"<<ao<<",\"vector_offset\":"<<vo<<",\"profile\":"<<profile
   <<",\"matrix_mod32\":"<<(reinterpret_cast<std::uintptr_t>(work.data()+ao)%32)
   <<",\"vector_mod32\":"<<(reinterpret_cast<std::uintptr_t>(v.data()+vo)%32)
   <<",\"verified\":true,\"samples_us\":{";
  for(int k=0;k<4;++k){if(k)std::cout<<",";std::cout<<"\""<<names[k]<<"\":[";
   for(std::size_t j=0;j<samples[k].size();++j){if(j)std::cout<<",";std::cout<<samples[k][j];}std::cout<<"]";}
  std::cout<<"}}";
 }
 std::cout<<"]";
}
'''
    return re.sub(r'\bT\b',precision,code.replace('GEOMETRY',values).replace('SAMPLES',str(samples)))

def make_wrapper(source, mode, protocol, precision):
    plan,=discover_leading_vectors_plans(source);shape=analyze_leading_vectors(source,loop_offset=plan.loop_offset)
    candidates=build_row_candidates(source,plan)
    bindings={'pitch_extra':3,'origin_shift':2,'end_trim':1,'damping':0.5} if mode=='repeat' else None
    original=_harness(source,candidates['MVV'],shape,protocol['samples'],instrument=False,
                      alternatives={v:candidates[v] for v in ('N1','N4')},scalar_bindings=bindings)
    # The timing template must preserve names containing uppercase T; regex substitutes a type token only.
    replacement=bench_template(precision,geometries(mode,precision,protocol),protocol['samples'])
    wrapper=original[:original.index('static volatile '+precision+' sink = 0;')]+replacement+'\nint main(){std::cout<<std::setprecision(17);bench();}\n'
    verified=_harness(source,candidates['MVV'],shape,protocol['samples'],alternatives={v:candidates[v] for v in ('N1','N4')},scalar_bindings=bindings)
    return wrapper,verified,plan,candidates

def in_rule(m,rule):
    return (rule['min_rows']<=m['rows']<=rule['max_rows'] and rule['min_n']<=m['n']<=rule['max_n']
            and 0<=m['lda']-m['n']<=3 and 0<=m['start']<=7)

def freeze_rules(report,protocol):
    rules={}
    for precision in ('double','float'):
        runs=[run for run in report['runs'] if run['scalar_type']==precision]
        expected_runs={(i,c) for i in range(protocol['independent_processes']['train']) for c in ('GCC','Clang')}
        keys=[(r['run_index'],r['compiler']) for r in runs]
        expected_geometry=set(geometries('train',precision,protocol))
        def complete(run):
            actual=[(m['rows'],m['n'],m['lda']-m['n'],m['start'],m['matrix_offset'],m['vector_offset'],m['profile']) for m in run['measurements']]
            return len(actual)==len(expected_geometry) and set(actual)==expected_geometry and all(m['verified'] for m in run['measurements'])
        entries=[m for run in runs for m in run['measurements']]
        options=[]
        if (len(keys)!=len(expected_runs) or set(keys)!=expected_runs or not all(complete(r) for r in runs)
                or any(not run['load_control']['valid'] for run in runs)):
            rules[precision]=None;continue
        for r,n,v in itertools.product(protocol['rule_candidates']['min_rows'],protocol['rule_candidates']['min_n'],('N1','N4')):
            rule={'min_rows':r,'max_rows':64,'min_n':n,'max_n':1024,'variant':v}
            selected=[m for m in entries if in_rule(m,rule)]
            if selected and all(m['comparisons'][v]['status']=='confirmed_gain' for m in selected):
                score=math.exp(sum(math.log(m['comparisons'][v]['speedup']) for m in selected)/len(selected))
                options.append((len(selected),score,v=='N1',rule))
        rules[precision]=max(options,key=lambda o:o[:3])[3] if options else None
    return rules

def campaign(mode, frozen=None):
    if os.name!='posix' or not Path('/.dockerenv').exists(): raise RuntimeError('networkless Docker runner required')
    protocol=read_json(PROTOCOL);protocol_sha=sha(PROTOCOL.read_bytes())
    if frozen is not None and frozen['protocol_sha256']!=protocol_sha: raise ValueError('changed protocol')
    affinity=sorted(os.sched_getaffinity(0));os.sched_setaffinity(0,{protocol['cpu']})
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002,performance_samples=protocol['samples'])
    report={'schema_version':1,'mode':mode,'protocol_sha256':protocol_sha,'runs':[], 'verification':[],
            'environment':{'initial_affinity':affinity,'affinity':sorted(os.sched_getaffinity(0)),'cgroup':cgroup(),
                           'cpuinfo':Path('/proc/cpuinfo').read_text().split('\n\n')[0]},
            'timing_protocol':{'samples':protocol['samples'],'calls_per_channel_per_sample':8,'warmups':3,
                'order':'rotating forward/reverse','cache':'warm; restore outside timer','scope':protocol['scope']}}
    names=['e45'] if mode=='repeat' else ['lapack_right_double','lapack_right_float']
    with tempfile.TemporaryDirectory(prefix='isac-study-') as temp:
        cwd=Path(temp);os.chown(cwd,10002,10002)
        def run(cmd, memory=1024*1024*1024):
            p=engine._run_process(cmd,cwd=cwd,timeout=120,memory_limit=memory,cpu_limit=120)
            if p.returncode: raise RuntimeError((p.stderr or p.stdout)[-3000:])
            return p.stdout
        binaries=[]
        for name in names:
            path=ROOT/('examples/e45_row_scenario.cpp' if name=='e45' else f'eval/real_row_corpus/adapters/{name}.cpp')
            source=path.read_text();precision='float' if name.endswith('float') else 'double'
            timed,verified,plan,candidates=make_wrapper(source,mode,protocol,precision)
            if frozen is not None and sha(source.encode())!=frozen['source_hashes'][precision]: raise ValueError('changed held-out kernel')
            for compiler,binary in (('GCC','g++'),('Clang','clang++')):
                prefix=f'{name}-{compiler}';src=cwd/(prefix+'.cpp');src.write_text(timed)
                vs=cwd/(prefix+'-verify.cpp');vs.write_text(verified)
                checks={}
                for check_mode,flags in (('optimized',FLAGS),('asan_ubsan',('-O1','-mavx2','-std=c++17','-ffp-contract=off','-fsanitize=address,undefined','-fno-sanitize-recover=all','-fno-omit-frame-pointer','-fno-pie','-no-pie'))):
                    exe=cwd/(prefix+'-'+check_mode);run([binary,*flags,str(vs),'-o',str(exe)])
                    checks[check_mode]=json.loads(run([str(exe)],memory=None if check_mode=='asan_ubsan' else 1024*1024*1024))
                    if not all(item['result']['verified'] for item in checks[check_mode]): raise ValueError('failed verification')
                report['verification'].append({'scalar_type':precision,'compiler':compiler,'source_sha256':sha(source.encode()),'results':checks})
                exe=cwd/prefix;run([binary,*FLAGS,str(src),'-o',str(exe)])
                identity={'source_sha256':sha(source.encode()),'wrapper_sha256':sha(timed.encode()),'binary_sha256':sha(exe.read_bytes()),
                          'candidate_hashes':{v:sha(c.encode()) for v,c in candidates.items()},'flags':list(FLAGS),'compiler_version':run([binary,'--version']).splitlines()[0]}
                binaries.append((precision,compiler,exe,identity))
        # Compilation/verification is finished before measuring. No overlapping workloads.
        for index in range(protocol['independent_processes'][mode]):
            for precision,compiler,exe,identity in (binaries if index%2==0 else list(reversed(binaries))):
                load=quiet_window(protocol);before=cgroup();start=time.monotonic()
                measurements=json.loads(run([str(exe)]));elapsed=time.monotonic()-start
                for m in measurements:
                    m['comparisons']={v:comparison(m['samples_us']['original'],m['samples_us'][v]) for v in ROW_VARIANTS}
                    m['N1_vs_N4']=comparison(m['samples_us']['N1'],m['samples_us']['N4'])
                report['runs'].append({'run_index':index,'compiler':compiler,'scalar_type':precision,**identity,
                    'load_control':load,'cgroup_before':before,'cgroup_after':cgroup(),'elapsed_seconds':elapsed,'measurements':measurements})
    if mode=='repeat':
        report['selections']=[]
        for index in range(protocol['independent_processes'][mode]):
            performance=[]
            for run in report['runs']:
                if run['run_index']!=index: continue
                for m in run['measurements']:
                    for v in ROW_VARIANTS:
                        performance.append({'compiler':run['compiler'],'variant':v,**{k:m[k] for k in ('rows','n','lda','start')},
                                            'valid':True,'original_samples_us':m['samples_us']['original'],'optimized_samples_us':m['samples_us'][v]})
            report['selections'].append(select_row_candidate(performance,ROW_VARIANTS))
    if mode=='train':
        report['frozen_rules']=freeze_rules(report,protocol)
        report['source_hashes']={r['scalar_type']:r['source_sha256'] for r in report['runs']}
    if mode=='holdout':
        report['training_sha256']=frozen['_file_sha256'];report['frozen_rules']=frozen['frozen_rules'];report['holdout_decisions']={}
        for precision,rule in frozen['frozen_rules'].items():
            runs=[r for r in report['runs'] if r['scalar_type']==precision]
            inside=[m for r in runs for m in r['measurements'] if rule and in_rule(m,rule)]
            report['holdout_decisions'][precision]={'rule':rule,'in_domain_measurements':len(inside),
                'confirmed':bool(inside) and all(r['load_control']['valid'] for r in runs) and all(m['comparisons'][rule['variant']]['status']=='confirmed_gain' for m in inside),
                'status_counts':dict(Counter(m['comparisons'][rule['variant']]['status'] for m in inside)) if rule else {},
                'outside_domain_policy':'original','retuned':False,'unmeasured_inputs_proven':False}
    report['success']=True
    return report

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--mode',choices=('repeat','train','holdout'),required=True);p.add_argument('--training')
    args=p.parse_args();frozen=read_json(args.training) if args.training else None
    if args.mode=='holdout' and frozen is None: p.error('frozen training artifact required')
    if frozen is not None: frozen['_file_sha256']=sha(Path(args.training).read_bytes())
    print(json.dumps(campaign(args.mode,frozen),ensure_ascii=True,indent=2))
