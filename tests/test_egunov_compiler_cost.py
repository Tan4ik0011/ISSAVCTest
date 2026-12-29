from Backend.egunov_compiler_cost import parse_gcc_cost_models, match_cost_to_loop, compare_compiler_costs

SAMPLE = '''Analyzing loop at /tmp/input.c:8
input.c:8: note: vectorization factor = 4
input.c:8: note: Cost model analysis:
  Vector inside of loop cost: 92
  Vector outside cost: 176
  Scalar iteration cost: 68
input.c:8: note: ***** Analysis succeeded with vector mode V4DF
input.c:8: note: ***** Choosing vector mode V4DF
input.c:8: note: vectorization factor = 2
input.c:8: note: Cost model analysis:
  Vector inside of loop cost: 68
  Scalar iteration cost: 68
input.c:8: note: ***** Analysis succeeded with vector mode V2DF
input.c:8: note: ***** Choosing epilogue vector mode V2DF
input.c:8: optimized: loop vectorized using 32 byte vectors
input.c:8: note: LOOP VECTORIZED
'''


def test_chosen_main_cost_not_epilogue_or_rejected_model():
    models = parse_gcc_cost_models(SAMPLE)
    assert len(models) == 1
    assert models[0]["model"]["vector_width"] == 4
    assert models[0]["metrics"]["SPV"] == 68 / 23
    assert models[0]["metrics"]["U"] is None
    assert len(models[0]["epilogue_models"]) == 1
    assert parse_gcc_cost_models(SAMPLE.replace("optimized: loop vectorized using 32 byte vectors", "missed: loop not vectorized").replace("note: LOOP VECTORIZED", "note: rejected")) == []


def test_matching_ambiguous_source_locations_and_missing_costs():
    models = parse_gcc_cost_models(SAMPLE)
    a = {"source":"/tmp/input.c","line":7,"end_line":10,"start":20,"nested":False}
    assert match_cost_to_loop(models,a,[a]) == models[0]
    b = {**a,"start":50}
    assert match_cost_to_loop(models,a,[a,b]) is None
    assert match_cost_to_loop(models,{**a,"source":"/tmp/other.c"},[a]) is None
    assert compare_compiler_costs(None,models[0])["decision"] == "insufficient_metric_evidence"
    assert compare_compiler_costs(models[0],models[0])["GS"] == 1
