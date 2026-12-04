"""Analytical rewards on real frozen rows, not expected outputs copied from a run."""
import copy
import json
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/research_followup'))
from compiler_reward_components import functional_reward, semantic_f1, reward_value
from common import read_rows
from compiler_reward_objective import assign_group
from reward_separation_objective import scale_batch


def test_perfect_empty_duplicate_and_invalid():
    rows = read_rows(ROOT / 'data/processed_v5/train.jsonl')
    row = next(r for r in rows if len(r['gold']['constraints']) == 1)
    gold = copy.deepcopy(row['gold'])
    # One gold item matched once: P=R=1. Duplicating it gives P=1/2,R=1,F1=2/3.
    assert semantic_f1(row, gold) == 1
    duplicate = copy.deepcopy(gold)
    duplicate['constraints'] *= 2
    assert abs(semantic_f1(row, duplicate) - 2/3) < 1e-12
    assert semantic_f1(row, None) == functional_reward(row, None) == 0
    none = next(r for r in rows if r['variant'] == 'none')
    assert semantic_f1(none, none['gold']) == 1
    assert functional_reward(row, gold) == 1
    assert reward_value(row, gold, 'compiler_function_semantics') == 1


def test_function_channel_does_not_read_gold():
    row = read_rows(ROOT / 'data/processed_v5/train.jsonl')[0]
    predicted = copy.deepcopy(row['gold'])
    # The functional channel must be computable without any labels at all.
    public = {k:v for k,v in row.items() if k != 'gold'}
    assert functional_reward(row, predicted) == functional_reward(public, predicted)
    assert semantic_f1(row, dict(query_state='none', constraints=[])) == (0 if row['gold']['constraints'] else 1)


def test_normalization_analytical_and_c_not_gated():
    # F=[0,1,1,1], C=[1,0,1,1]: both means=.75, population std=sqrt(3)/4.
    # Semantic correctness can coexist with functional failure; never gate C on F.
    import math
    items=[dict(signal=dict(functional=f,semantic=c),completion=[1,2]) for f,c in [(0,1),(1,0),(1,1),(1,1)]]
    values=assign_group(items,[],n_constraints=1,mode='sequence',separation='separate')
    d=math.sqrt(3)/4+1e-4
    assert values[0]['constraint_reward']==1
    assert all(abs(v['advantage_pre_whiten']-expected)<1e-12 for v,expected in zip(values,[-.25/d,-.25/d,.25/d,.25/d]))
    for item,value in zip(items,values):item.update(value)
    scale_batch(items,epsilon=1e-4,enabled=True)
    assert abs(sum(r['advantage'] for r in items))<1e-12


def test_hierarchical_functional_priority_and_constraint_tie_break():
    # F varies: the failed functional rollout must remain below the successful
    # rollout even when its constraint score is larger.
    items=[dict(signal=dict(functional=f,semantic=c),completion=[1,2])
           for f,c in [(0,1),(1,0),(1,1),(1,1)]]
    values=assign_group(items,[],n_constraints=1,mode='sequence',separation='hierarchical')
    assert values[0]['advantage_pre_whiten'] < values[1]['advantage_pre_whiten']

    # F tied: constraint quality is the only remaining ordering signal.
    tied=[dict(signal=dict(functional=1,semantic=c),completion=[1,2])
          for c in (0., .2, .8, 1.)]
    values=assign_group(tied,[],n_constraints=1,mode='sequence',separation='hierarchical')
    assert [v['advantage_pre_whiten'] for v in values] == sorted(
        v['advantage_pre_whiten'] for v in values)

    constant=[dict(signal=dict(functional=1,semantic=1),completion=[1,2]) for _ in range(4)]
    values=assign_group(constant,[],n_constraints=1,mode='sequence',separation='hierarchical')
    assert all(abs(v['advantage_pre_whiten']) < 1e-12 for v in values)


def test_auditor_on_perfect_and_malformed_outputs():
    from audit_compiler_reward import record, summarize
    rows = read_rows(ROOT / 'data/processed_v5/train.jsonl')[:3]
    # Ground-truth outputs must score perfectly; this validates the new audit
    # independently of any trained prediction and checks its aggregate counters.
    perfect = summarize([record(r, json.dumps(r['gold'])) for r in rows])
    assert perfect['core_micro_f1'] == perfect['strict_micro_f1'] == 1
    assert perfect['functional'] == perfect['record_exact'] == len(rows)
    assert perfect['safe'] == perfect['faithful'] == perfect['constrained_n']
    assert perfect['none_preserved'] == perfect['none_n']
    invalid = summarize([record(r, 'not JSON') for r in rows])
    assert invalid['malformed'] == len(rows)
    assert invalid['functional'] == invalid['record_exact'] == invalid['safe'] == 0


if __name__ == '__main__':
    test_perfect_empty_duplicate_and_invalid()
    test_function_channel_does_not_read_gold()
    test_normalization_analytical_and_c_not_gated()
    test_auditor_on_perfect_and_malformed_outputs()
    print('PASS 4 compiler reward tests')
