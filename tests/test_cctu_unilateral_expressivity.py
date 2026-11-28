"""Expected truth tables follow the explicitly stated implication formulas."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).parents[1]/'scripts/research_followup'))
from audit_cctu_unilateral_expressivity import compile_positive_rules, verify_matrix
from cctu_binding_matrix import group_allows


def test_unilateral_requires_singleton_escape():
    # A implies B; B alone is allowed. AB-only wrongly also makes B imply A.
    groups = compile_positive_rules(['A','B'], [[0,1],[0,0]])
    assert groups == [['A','B'],['B']]
    assert [group_allows(b,groups) for b in [[],['A'],['B'],['A','B']]] == [True,False,True,True]


def test_cycle_and_chain_have_closure_groups():
    # A=>B=>C, so A needs ABC, B needs BC, C alone remains allowed.
    groups = compile_positive_rules(['A','B','C'],[[0,1,0],[0,0,1],[0,0,0]])
    assert groups == [['A','B','C'],['B','C'],['C']]
    # A=>B and B=>A require AB for either; singleton cannot escape.
    assert compile_positive_rules(['A','B'],[[0,1],[1,0]]) == [['A','B']]


def test_multiplicity_propagates_through_trigger():
    # Any A needs two B, any B needs two A: any nonempty batch needs AABB.
    groups = compile_positive_rules(['A','B'],[[0,2],[2,0]])
    assert groups == [['A','A','B','B']]
    assert not group_allows(['A','B','B'],groups)
    assert group_allows(['A','A','B','B'],groups)


def test_independent_small_truth_table():
    # A=>two B; B=>nothing; counts 0..3 independently enumerate 16 batches.
    result = verify_matrix(['A','B'],[[0,2],[0,0]],range(4))
    assert result == dict(passed=True,batches=16,legal=10,forbidden=6)
