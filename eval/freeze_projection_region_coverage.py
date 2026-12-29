"""Freeze a population before assessing held-out region implementations."""
from pathlib import Path
import hashlib,json,datetime
from eval.projection_region_development import BARE,EMBEDDED
ROOT=Path(__file__).resolve().parents[1];DATA=ROOT/'eval/projection_region_coverage'
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def main():
    if (DATA/'manifest.json').exists():raise RuntimeError('population already frozen')
    freeze=json.loads((DATA/'rule-freeze.json').read_text())
    for p,h in freeze['files'].items():
        if sha(ROOT/p)!=h:raise ValueError('rule changed before population freeze')
    records=[]
    def add(name,source,category,origin,expected=True):
        path=DATA/(name+'.c');path.write_text(source,encoding='utf-8',newline='\n')
        records.append({'id':name,'path':path.relative_to(ROOT).as_posix(),'sha256':sha(path),'category':category,'origin':origin,'expected_new_region':expected,'held_out':False})
    add('bare',BARE,'own_development_implementation','own full projection implementation used during development')
    add('context',EMBEDDED,'artificial_variation','bare implementation with before/after code, pointer views, local bounds, coefficient live-out')
    add('address',EMBEDDED.replace('matrix+row_origin*pitch+column_origin','&matrix[row_origin*pitch+column_origin]'),'artificial_variation','same implementation with address-of pointer view')
    add('strided',EMBEDDED.replace('shared[sample]','shared[pitch*sample]'),'manual_adaptation','same projection implementation adapted to a strided vector')
    for name in ('independent_local','independent_liveout'):
        path=DATA/(name+'.c');records.append({'id':name,'path':path.relative_to(ROOT).as_posix(),'sha256':sha(path),'category':'independent_synthetic',
            'origin':'own full implementation after rule freeze; same author, not externally authored or blinded','expected_new_region':True,'held_out':True})
    for name,before,after in [
        ('reject_condition','audit[0]=total;','if(columns>0) audit[0]=total;'),
        ('reject_call','audit[0]=total;','unknown(total); audit[0]=total;'),
        ('reject_exit','total+=coefficient;','if(columns) break; total+=coefficient;'),
        ('reject_rebound','audit[2]=marker*marker;','sub=matrix; audit[2]=marker*marker;'),
        ('reject_bound_mutation','output[column]=coefficient;','output[column]=coefficient; rows--;'),
        ('reject_context_dependency','total+=coefficient;','total+=sub[column];')]:
        source=EMBEDDED.replace(before,after)
        if name=='reject_call':source='void unknown(double);\n'+source
        add(name,source,'negative_mutation','artificial negative from the development implementation',False)
    for name,path,origin,legacy in [
        ('polybench_original','eval/real_row_corpus/upstream/polybench/linear-algebra/solvers/gramschmidt/gramschmidt.c','PolyBench/C 4.2.1 beta10, unchanged full MGS; preserved existing route',True),
        ('trilinos_original','eval/gramschmidt_coverage/trilinos_original.hpp','Trilinos 17.0.0, unchanged C++ multivector MGS outside new C99 region class',False)]:
        records.append({'id':name,'path':path,'sha256':sha(ROOT/path),'category':'real_original','origin':origin,'expected_new_region':False,'expected_legacy':legacy,'held_out':name=='trilinos_original'})
    protocol=json.loads((ROOT/'eval/gramschmidt_protocol.json').read_text());protocol['benchmarks']=[[256,192,3],[1024,512,1]]
    protocol['verification']['cases_per_build']=14976
    protocol['profiles']=['owned smooth finite matrix/vector, nonzero initial coefficient storage','owned zero matrix, constant vector']
    protocol['scope_note']='whole function includes bindings/context/guard/live-out consumers; allocation scope allocates and initializes appropriately sized four parameter buffers'
    protocol['assessment_version']='projection-regions-v1'
    (DATA/'protocol.json').write_text(json.dumps(protocol,indent=2)+'\n',encoding='utf-8')
    result={'frozen_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'rule_freeze_sha256':sha(DATA/'rule-freeze.json'),'protocol_sha256':sha(DATA/'protocol.json'),'records':records,'rule_changes_after_assessment':[]}
    (DATA/'manifest.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'sources':len(records),'new_region_expected':sum(r['expected_new_region'] for r in records)}))
if __name__=='__main__':main()
