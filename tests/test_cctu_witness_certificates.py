"""Hand-derived examples for independent feasibility certificates."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parents[1]/'scripts/research_followup'))
from supplement_cctu_witnesses import construct_without_parallel, conflict_certificates
from cctu_temporal_semantics import validate_trace


def test_topological_layer_uses_earlier_turn():
    # A before B before C requires three distinct rounds, one call each suffices.
    trace = construct_without_parallel([['a','b','c']], {'a':1,'b':1,'c':1}, ['c'])
    assert trace == [['a'],['b'],['c']]
    assert not validate_trace(trace,[['a','b','c']],[],{'a':1,'b':1,'c':1},['c'])


def test_constructor_does_not_call_forbidden_tools_or_claim_cycles_solved():
    # A<=0 forbids required A; A<B and B<A admit no first call.
    assert construct_without_parallel([],{'a':0},['a']) is None
    assert construct_without_parallel([['a','b'],['b','a']],{},['b']) is None


def test_first_occurrence_certificate_and_descendant():
    # A requires same-turn B, B requires an earlier A, C requires earlier B.
    cs = conflict_certificates([['a','b'],['b','c']],[['a','b']])
    assert cs[0]['blocked_by_certificate'] == ['a','b','c']


def test_alternative_group_invalidates_this_certificate():
    # A+C can legally occur first, then A+B; an A+B-only certificate is unsound.
    assert conflict_certificates([['a','b']],[['a','b'],['a','c']]) == []
