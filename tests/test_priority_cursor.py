import importlib

advance=importlib.import_module('work.tsvc151-20261011.search_workflow').advance_cursor


def test_priority_repeats_are_bounded_then_visit_every_other_case():
    schedule={'priority_cases':['a','b'],'passes_before_general':3}
    cursor={'round':2,'case_index':0,'starting_attempts':99};order=[]
    for _ in range(8):
        order.append(cursor['case_index']);advance(cursor,4,schedule)
        assert cursor['starting_attempts'] is None
    assert order==[0,1,0,1,0,1,2,3]
    assert cursor['round']==3 and cursor['case_index']==0


def test_next_full_round_does_not_restart_the_priority_budget():
    schedule={'priority_cases':['a','b'],'passes_before_general':3,'completed_priority_passes':3}
    cursor={'round':3,'case_index':0};order=[]
    for _ in range(4):order.append(cursor['case_index']);advance(cursor,4,schedule)
    assert order==[0,1,2,3] and cursor['round']==4


def test_legacy_or_empty_priority_keeps_the_full_order():
    for schedule in (None,{}, {'priority_cases':[],'passes_before_general':3}):
        cursor={'round':2,'case_index':0};order=[]
        for _ in range(4):order.append(cursor['case_index']);advance(cursor,4,schedule)
        assert order==[0,1,2,3] and cursor['round']==3
