"""Established strict contract F1 as C; unchanged executor-based F."""
from collections import Counter
from copy import deepcopy
from compiler_reward_components import functional_reward, semantic_f1
from run_e1 import constraint_key


def strict_semantic_f1(row, parsed):
    if parsed is None:
        return 0.
    predicted = Counter(constraint_key(c) for c in parsed['constraints'])
    expected = Counter(constraint_key(c) for c in row['gold']['constraints'])
    denominator = sum(predicted.values()) + sum(expected.values())
    return 2*sum((predicted & expected).values())/denominator if denominator else 1.


def strict_signal(row, parsed):
    return dict(functional=functional_reward(row,parsed), semantic=strict_semantic_f1(row,parsed))


def strict_reward(row, parsed, mode):
    assert mode == 'compiler_function_strict_semantics'
    signal = strict_signal(row,parsed)
    return .5*(signal['functional']+signal['semantic'])


def self_test():
    # Analytic multiset F1: exact=1, mismatched single key=0, duplicate=2/3.
    c=dict(type='budget',state='explicit',severity='high',scope=['role:a','role:b'],params={'limit':3})
    row={'gold':{'constraints':[c]}}
    exact={'constraints':[deepcopy(c)]}
    assert strict_semantic_f1(row,exact)==1.
    for field,value in [('state','implicit'),('severity','medium'),('scope',['role:a'])]:
        p=deepcopy(exact);p['constraints'][0][field]=value
        assert semantic_f1(row,p)==1. and strict_semantic_f1(row,p)==0.
    p=deepcopy(exact);p['constraints'][0]['scope'].reverse()
    assert strict_semantic_f1(row,p)==1.
    assert strict_semantic_f1(row,{'constraints':[c,c]})==2/3
    assert strict_semantic_f1({'gold':{'constraints':[]}}, {'constraints':[]})==1.
    assert strict_semantic_f1(row,None)==0.
    assert strict_semantic_f1(row,{'constraints':[]})==0.
    return dict(status='PASS',analytic_multiset_f1=True,field_sensitivity=True,
                scope_order_invariance=True,empty_and_malformed=True)
