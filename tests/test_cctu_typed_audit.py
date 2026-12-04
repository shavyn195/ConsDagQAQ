import sys
from itertools import combinations, product
from collections import Counter
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts/research_followup'))
from audit_cctu_typed import canonical_groups, exhaustive_parallel_signature, normalize, parse_object, score_call, summarize, group_key


def test_parallel_known_multisets_and_or():
    # Symmetric a+b requires both, including when b is the seed; a+a is multiplicity 2.
    assert exhaustive_parallel_signature([['a', 'b']], ['a', 'b']) == [(('a', 1), ('b', 1))]
    assert exhaustive_parallel_signature([['a', 'a']], ['a']) == [(('a', 2),)]
    # Groups a+b and a+c are OR alternatives for a; neither b nor c can run alone.
    assert exhaustive_parallel_signature([['a', 'b'], ['a', 'c']], ['a', 'b', 'c']) == [(('a', 1), ('b', 1)), (('a', 1), ('c', 1))]
    # A singleton group adds no restriction; the raw and semantic scores differ.
    assert exhaustive_parallel_signature([['a']], ['a', 'b']) == exhaustive_parallel_signature([], ['a', 'b'])
    assert canonical_groups([['a']], ['a', 'b']) != canonical_groups([], ['a', 'b'])


def test_signature_against_all_two_tool_batches():
    # Exhaustive finite oracle: all two-tool groups of size 1..2, every subset,
    # and every batch multiplicity 0..3. Direct per-tool OR rule is the oracle.
    universe = [['a'], ['b'], ['a', 'a'], ['b', 'b'], ['a', 'b']]
    for flags in product([False, True], repeat=len(universe)):
        groups = [g for g, flag in zip(universe, flags) if flag]
        signature = [Counter(dict(k)) for k in exhaustive_parallel_signature(groups, ['a', 'b'])]
        for va, vb in product(range(4), repeat=2):
            counts = Counter({n: v for n, v in [('a', va), ('b', vb)] if v})
            direct = all(not [g for g in groups if n in g] or any(Counter(g) <= counts for g in groups if n in g) for n in counts)
            recovered = all(any(n in s and s <= counts for s in signature) for n in counts)
            assert direct == recovered


def test_parsing_closure_and_caps():
    # Analytical chain closure adds a->c; maximum true is not integer 1 in JSON schema.
    assert normalize('edges', [['a', 'b'], ['b', 'c']], ['a', 'b', 'c']) == [('a', 'b'), ('a', 'c'), ('b', 'c')]
    for raw in ['{"edges":[],"edges":[]}', '{"edges":[]} explanation']:
        with pytest.raises(ValueError):
            parse_object(raw, 'strict')
    assert parse_object('{"edges":[]} explanation', 'first_json')[0] == {'edges': []}
    with pytest.raises(ValueError):
        normalize('max_calls', {'a': True}, ['a'])


def test_partial_field_and_cap_scoring():
    gold = dict(edges=[], parallel_groups=[], max_calls={})
    c = dict(id='known', arm='joint', names=['a'], raw='{"edges":[],"parallel_groups":[]}', cap_hit=False)
    d = score_call(c, gold, 'strict')
    # Missing caps invalidates that field only, leaving two explicitly correct fields.
    assert d['fields']['edges']['exact'] and d['fields']['parallel_groups']['exact']
    assert not d['fields']['max_calls']['exact']
    c.update(raw='{"edges":[],"parallel_groups":[],"max_calls":{}}', cap_hit=True)
    d = score_call(c, gold, 'first_json')
    # Protocol: a closed first object at the cap remains a conservative failure.
    assert d['first_object_closed'] and all(v['field_complete_before_cap'] for v in d['fields'].values())
    assert all(not v['exact'] and v['error'] == 'output_cap' for v in d['fields'].values())
