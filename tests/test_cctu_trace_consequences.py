"""Analytical counterexamples, independent oracle checks, and fail-closed parsing."""
import itertools
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts/research_followup'))
from cctu_trace_consequences import reference_errors, select_probes
from cctu_temporal_semantics import validate_trace
from audit_cctu_trace import parse_direct, parse_compilation, summarize


def test_independent_oracle_against_state_replay_exhaustive():
    # For all two-tool batches up to two instances each and all two-turn traces,
    # precedence queries and multiset membership have the same defined semantics.
    actions = [list('a' * a + 'b' * b) for a, b in itertools.product(range(3), repeat=2) if a + b]
    for edges, groups, caps in itertools.product([[], [['a', 'b']]], [[], [['a', 'b']], [['a', 'a']]], [{}, {'a': 1}]):
        gold = dict(edges=edges, parallel_groups=groups, max_calls=caps)
        for trace in itertools.product(actions, repeat=2):
            assert reference_errors(trace, gold) == sorted({e[2] for e in validate_trace(trace, edges, groups, caps, [])})


def test_history_does_not_satisfy_current_parallel_or_multiplicity():
    # Earlier a cannot complete current b's group; one a cannot equal two calls.
    assert reference_errors([['a'], ['b']], dict(edges=[], parallel_groups=[['a', 'b']], max_calls={})) == ['parallel']
    assert reference_errors([['a']], dict(edges=[], parallel_groups=[['a', 'a']], max_calls={})) == ['parallel']
    assert reference_errors([['a', 'a']], dict(edges=[], parallel_groups=[['a', 'a']], max_calls={'a': 1})) == ['max_calls']


def test_direct_requires_exact_booleans_and_all_ids():
    c = dict(cap_hit=False, probes=[{'probe_id': 'p01'}], raw='{"allowed":{"p01":1}}')
    assert parse_direct(c, 'strict')[1]
    c['raw'] = '{"allowed":{"p01":true}} trailing'
    assert parse_direct(c, 'strict')[1]
    assert parse_direct(c, 'first_json') == ({'p01': True}, None)
    c['raw'] = '{"allowed":{"p01":true,"p01":false}}'
    assert parse_direct(c, 'first_json')[1]


def test_invalid_compile_is_not_silently_empty_constraints():
    c = dict(arm='joint', names=['a'], cap_hit=False, raw='{"edges":[],"parallel_groups":[],"max_calls":{}}')
    assert parse_compilation([c], 'strict')[1] is None
    c['raw'] = '{"edges":[["a","a"]],"parallel_groups":[],"max_calls":{}}'
    assert parse_compilation([c], 'strict')[1]
    # The invalid output is an abstention; conservative deployment rejects both.
    s = summarize([dict(id='x', gold_allowed=v, allowed=False, error='invalid') for v in [True, False]])
    assert s['false_allow'] == 0 and s['false_reject'] == 1 and s['valid_probes'] == 0
