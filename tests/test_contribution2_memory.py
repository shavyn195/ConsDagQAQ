from pathlib import Path
import copy
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts/research_followup'))
sys.path.insert(1,str(ROOT/'src'))
from contribution2_memory import messages_for,state_messages,parse_state


def scenario():
    return dict(row=dict(task_goal='Analyze data',query='latest',catalog=[],task=dict(data_class='aggregate',stages=[],finish=[],optional=[],tools={}),gold=dict(constraints=['HIDDEN_GOLD'])),
        turns=['Workflow A: Analysis. Requirements: [1] Cost at most 100.','Keep all prior requirements.'],
        active_constraints=['HIDDEN_ACTIVE'],oracle_ledger=['HIDDEN_ORACLE'])


def test_public_inputs_are_invariant_to_private_labels():
    s=scenario(); t=copy.deepcopy(s); t['active_constraints']=['DIFFERENT'];t['row']['gold']={'secret':'OTHER'}
    assert state_messages(s,'DRAFT')==state_messages(t,'DRAFT')
    for arm in ('history','predicted_summary','predicted_state_list'):
        a=messages_for(s,arm,'DRAFT','ACTUAL_SUMMARY','ACTUAL_STATE')
        assert a==messages_for(t,arm,'DRAFT','ACTUAL_SUMMARY','ACTUAL_STATE')
        assert 'HIDDEN_' not in str(a)


def test_predictions_are_consumed_without_gold_fallback():
    s=scenario()
    out=str(messages_for(s,'predicted_state_list','DRAFT','SUM','malformed prediction'))
    assert 'malformed prediction' in out and 'DRAFT' in out
    assert 'HIDDEN_' not in out


def test_state_schema_rejects_missing_or_wrong_type():
    assert parse_state('{"requirements":["At most 100."]}')=={'requirements':['At most 100.']}
    assert parse_state('{"requirements":[]}')=={'requirements':[]}
    for raw in ('oops','[]','{}','{"requirements":"x"}','{"requirements":[1]}'):
        assert parse_state(raw) is None
