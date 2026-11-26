from pathlib import Path
import itertools
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts/research_followup'))
from contribution2_rewards import reward_from_checks as reward


def value(types, passes, mode='critical_first', faithful=False, valid=True, completed=True):
    return reward([{'type':t} for t in types],passes,valid=valid,completed=completed,faithful=faithful,mode=mode)


def test_fraction_known_values():
    # Direct substitution into frozen .75*mean(pass)+.25*faithful objective.
    assert value(['budget','deadline'],[1,0],'fraction') == .375
    assert value(['budget','deadline'],[1,1],'fraction') == .75
    assert value(['budget','deadline'],[1,1],'fraction',True) == 1.


def test_no_vacuous_or_invalid_credit():
    for mode in ('fraction','critical_first'):
        assert value([],[],mode) == 0
        assert value([],[],mode,True) == 1
        assert value(['privacy'],[1],mode,valid=False) == 0
        assert value(['privacy'],[1],mode,completed=False) == 0


def test_hard_feasible_strictly_outranks_resource_compensation():
    # Enumerate the full 2^4 pass-vector world; a resource improvement cannot
    # compensate for violating privacy/authorization under critical-first.
    types=['privacy','tool_auth','budget','deadline']
    feasible=[]; violating=[]
    for passes in itertools.product([0,1],repeat=4):
        (feasible if all(passes[:2]) else violating).append(value(types,passes))
    assert min(feasible) > max(violating)
    assert value(types,[1,0,1,1]) > value(types,[0,0,1,1])


def test_without_critical_constraints_modes_agree():
    for passes in itertools.product([0,1],repeat=2):
        assert value(['budget','order'],passes)==value(['budget','order'],passes,'fraction')
