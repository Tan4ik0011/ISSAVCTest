"""Diagnostic second pass on unchanged native translation units.

Uses the frozen recognizers without approving the broader compile context.
This driver was added after the first-pass assessment; it cannot create plans
or authorize replacement, and its findings are reported separately.
"""
import argparse,json,hashlib,os,sys,tempfile
from pathlib import Path
import clang.cindex as c
from Backend.analyzer import setup_clang
from Backend.gramschmidt_ast import K,walk,Recognizer
from Backend.checked_projection_region import RegionRecognizer
from Backend.checked_typed_projection import TypedRecognizer
from Backend.checked_gramschmidt import GSContext,ROOT
from Backend.benchmarker import BenchmarkEngine,BenchmarkError
DATA=ROOT/'eval/learner_numeric_corpus'
def native(path,includes):
    setup_clang();raw=path.read_bytes();source=raw.decode('utf-8-sig');cpp=path.suffix=='.cpp'
    flags=['-x','c++' if cpp else 'c','-std=c++17' if cpp else '-std=c99']
    if cpp:flags+=['-I/usr/include/c++/12','-I/usr/include/x86_64-linux-gnu/c++/12']
    for inc in includes:flags+=['-I',inc]
    tu=c.Index.create().parse(str(path),args=flags);errors=[str(d) for d in tu.diagnostics if d.severity>=c.Diagnostic.Error]
    functions=[]
    def visit(node):
        # Clang receives our absolute source path; comparing that spelling
        # avoids repeated filesystem resolution across a Windows bind mount.
        if node.kind!=K.TRANSLATION_UNIT and (not node.location.file or node.location.file.name!=str(path)):return
        if node.kind in (K.FUNCTION_DECL,K.CXX_METHOD,K.FUNCTION_TEMPLATE) and node.is_definition():functions.append(node)
        for child in node.get_children():visit(child)
    visit(tu.cursor);findings=[]
    for fn in functions:
        ns=list(walk(fn));loops=sum(n.kind in (K.FOR_STMT,K.WHILE_STMT,K.DO_STMT,K.CXX_FOR_RANGE_STMT) for n in ns)
        if not loops:continue
        record={'function':fn.spelling,'line':fn.location.line,'loops':loops,
            'calls':sorted({n.spelling or '<operator>' for n in ns if n.kind==K.CALL_EXPR}),
            'parameter_types':[p.type.spelling for p in fn.get_arguments()],
            'return_type':fn.result_type.spelling,'rule_diagnostics':[]}
        for rule,klass,method in [('typed_v2',TypedRecognizer,'analyze_region'),('region_v1',RegionRecognizer,'analyze_region'),('gramschmidt',Recognizer,'analyze')]:
            if sum(n.kind==K.FOR_STMT for n in ns)<(6 if rule=='gramschmidt' else 3):
                record['rule_diagnostics'].append({'rule':rule,'code':'loop_structure','reason':'insufficient explicit for-loop structure for this bounded class'});continue
            for dtype in ('double','float'):
                try:
                    binding=getattr(klass(fn,source.encode(),GSContext(dtype)),method)()
                    record['rule_diagnostics'].append({'rule':rule,'type':dtype,'function_structure_matches':True,
                        'compile_context_approved':False,'code':'unapproved_compile_context'})
                except ValueError as exc:record['rule_diagnostics'].append({'rule':rule,'type':dtype,'code':getattr(exc,'code','unsupported'),'reason':str(exc)})
        findings.append(record)
    return {'parse_success':not errors,'errors':errors[:3],'functions':findings,'diagnostic_only':True,'replacement_authorized':False}
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--source');parser.add_argument('--include',action='append',default=[]);parser.add_argument('--output',default='/results');args=parser.parse_args()
    if args.source:print(json.dumps(native(Path(args.source),args.include)));return
    if not Path('/.dockerenv').exists():raise RuntimeError('isolated runner required')
    freeze=json.loads((DATA/'rule-freeze.json').read_text())
    for path,digest in freeze['files'].items():
        if hashlib.sha256((ROOT/path).read_bytes()).hexdigest()!=digest:raise ValueError('frozen rule changed')
    manifest=json.loads((DATA/'manifest.json').read_text());records=[];engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002)
    with tempfile.TemporaryDirectory(prefix='isac-native-diagnostic-') as directory:
        cwd=Path(directory);os.chown(cwd,10002,10002)
        for rec in manifest['records']:
            print(json.dumps({'stage':'structural_diagnostic','id':rec['id']}),file=sys.stderr,flush=True)
            source=DATA/rec['path'];includes=[]
            if rec['repo']=='chrundle/gram-schmidt':
                nested=cwd/'src';nested.mkdir(exist_ok=True);os.chown(nested,10002,10002)
                (cwd/'linearalgebra.h').write_bytes((source.parent/'linearalgebra.h').read_bytes())
                raw=source.read_bytes();source=nested/'gramSchmidt.cpp';source.write_bytes(raw)
            if rec['repo'].startswith('twomathematicians-code/'):includes=[str(DATA/'upstream/twomathematicians-code/ccp_numerical_methods/include')]
            command=['python','-m','eval.learner_structural_inventory','--source',str(source)]
            for inc in includes:command+=['--include',inc]
            try:
                r=engine._run_process(command,cwd=ROOT,timeout=90,cpu_limit=60,memory_limit=1536*1024*1024)
                diagnostic=json.loads(r.stdout) if not r.returncode else {'parse_success':False,'diagnostic_error':r.stderr[-4000:],'returncode':r.returncode,'functions':[]}
            except BenchmarkError as exc:diagnostic={'parse_success':False,'diagnostic_error':str(exc),'functions':[]}
            records.append({'id':rec['id'],'source_sha256':rec['sha256'],**diagnostic})
    result={'added_after_first_pass_assessment':True,'rule_changed':False,'diagnostic_only':True,'records':records}
    Path(args.output,'structural-diagnostics.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({'diagnostic_sources':len(records),'replacement_authorized':False}))
if __name__=='__main__':main()
