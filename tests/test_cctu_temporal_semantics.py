"""Hand-derived event traces and an independent exhaustive small oracle."""
import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).parents[1]/'scripts/research_followup'))
from cctu_temporal_semantics import solve,validate_trace,brute_small


def test_symmetric_parallel_blocks_first_call_even_with_repetitions():
    # If every A call contains B, the first B cannot have an earlier A.
    assert solve([['a','b']],[['a','b']],{},['b'])['status']=='unsat_fragment'
    assert validate_trace([['a'],['a','b']],[['a','b']],[['a','b']],{},['b'])


def test_disjunctive_parallel_can_enable_repeated_support():
    # A+C is allowed first; later A+B satisfies B's earlier-A prerequisite.
    x=solve([['a','b']],[['a','b'],['a','c']],{},['b'])
    assert x['status']=='sat_fragment'
    assert not validate_trace([['a','c'],['a','b']],[['a','b']],[['a','b'],['a','c']],{},['b'])
    assert solve([['a','b']],[['a','b'],['a','c']],{'a':1},['b'])['status']=='unsat_fragment'


def test_same_tool_twice_is_multiset_not_self_edge():
    assert solve([],[['a','a']],{'a':2},['a'])['trace']==[['a','a']]
    assert solve([],[['a','a']],{'a':1},['a'])['status']=='unsat_fragment'


def test_vacuous_execution_and_prior_round_snapshot():
    assert solve([['a','b']],[['a','b']],{},[])['status']=='sat_fragment'
    assert validate_trace([['a','b']],[['a','b']],[],{},['b'])
    assert not validate_trace([['a'],['b']],[['a','b']],[],{},['b'])


@pytest.mark.parametrize('order',[[],[['a','b']],[['b','a']],[['a','b'],['b','a']]])
@pytest.mark.parametrize('parallel',[[],[['a','b']],[['a','a']]])
@pytest.mark.parametrize('caps',[{}, {'a':1,'b':1}])
def test_small_exhaustive_oracle(order,parallel,caps):
    # For two tools in this fragment, any satisfying first-occurrence trace
    # has <=2 useful rounds; enumerate 3 to independently verify the solver.
    assert (solve(order,parallel,caps,['b'])['status']=='sat_fragment')==brute_small(order,parallel,caps,['b'],3)
