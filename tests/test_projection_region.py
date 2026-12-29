from dataclasses import asdict,replace
import pytest
from Backend.checked_gramschmidt import GSContext
from Backend.checked_projection_region import analyze_projection_region,discover_projection_plan,build_projection_candidate,parse_projection_plan
from Backend.projection_ir import generate_region
from Backend.checked_transformations import PlanRejected
from eval.projection_region_development import BARE,EMBEDDED

@pytest.mark.parametrize('dtype',['double','float'])
@pytest.mark.parametrize('source',[BARE,EMBEDDED])
def test_whole_context_is_kept_and_ir_has_no_clang_nodes(dtype,source):
    ctx=GSContext(dtype,32,33,1);b=analyze_projection_region(source,ctx)
    assert b.ir.operations==('scalar_product','coefficient_store','dependent_array_update')
    assert b.ir.summation_order=='ascending_rows_source_order'
    assert b.ir.coefficient_live_out=='coefficient' and b.ir.ordered_coefficient_consumer=='total'
    p=discover_projection_plan(source,ctx);out=build_projection_candidate(source,p,ctx)
    fallback=source.encode()[p.start_offset:p.end_offset].decode()
    assert fallback in out
    assert 'audit[0]=total;' in out and 'audit[1]=coefficient;' in out
    assert '_mm256_' in generate_region(b.ir,fallback)
    import json
    json.dumps(asdict(b.ir))
    if source==EMBEDDED:
        assert b.ir.matrix.base_parameter=='matrix' and b.ir.matrix.binding=='sub'
        assert b.pointer_bindings and 'coefficients' in b.after_reads and 'audit' in b.after_writes
        assert 'audit[2]=marker*marker;' in out

@pytest.mark.parametrize('before,after',[
    ('coefficient+=matrix[sample*pitch+column]*direction[sample];','coefficient+=matrix[sample*pitch+column+1]*direction[sample];'),
    ('audit[0]=total;','if(columns>0) audit[0]=total;'),
    ('audit[0]=total;','unknown(total); audit[0]=total;'),
    ('total+=coefficient;','total+=matrix[column];'),
    ('matrix[sample*pitch+column]-=direction[sample]*coefficient;','matrix[sample*pitch+column]-=direction[sample]*total;'),
    ('coefficients[column]=coefficient;','coefficients[column]=coefficient; rows--;'),
    ('audit[0]=total;','return; audit[0]=total;'),
    ('total+=coefficient;','if(columns) return; total+=coefficient;'),
])
def test_unknown_effects_dependencies_and_exits_refuse(before,after):
    source=BARE.replace(before,after)
    if 'unknown(' in source:source='void unknown(double);\n'+source
    with pytest.raises(ValueError):discover_projection_plan(source)

def test_identity_covers_ir_source_and_context_and_no_plan_code():
    p=discover_projection_plan(EMBEDDED)
    with pytest.raises(PlanRejected):parse_projection_plan({**asdict(p),'code':'execute()'})
    with pytest.raises(PlanRejected):build_projection_candidate(EMBEDDED,replace(p,ir_sha256='0'*64))
    with pytest.raises(PlanRejected):build_projection_candidate(EMBEDDED+'\n',p)
    with pytest.raises(PlanRejected):build_projection_candidate(EMBEDDED,p,GSContext('float'))

def test_address_of_submatrix_is_a_proven_view_and_bad_initialization_refuses():
    source=EMBEDDED.replace('matrix+row_origin*pitch+column_origin','&matrix[row_origin*pitch+column_origin]')
    b=analyze_projection_region(source)
    assert b.ir.matrix.base_parameter=='matrix'
    with pytest.raises(PlanRejected,match='uninitialized'):analyze_projection_region(BARE.replace('total=marker','total=total'))

def test_strided_vector_and_equivalent_indices_use_same_abstract_operations():
    source=EMBEDDED.replace('shared[sample]','shared[pitch*sample]').replace('sub[sample*pitch+column]','sub[column+pitch*sample+0]')
    b=analyze_projection_region(source)
    assert b.ir.vector.row_stride==b.ir.matrix.row_stride
    assert b.ir.operations==analyze_projection_region(EMBEDDED).ir.operations

def test_selection_requires_complete_whole_function_proofs_and_every_series():
    from Backend.projection_region_runner import select_region_contexts,CASES
    protocol={'scalar_types':['double','float'],'verification':{'padding':[0,1,3]},'benchmarks':[[256,192,3]],'runs':3}
    report={'success':True,'validation_passed':True,'mutation_controls':16,
        'verification':[{'context':asdict(GSContext(t,32,33,p)),'compiler':c,'mode':mode,'verified':True,'cases':CASES,'fast_cases':0 if mode=='forced_fallback' else 1,'fallback_cases':1}
            for t in protocol['scalar_types'] for p in (0,1,3) for c in ('GCC','Clang') for mode in ('optimized','asan_ubsan','forced_fallback')],
        'measurements':[{**asdict(GSContext(t,256,192,3)),'compiler':c,'run_index':i,'profile':p,'scope':s,'load_control':{'valid':True},'comparison':{'status':'confirmed_gain'}}
            for t in protocol['scalar_types'] for c in ('GCC','Clang') for i in range(3) for p in (0,1) for s in ('whole_function','allocation_init_function_free')]}
    assert all(s['selected_variant']=='columns_avx2' for s in select_region_contexts(report,protocol))
    report['measurements'][0]['comparison']['status']='unstable'
    assert select_region_contexts(report,protocol)[0]['selected_variant']=='original'
    report['verification'].pop()
    assert all(s['selected_variant']=='original' for s in select_region_contexts(report,protocol))
