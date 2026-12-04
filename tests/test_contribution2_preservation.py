"""Intervention cases defined by the frozen preservation protocol."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts/research_followup'))
from contribution2_preservation import preservation_record


def contract(*types):
    return json.dumps(dict(query_state='explicit' if types else 'none',
                          constraints=[dict(type=t, state='explicit') for t in types]))


def test_public_resource_conditioning_and_unrelated_objectives():
    # Protocol: resource present keeps .04, absent uses .20, including N.
    for types, expected in [(('budget',), .04), (('deadline', 'privacy'), .04),
                            (('privacy', 'order'), .2), ((), .2)]:
        record = preservation_record(contract(*types), 'conditional_kl', .04, .2)
        assert record['beta'] == expected
        assert record['public_resource_present'] == (expected == .04)


def test_global_control_and_null_intervention():
    # Global comparator changes only beta. Equal beta collapses both protocols.
    for types in [(), ('privacy',), ('budget', 'deadline')]:
        assert preservation_record(contract(*types), 'global_kl', .04, .2)['beta'] == .2
        for mode in ('global_kl', 'conditional_kl'):
            assert preservation_record(contract(*types), mode, .04, .04)['beta'] == .04


def test_malformed_contract_never_falls_back_to_gold():
    # Invalid/inconsistent compiler input stops the run; no hidden oracle lookup.
    bad = ['{}', 'not-json', contract('unknown'),
           '{"query_state":"none","constraints":[{"type":"budget","state":"explicit"}]}']
    for raw in bad:
        try:
            preservation_record(raw, 'conditional_kl', .04, .2)
        except (ValueError, TypeError):
            pass
        else:
            raise AssertionError('Invalid contract unexpectedly accepted')
