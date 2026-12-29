"""Run 50 unchanged programs and checked discovery in the networkless runner.

Original program execution is not numerical verification of a replacement.
No target-specific source repairs, release hash match or positive-result filter.
"""
import argparse,hashlib,json,os,shutil,sys,tempfile
from pathlib import Path
from Backend.checked_gramschmidt import ROOT,GSContext,inspect_gramschmidt
from Backend.checked_projection_region import analyze_projection_region
from Backend.checked_typed_projection import analyze_typed_projection,discover_typed_plan,build_typed_candidate
from Backend.checked_leading_vectors import discover_leading_vectors_plans
from Backend.checked_fixed_element import discover_fixed_element_plans
from Backend.benchmarker import BenchmarkEngine,BenchmarkError

DATA=ROOT/'eval/learner_numeric_corpus'
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def validate():
    manifest=json.loads((DATA/'manifest.json').read_text());freeze=json.loads((DATA/'rule-freeze.json').read_text())
    for path,digest in freeze['files'].items():
        if sha(ROOT/path)!=digest:raise ValueError('frozen rule/driver changed: '+path)
    if sha(DATA/'snapshots.json')!=manifest['snapshots_sha256']:raise ValueError('snapshot metadata changed')
    for rec in manifest['records']:
        if sha(DATA/rec['path'])!=rec['sha256'] or sha(DATA/rec['stdin'])!=rec['stdin_sha256']:raise ValueError('source/input changed: '+rec['id'])
        for asset in rec['assets']:
            if sha(DATA/asset['path'])!=asset['sha256']:raise ValueError('source sample changed')
    return manifest,freeze

def discovery(source):
    result={}
    for label,fn in (('typed_v2',analyze_typed_projection),('region_v1_hardened',analyze_projection_region)):
        rows=[]
        for dtype in ('double','float'):
            ctx=GSContext(dtype,32,33,0)
            try:
                b=fn(source,ctx);rows.append({'type':dtype,'legal':True,'function':b.function.spelling})
            except ValueError as exc:rows.append({'type':dtype,'legal':False,'reason_code':getattr(exc,'code','unsupported'),'reason':str(exc)})
        result[label]={'legal':any(r['legal'] for r in rows),'contexts':rows}
    result['gramschmidt']={'legal':False,'contexts':[]}
    for dtype in ('double','float'):
        r=inspect_gramschmidt(source,GSContext(dtype,32,33,0));result['gramschmidt']['contexts'].append({'type':dtype,**r});result['gramschmidt']['legal'] |= r['legal']
    for label,fn in (('leading_vectors',discover_leading_vectors_plans),('fixed_element',discover_fixed_element_plans)):
        try:
            plans=fn(source);result[label]={'legal':bool(plans),'plan_count':len(plans)}
        except ValueError as exc:result[label]={'legal':False,'reason_code':getattr(exc,'code','unsupported'),'reason':str(exc)}
    return result

