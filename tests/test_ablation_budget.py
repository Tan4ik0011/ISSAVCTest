"""Protect the shared request ceiling during crashes and paired controls."""
import importlib
import pytest

controller=importlib.import_module('work.tsvc151-20261011.ablation')


def histories(primary_count,arm_counts,carried=0):
    primary={'session_id':'search','carried_requests':carried}
    arms=[{'session_id':f'arm-{i}','max_attempts':4} for i in range(len(arm_counts))]
    documents={'search':{'attempts':[{}]*primary_count}}
    documents.update({arm['session_id']:{'attempts':[{'status':'interrupted','raw_response':None}]*used} for arm,used in zip(arms,arm_counts)})
    return primary,arms,documents


def test_failed_and_interrupted_reservations_count_toward_lifetime_limit():
    p,arms,docs=histories(2,[4,4,4,3],carried=2)
    assert controller.spent_requests(p,arms,docs)==19
    assert controller.require_request_budget(p,arms[-1],arms,docs)==19
    docs[arms[-1]['session_id']]['attempts'].append({'status':'invalid_response'})
    with pytest.raises(ValueError,match='exhausted'):
        controller.require_request_budget(p,arms[-1],arms,docs)


def test_an_arm_cannot_spend_another_arms_unused_allocation():
    p,arms,docs=histories(1,[4,0,0,0])
    with pytest.raises(ValueError,match='exhausted'):
        controller.require_request_budget(p,arms[0],arms,docs)


def test_global_budget_blocks_request_even_if_this_arm_has_capacity():
    p,arms,docs=histories(6,[4,4,4,2])
    with pytest.raises(ValueError,match='exhausted'):
        controller.require_request_budget(p,arms[-1],arms,docs)


def test_missing_or_duplicate_session_history_cannot_silently_reduce_count():
    p,arms,docs=histories(1,[1])
    with pytest.raises(ValueError,match='twice'):
        controller.spent_requests(p,arms+arms,docs)
    del docs['search']
    with pytest.raises(ValueError,match='Missing'):
        controller.spent_requests(p,arms,docs)


def test_native_evidence_is_required_to_finish_an_arm():
    assert not controller.eligible({'attempts':[{'status':'awaiting_review'}]})
    assert controller.eligible({'attempts':[{'feedback':{'simd_transformation_decision':{'eligible':True}}}]})
