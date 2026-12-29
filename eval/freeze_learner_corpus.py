"""Fix 50 verbatim internet source files and inputs before scoring any rule."""
import datetime,hashlib,json,re
from pathlib import Path
from urllib.parse import quote
ROOT=Path(__file__).resolve().parents[1];DATA=ROOT/'eval/learner_numeric_corpus'
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
NMCP_INPUTS={
 'bisector-method.c':'0 1\n','regula-falsi.c':'0 1\n','secant.c':'0 1\n','newton-raphson.c':'0\n','successive-approximation.c':'0.5\n',
 'curve-fitting-linear.c':'3\n0 1 2\n1 3 5\n','lagrange-interpolation.c':'3\n0 1 2\n1 3 5\n1.5\n',
 'euler.c':'0 1\n0.5\n0.1\n','euler-improved.c':'0 1\n0.5\n5\n','euler-modified.c':'0 1\n0.5\n5\n0.0001\n',
 'runge-kutta-3rd-order.c':'0 1\n0.1\n0.5\n','runge-kutta-4th-order.c':'0 1\n0.1\n0.5\n',
 'trapezoidal.c':'0 1\n12\n','simpsons-one-third.c':'0 1\n12\n'}
def main():
    if (DATA/'manifest.json').exists():raise ValueError('population already frozen')
    snapshots=json.loads((DATA/'snapshots.json').read_text())['snapshots'];records=[];tokens=set();inputs=DATA/'inputs';inputs.mkdir(exist_ok=True)
    for snapshot in snapshots:
        repo=snapshot['repo'];selected=[]
        sources=[f for f in snapshot['files'] if f['upstream_path'].endswith(('.c','.cpp'))]
        if repo.startswith(('TheAdnan-1/','anupamsaikia/')):selected=sources
        elif repo.startswith('sorowar-cse/'):selected=[f for f in sources if not f['upstream_path'].startswith(('L1_01','L1_02'))]
        elif repo.startswith('twomathematicians-code/'):
            selected=[f for f in sources if Path(f['upstream_path']).name.startswith(('05_','06_','07_','08_','18_','19_','20_'))]
        elif repo=='TheAlgorithms/C-Plus-Plus':selected=[f for f in sources if f['upstream_path']=='numerical_methods/gram_schmidt.cpp']
        elif repo=='chrundle/gram-schmidt':selected=sources
        for f in sorted(selected,key=lambda r:r['upstream_path']):
            source=DATA/f['path'];raw=source.read_bytes()
            if sha(source)!=f['sha256']:raise ValueError('snapshot source changed')
            # Remove comments/whitespace solely for exact-copy detection, never to transform source.
            canonical=re.sub(rb'/\*.*?\*/|//[^\r\n]*|\s+',b'',raw,flags=re.S);digest=hashlib.sha256(canonical).hexdigest()
            if digest in tokens:raise ValueError('duplicate normalized source')
            tokens.add(digest);identifier=f'learner_{len(records)+1:02d}';assets=[];text=raw.decode('utf-8-sig')
            name=source.name;stdin='';note='input chosen from source prompts; original source unchanged'
            if repo.startswith('TheAdnan-1/'):
                matches=[p for p in source.parent.iterdir() if p.name.lower()=='input.txt']
                if len(matches)!=1:raise ValueError('one sample input expected')
                sample=matches[0];stdin=sample.read_text();declared=re.findall(r'(?:ifstream\s+\w+|freopen)\s*\(\s*"([^\"]+)"',text)
                deployed=declared[0] if declared else 'input.txt'
                assets=[{'path':sample.relative_to(DATA).as_posix(),'deploy_name':deployed,'sha256':sha(sample)}]
                note='unchanged upstream sample input; deploy file under exact name requested by source'
            elif repo.startswith('anupamsaikia/'):stdin=NMCP_INPUTS[name]
            elif repo.startswith('sorowar-cse/'):
                if name.startswith('L1_05'):stdin='2\n'
                elif name.startswith('L1_06'):stdin='2\n'
                elif name.startswith('L1_07'):stdin='0 3\n'
                elif name.startswith('L1_08'):stdin='5 6\n'
                elif name.startswith('L1_09'):stdin='3\n1 -2 5 10\n5\n'
            elif repo.startswith('twomathematicians-code/'):
                if name.startswith('05_'):stdin='2\n4 1 9\n1 3 7\n'
                elif name.startswith('06_'):stdin='2\n4 1\n1 3\n9 7\n'
                elif name.startswith(('07_','08_')):stdin='2\n4 1\n1 3\n9 7\n1e-8\n100\n'
                elif name.startswith('18_'):stdin='0\n1\n0.5\n0.1\n'
                elif name.startswith('19_'):stdin='2\n4 1\n1 3\n1e-8\n100\n'
                elif name.startswith('20_'):stdin='2\n4 1\n1 3\n100\n1e-8\n'
            elif repo=='chrundle/gram-schmidt':stdin='1\n1\n';note='one fully initialized 1x1 matrix through unchanged upstream main'
            elif repo=='TheAlgorithms/C-Plus-Plus':stdin='2\n2\n3 1\n2 2\n';note='upstream self-tests plus two independent input vectors'
            input_path=inputs/(identifier+'.txt');input_path.write_text(stdin,encoding='utf-8',newline='\n')
            url=(snapshot['homepage']+'/'+snapshot['commit'] if repo.startswith('sorowar-cse/') else snapshot['homepage']+'/blob/'+snapshot['commit']+'/'+quote(f['upstream_path'],safe='/'))
            records.append({'id':identifier,**f,'repo':repo,'commit':snapshot['commit'],'url':url,'language':'C' if name.endswith('.c') else 'C++','category':'external_educational_source','stdin':input_path.relative_to(DATA).as_posix(),'stdin_sha256':sha(input_path),'input_note':note,'assets':assets,'source_edits':[],'build_setup':'source in src/ with provided parent linearalgebra.h' if repo=='chrundle/gram-schmidt' else 'unmodified standalone main; provided include dependencies'})
    if len(records)!=50:raise ValueError('expected exactly 50 sources: '+str(len(records)))
    result={'frozen_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'snapshots_sha256':sha(DATA/'snapshots.json'),'records':records,'policy':'Exactly 50 external C/C++ numerical sources; verbatim bytes, no algorithm/source edits, input/build harness only. Copies and owned tests excluded. Shared repo and algorithm family are reported separately from source count.'}
    (DATA/'manifest.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps({'sources':len(records),'repos':len({r['repo'] for r in records}),'C':sum(r['language']=='C' for r in records)}))
if __name__=='__main__':main()
