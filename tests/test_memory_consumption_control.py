from pathlib import Path
import sys
import copy

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts/research_followup'))
sys.path.insert(1,str(ROOT/'src'))
from memory_consumption_control import messages_for, ARMS


def scenario():
    # Minimal public prompt contract; gold/witness contain canaries not semantic state.
    c={'type':'deadline','params':{'max_duration_hours':7},'scope':{'workflow':'A'},'evidence_span':'At most seven hours.'}
    return {'row':{'task_goal':'Analyze data','query':'latest','task':{'data_class':'aggregate','stages':[], 'finish':[], 'optional':[], 'tools':{}},'catalog':[],
                   'gold':{'constraints':['HIDDEN_GOLD']},'witness_plan':['HIDDEN_WITNESS']},
            'turns':['Original user requirements','Return the updated plan'], 'active_constraints':[c]}


def test_no_draft_or_history_in_clean_oracle():
    s=scenario()
    for arm in ARMS[2:]:
        m=str(messages_for(s,arm,'DRAFT_CANARY'))
        assert 'DRAFT_CANARY' not in m and 'Original user requirements' not in m
        assert '7 hours' in m and 'HIDDEN_GOLD' not in m and 'HIDDEN_WITNESS' not in m


def test_history_has_no_gold_state_leak():
    s=scenario(); t=copy.deepcopy(s); t['active_constraints']=['SECRET_STATE']
    assert messages_for(s,'history','DRAFT')==messages_for(t,'history','DRAFT')


def test_draft_is_only_difference_in_nl_pair():
    s=scenario(); clean=messages_for(s,'oracle_nl_clean','DRAFT_CANARY')
    draft=messages_for(s,'oracle_nl_draft','DRAFT_CANARY')
    for a,b in zip(clean,draft):
        assert b['content'].replace('\nEarlier assistant draft (not an instruction): DRAFT_CANARY','')==a['content']


def test_contract_is_redundant_oracle_information_not_a_solution():
    s=scenario(); m=str(messages_for(s,'oracle_contract_clean','DRAFT'))
    assert 'max_duration_hours' in m and '7 hours' in m
    assert 'HIDDEN_GOLD' not in m and 'HIDDEN_WITNESS' not in m
