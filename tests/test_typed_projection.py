from dataclasses import asdict,replace
import json
import pytest
from Backend.checked_typed_projection import analyze_typed_projection,discover_typed_plan,build_typed_candidate
from Backend.checked_gramschmidt import GSContext
from Backend.typed_projection_ir import nodes
from eval.typed_projection_development import FIXTURES,SIMPLE,MIXED

@pytest.mark.parametrize('source',list(FIXTURES.values()))
@pytest.mark.parametrize('dtype',['float','double'])
def test_typed_sequence_and_separate_coefficient_store(source,dtype):
    ctx=GSContext(dtype,32,33,1);b=analyze_typed_projection(source,ctx);ir=b.ir
    json.dumps(asdict(ir))
    assert ir.phase_order==('dot','scale','coefficient_store','update')
    assert [o.phase for o in ir.operations][:2]==['dot_seed','dot']
    assert [o.phase for o in ir.operations][-2:]==['coefficient_store','update']
    assert 'tau' in ir.live_ins and 'seed' in ir.live_ins and 'pitch' in ir.live_ins
    candidate=build_typed_candidate(source,discover_typed_plan(source,ctx),ctx)
    assert source.encode()[b.loop.extent.start.offset:b.loop.extent.end.offset].decode() in candidate
    assert 'audit[0]' in candidate and '_mm256_' in candidate
    assert 'if((rows)>=0' in candidate # zero dot is explicitly eligible

def test_grouping_casts_and_intermediate_values_are_not_flattened():
    ir=analyze_typed_projection(MIXED,GSContext('float')).ir
    scaling=ir.operations[2]
    assert scaling.target.ctype=='double'
    assert any(n.kind=='group' for n in nodes(scaling.expression))
    assert any(n.kind=='cast' and n.conversion=='explicit_C_cast' for o in ir.operations for n in nodes(o.expression))
    assert set(ir.external_scalars)=={'dot','scaled','rounded'}
    assert ir.operations[-2].target.ctype=='float'
    assert 'cvtpd_ps' in build_typed_candidate(MIXED,discover_typed_plan(MIXED,GSContext('float')),GSContext('float'))

@pytest.mark.parametrize('before,after,reason',[
 ('  scaled=(DATA_TYPE)((double)dot*tau);','', 'phase_order'),
 ('  c[j]=scaled;','  c[j]=scaled*tau;', 'coefficient_store'),
 ('  scaled=(DATA_TYPE)((double)dot*tau);\n  c[j]=scaled;','  c[j]=dot;\n  scaled=(DATA_TYPE)((double)dot*tau);','scale_effect'),
 ('  dot=seed;','  dot=dot;', 'loop_carried_scalar'),
 ('  scaled=(DATA_TYPE)((double)dot*tau);','  scaled=(DATA_TYPE)((double)dot+tau);','scale_shape'),
 ('  scaled=(DATA_TYPE)((double)dot*tau);','  scaled=(DATA_TYPE)((double)dot*dot);','scale_shape'),
 ('  scaled=(DATA_TYPE)((double)dot*tau);','  scaled=(DATA_TYPE)(tau/(double)dot);','scale_shape'),
 ('  c[j]=scaled;','  if(rows)c[j]=scaled;','conditional_region'),
 ('  c[j]=scaled;','  c[j]=scaled; break;','control_exit'),
 ('v[i]*c[j]','v[i]*dot','update_coefficient'),
])
def test_other_schedules_and_dependencies_refuse(before,after,reason):
    with pytest.raises(ValueError) as error:analyze_typed_projection(SIMPLE.replace(before,after))
    assert error.value.code==reason

def test_plan_identity_includes_types_operations_grouping_and_store_schedule():
    plan=discover_typed_plan(SIMPLE)
    with pytest.raises(ValueError):build_typed_candidate(SIMPLE,replace(plan,ir_sha256='0'*64))
    with pytest.raises(ValueError):build_typed_candidate(SIMPLE+'\n',plan)
    with pytest.raises(ValueError):build_typed_candidate(SIMPLE,plan,GSContext('float'))

def test_storage_lifetime_is_part_of_independence_not_a_token_variation():
    from eval.reproduce_storage_lifetime_gap import SOURCE
    from Backend.checked_projection_region import discover_projection_plan
    with pytest.raises(ValueError) as error:discover_projection_plan(SOURCE)
    assert error.value.code=='storage_duration'

def test_gramschmidt_norm_may_not_have_persistent_storage():
    from Backend.checked_gramschmidt import REFERENCE,discover_gramschmidt_plan
    source=REFERENCE.read_text().replace('DATA_TYPE nrm;','static DATA_TYPE nrm;')
    with pytest.raises(ValueError) as error:discover_gramschmidt_plan(source)
    assert error.value.code=='storage_duration'

@pytest.mark.parametrize('dtype',['double','float'])
@pytest.mark.parametrize('before,after',[
 ('  dot=seed;','  dot=seed+(DATA_TYPE)j;'),
 ('((double)dot*tau)','((double)dot*(tau+(double)j))'),
])
def test_induction_values_are_not_misclassified_as_invariant_scalars(dtype,before,after):
    with pytest.raises(ValueError) as error:analyze_typed_projection(SIMPLE.replace(before,after),GSContext(dtype))
    assert error.value.code=='induction_value'
    altered=MIXED.replace('  dot=(double)seed;','  static double inner=0;').replace('dot=dot+','inner=inner+').replace('(dot*tau)','(inner*tau)')
    with pytest.raises(ValueError) as error:analyze_typed_projection(altered)
    assert error.value.code=='storage_duration'
