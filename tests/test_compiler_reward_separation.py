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
