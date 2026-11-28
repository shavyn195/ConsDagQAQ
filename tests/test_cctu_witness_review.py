"""Analytical witnesses, hidden-label independence and conservative submission."""
import itertools
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/research_followup'))
from cctu_witness_review import distinguish, legal, with_cap, candidate_bound, build_case, apply_review


def base(caps=None, edges=None, parallel=None):
    return dict(max_calls=caps or {}, edges=edges or [], parallel_groups=parallel or [])


def test_known_minimum_and_prior_turns():
    # A must precede B and B may occur once; deleting cap needs A,B,B = 3 calls.
    parent = base({'B': 1}, [['A', 'B']])
    r = distinguish(parent, 'B', None)
    assert r['total_calls'] == 3 and r['before_allows'] is False and r['after_allows'] is True
    assert r['trace'][0] == ['A']


def test_parallel_multiplicity_and_other_caps_mask_changes():
    # Every A must occur alongside another A: one legal batch already has 2 calls.
    r = distinguish(base(parallel=[['A', 'A']]), 'A', 1)
    assert r['trace'] == [['A', 'A']] and r['total_calls'] == 2
    # A and B are always paired, B<=1: changing A from <=1 to unlimited changes no behavior.
    r = distinguish(base({'A': 1, 'B': 1}, parallel=[['A', 'B']]), 'A', None)
    assert r['status'] == 'no_distinction_in_fragment'


def test_no_vacuous_witness_and_limits():
    # A before itself makes the first A impossible, independent of cap.
    assert distinguish(base({'A': 1}, [['A', 'A']]), 'A', None)['status'] == 'no_distinction_in_fragment'
    assert distinguish(base({'A': 1}), 'A', None, max_states=1)['status'] == 'state_limit'
    assert distinguish(base({'A': 2}), 'A', None, max_calls=2)['status'] == 'call_limit'


def test_exhaustive_small_minimality():
    # Independent enumeration of all one-/two-call batches and traces up to 4 calls.
    actions = [['A'], ['B'], ['A', 'A'], ['A', 'B'], ['B', 'B']]
    for edges, groups, cap in itertools.product([[], [['A', 'B']]], [[], [['A', 'B']], [['A', 'A']]], [0, 1, 2]):
        parent = base({'A': cap}, edges, groups)
        target = with_cap(parent, 'A', None)
        costs = []
        for turns in range(1, 5):
            for trace in itertools.product(actions, repeat=turns):
                cost = sum(map(len, trace))
                if cost <= 4 and legal(trace, parent) != legal(trace, target):
                    costs.append(cost)
        r = distinguish(parent, 'A', None)
        if costs:
            assert r['status'] == 'distinguished' and r['total_calls'] == min(costs)
        else:
            assert r['status'] != 'distinguished' or r['total_calls'] > 4


def test_labels_cannot_affect_generation():
    source = dict(id='test', names=['A', 'B'], messages=[dict(content='Each tool can be called at most two times.')])
    call = dict(raw='{"edges":[],"parallel_groups":[],"max_calls":{"A":2}}', arm='joint', names=source['names'], cap_hit=False)
    first = build_case(source, call)
    source['gold'] = {'B': 999}
    call['gold'] = {'A': 0}
    # Extra keys carrying oracle data must be completely ignored.
    assert first == build_case(source, call)
    assert candidate_bound('There are 3 interaction rounds.', {})[0] is None
    assert candidate_bound('Each tool at most two times.', {})[0] == 2


def test_invalid_review_preserves_every_field():
    parent = base({'A': 1}, [['A', 'B']])
    case = dict(names=['A', 'B'], candidates=[dict(candidate_id='c01', tool='B', before=None, after=1)])
    call = dict(arm='witness_review', raw='{"accept":["unknown"]}', cap_hit=False)
    result, status = apply_review(parent, case, call, 'strict')
    assert result == parent and status['status'] == 'invalid_review_preserved'
    call['raw'] = '{"accept":["c01"]}'
    result, status = apply_review(parent, case, call, 'strict')
    assert result['max_calls'] == {'A': 1, 'B': 1}
    assert result['edges'] == parent['edges']
    assert apply_review(None, case, call, 'strict')[0] is None
