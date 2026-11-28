"""Analytical truths below follow explicit quantified clauses, not model output."""
from itertools import product
from pathlib import Path
import sys
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/research_followup'))
from cctu_binding_matrix import compile_value, symbolic_allows, group_allows, parse, controlled_cases
from audit_cctu_binding_matrix import allows, score
from cctu_binding_matrix import ROOT, read_rows, make_tasks


def test_scope_conjunction_and_exceptions():
    # For all except C <= 2, plus A <= 1, A=1 B=2 and C remains unbounded.
    v = {'rules': [{'scope': 'except', 'tools': ['C'], 'limit': 2}, {'scope': 'only', 'tools': ['A'], 'limit': 1}]}
    assert compile_value(v, 'caps_rules', ['A', 'B', 'C']) == {'A': 1, 'B': 2}
    for counts in product(range(4), repeat=3):
        batch = [n for n, k in zip(['A', 'B', 'C'], counts) for _ in range(k)]
        expected = counts[0] <= 1 and counts[1] <= 2
        assert symbolic_allows(batch, v, 'caps_rules', ['A', 'B', 'C']) == expected
        assert allows(batch, compile_value(v, 'caps_rules', ['A', 'B', 'C']), 'caps') == expected


def test_at_least_and_multiplicity():
    # Source: any two of A,B,C; singletons fail, pairs/triple pass.
    v = {'rules': [{'members': ['A', 'B', 'C'], 'minimum': 2}]}
    groups = compile_value(v, 'parallel_rules', ['A', 'B', 'C'])
    assert groups == [['A', 'B'], ['A', 'C'], ['B', 'C']]
    for counts in product(range(3), repeat=3):
        batch = [n for n, k in zip(['A', 'B', 'C'], counts) for _ in range(k)]
        expected = sum(x > 0 for x in counts) != 1
        assert group_allows(batch, groups) == expected
        assert symbolic_allows(batch, v, 'parallel_rules', ['A', 'B', 'C']) == expected
    # Source: two A plus B; one A plus B and A alone are forbidden.
    v = {'rules': [{'members': ['A', 'A', 'B'], 'minimum': 3}]}
    groups = compile_value(v, 'parallel_rules', ['A', 'B'])
    assert group_allows(['A', 'A', 'B'], groups)
    assert not group_allows(['A', 'B'], groups)
    assert not group_allows(['A'], groups)


@pytest.mark.parametrize('arm,value', [
    ('caps_dense', {'max_calls': {'A': 1}}),
    ('caps_sparse', {'max_calls': {'A': True}}),
    ('caps_rules', {'rules': [{'scope': 'all', 'tools': ['A'], 'limit': 1}]}),
    ('caps_rules', {'rules': [{'scope': 'only', 'tools': ['X'], 'limit': 1}]}),
    ('parallel_rules', {'rules': [{'members': ['A', 'A', 'B'], 'minimum': 2}]}),
])
def test_contract_failures(arm, value):
    with pytest.raises(ValueError): compile_value(value, arm, ['A', 'B'])


def test_json_and_abstention():
    with pytest.raises(ValueError): parse('{"max_calls":{},"max_calls":{}}', 'first_json')
    with pytest.raises(ValueError): parse('{} trailing', 'strict')
    assert parse('{} trailing', 'first_json') == {}
    # Source A<=1: rejecting all yields a false rejection on 1 call, no false allowance.
    call = dict(id='analytical', arm='caps_sparse', cohort='controlled', family='all', names=['A'], raw='bad', cap_hit=False)
    row = score(call, {'A': 1}, 'strict')
    assert not row['valid'] and row['false_reject'] == 1 and row['false_allow'] == 0


def test_controlled_truth_counts():
    rows = controlled_cases()
    assert len(rows) == len({r['id'] for r in rows}) == 40
    for r in rows:
        if r['domain'] == 'caps' and r['family'] in ['global', 'round', 'none']:
            # Those clauses explicitly state no cumulative per-tool bound.
            assert r['gold'] == {}
        if r['domain'] == 'parallel' and r['family'] == 'permitted':
            # Permission to run together is not a mandatory group.
            assert r['gold'] == []


def test_real_source_information_identical_across_arms():
    source = read_rows(ROOT / 'outputs/cctu_typed_extraction_20261128_v1/frozen_panel/source_panel.jsonl')
    tasks = make_tasks(source, controlled_cases())
    assert len(tasks) == 544
    # All five arms must receive the complete, identical source and catalog.
    import json
    for row in source:
        inputs = [t['messages'][1]['content'] for t in tasks if t['id'] == row['id']]
        assert len(inputs) == 5 and len(set(inputs)) == 1
        assert json.dumps(row['messages'], ensure_ascii=False) in inputs[0]
        assert json.dumps(row['tools'], ensure_ascii=False) in inputs[0]