def main():
    if not Path('/.dockerenv').exists():raise RuntimeError('isolated runner required')
    parser=argparse.ArgumentParser();parser.add_argument('--output',default='/results');parser.add_argument('--resume',action='store_true');args=parser.parse_args()
    out=Path(args.output);out.mkdir(exist_ok=True);manifest,freeze=validate();engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002);records=[]
    with tempfile.TemporaryDirectory(prefix='isac-learner-') as directory:
        root=Path(directory);os.chown(root,10002,10002)
        # Trusted launcher redirects a supplied input file then execs only the
        # compiled owned-path binary. Source main and algorithms remain intact.
        launcher=root/'input_launcher.c';launcher.write_text('#include <unistd.h>\n#include <fcntl.h>\nint main(int argc,char**argv){if(argc!=2)return 125;int f=open("stdin.txt",O_RDONLY);if(f<0||dup2(f,0)<0)return 124;close(f);char*a[]={argv[1],0};execv(argv[1],a);return 123;}\n')
        launched=engine._run_process(['gcc',str(launcher),'-o',str(root/'input_launcher')],cwd=root,timeout=30,memory_limit=1024*1024*1024,cpu_limit=30)
        if launched.returncode:raise RuntimeError('trusted input launcher failed: '+launched.stderr[-2000:])
        for rec in manifest['records']:
            dest=out/(rec['id']+'.json')
            if args.resume and dest.exists():
                record=json.loads(dest.read_text())
                if record['manifest_sha256']!=sha(DATA/'manifest.json') or record['freeze_sha256']!=sha(DATA/'rule-freeze.json'):raise ValueError('stale checkpoint')
                records.append(record);continue
            raw=(DATA/rec['path']).read_bytes();source=raw.decode('utf-8-sig');cwd=root/rec['id'];cwd.mkdir();os.chown(cwd,10002,10002)
            (cwd/'stdin.txt').write_bytes((DATA/rec['stdin']).read_bytes())
            for asset in rec['assets']:
                target=(cwd/asset['deploy_name']).resolve()
                if not target.is_relative_to(cwd):raise ValueError('sample deploy path')
                target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes((DATA/asset['path']).read_bytes())
            suffix='.c' if rec['language']=='C' else '.cpp';compile_source=cwd/('original'+suffix);includes=[]
            if rec['repo']=='chrundle/gram-schmidt':
                nested=cwd/'src';nested.mkdir();os.chown(nested,10002,10002);compile_source=nested/'gramSchmidt.cpp'
                (cwd/'linearalgebra.h').write_bytes((DATA/'upstream/chrundle/gram-schmidt/linearalgebra.h').read_bytes())
            if rec['repo'].startswith('twomathematicians-code/'):
                includes=[str(DATA/'upstream/twomathematicians-code/ccp_numerical_methods/include')]
            compile_source.write_bytes(raw)
            inventory_cmd=['python','-m','eval.learner_ast_inventory',str(compile_source)]
            for inc in includes:inventory_cmd+=['--include',inc]
            try:
                native=engine._run_process(inventory_cmd,cwd=ROOT,timeout=30,memory_limit=1536*1024*1024,cpu_limit=30)
                inventory=json.loads(native.stdout) if not native.returncode else {'parse_success':False,'error':native.stderr[-3000:]}
            except (BenchmarkError,ValueError) as exc:inventory={'parse_success':False,'error':str(exc)}
            record={**rec,'manifest_sha256':sha(DATA/'manifest.json'),'freeze_sha256':sha(DATA/'rule-freeze.json'),'native_inventory':inventory,'discovery':discovery(source),'original_builds':[],
                    'correctly_replaced':False,'replacement_numeric_cases':0,'confirmed_acceleration':False,'timing_configurations':0,'selected_variant':'original'}
            for compiler_name,compiler in (('GCC','gcc' if suffix=='.c' else 'g++'),('Clang','clang++')):
                for mode in ('optimized','asan_ubsan'):
                    flags=['-O3'] if mode=='optimized' else ['-O1','-g','-fsanitize=address,undefined','-fno-omit-frame-pointer','-fno-sanitize-recover=all','-fno-pie','-no-pie']
                    flags+=['-mavx2','-ffp-contract=off','-x','c' if suffix=='.c' else 'c++','-std=c99' if suffix=='.c' else '-std=c++17']
                    for inc in includes:flags+=['-I',inc]
                    exe=cwd/(compiler_name+'-'+mode);cmd=[compiler,*flags,str(compile_source),'-lm','-o',str(exe)]
                    try:
                        built=engine._run_process(cmd,cwd=cwd,timeout=45,memory_limit=1536*1024*1024,cpu_limit=45)
                        result={'compiler':compiler_name,'mode':mode,'flags':flags,'compiled':built.returncode==0,'compile_returncode':built.returncode,'compile_diagnostics':built.stderr[-5000:]}
                        if not built.returncode:
                            try:
                                ran=engine._run_process([str(root/'input_launcher'),str(exe)],cwd=cwd,timeout=5,memory_limit=None if mode=='asan_ubsan' else 1024*1024*1024,cpu_limit=5)
                                text=ran.stdout;stderr=ran.stderr
                                stem=rec['id']+'.'+compiler_name+'.'+mode
                                (out/(stem+'.stdout.txt')).write_text(text[:1024*1024],encoding='utf-8')
                                (out/(stem+'.stderr.txt')).write_text(stderr[:1024*1024],encoding='utf-8')
                                generated=[]
                                for file in cwd.glob('*.txt'):
                                    if file.name=='stdin.txt' or any(file.name==a['deploy_name'] for a in rec['assets']):continue
                                    data=file.read_bytes();(out/(stem+'.'+file.name)).write_bytes(data[:1024*1024]);generated.append({'name':file.name,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()})
                                result.update({'executed':True,'returncode':ran.returncode,'clean_run':ran.returncode==0,'stdout_sha256':hashlib.sha256(text.encode()).hexdigest(),'stdout_bytes':len(text.encode()),'stdout_export_truncated':len(text)>1024*1024,'stderr_sha256':hashlib.sha256(stderr.encode()).hexdigest(),'generated_outputs':generated})
                            except BenchmarkError as exc:result.update({'executed':True,'clean_run':False,'runtime_error':str(exc)})
                    except BenchmarkError as exc:result={'compiler':compiler_name,'mode':mode,'compiled':False,'compile_error':str(exc)}
                    record['original_builds'].append(result)
            (out/(rec['id']+'.selected'+suffix)).write_bytes(raw)
            record['found_native_loops']=sum(inventory.get('counts',{}).get(k,0) for k in ('FOR_STMT','WHILE_STMT','DO_STMT','CXX_FOR_RANGE_STMT'))>0
            record['legal_any_route']=any(r['legal'] for r in record['discovery'].values())
            record['original_execution_is_replacement_verification']=False
            if record['legal_any_route']:record['selection_reason']='no full-function replacement proof/measurement contract established for this raw main; original retained'
            else:record['selection_reason']='no supported computation region; unchanged original retained'
            dest.write_text(json.dumps(record,indent=2),encoding='utf-8');records.append(record)
            print(json.dumps({'stage':'learner_complete','id':rec['id'],'native_loops':record['found_native_loops'],'legal':record['legal_any_route'],'clean_runs':sum(r.get('clean_run',False) for r in record['original_builds'])}),file=sys.stderr,flush=True)
    validate();summary={'records':records,'source_count':len(records),'rule_unchanged_during_assessment':True,'source_edits':0}
    (out/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8');print(json.dumps({'sources':len(records),'native_loops':sum(r['found_native_loops'] for r in records),'legal_any_route':sum(r['legal_any_route'] for r in records),'source_edits':0}))
if __name__=='__main__':main()
