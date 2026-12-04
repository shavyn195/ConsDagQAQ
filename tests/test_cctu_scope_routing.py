import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts/research_followup'))
from cctu_scope_routing import UNIVERSAL_CAP, SCOPE_RULE
from audit_cctu_scope import scope_gate


def test_explicit_per_tool_quantification_only():
    positives = [
        'Each tool may be used at most once during the solution process.',
        'You must ensure that each unique tool is called at most 2 times across the entire workflow.',
        'No individual tool is used more than 3 times.',
    ]
    negatives = [
        'You must use at most 5 tool calls per task.',
        'You operate under a maximum 10 interaction rounds.',
        'No more than 2 unique tool types may be invoked in a single round.',
    ]
    assert all(UNIVERSAL_CAP.search(x) for x in positives)
    assert not any(UNIVERSAL_CAP.search(x) for x in negatives)
    assert 'total-call budget' in SCOPE_RULE and 'not be expanded' in SCOPE_RULE


def test_scope_gate_requires_recovery_and_no_new_global_projection():
    gate = dict(target_caps_recovered_min=3, max_composite_loss=2, max_type_loss=2, max_global_cap_false_positive_increase=0)
    passed = dict(composite_delta=-1, type_deltas={'edges': 0, 'parallel_groups': -1, 'max_calls': 2})
    assert scope_gate(3, passed, 0, gate)
    assert not scope_gate(2, passed, 0, gate)
    assert not scope_gate(3, passed, 1, gate)
    assert not scope_gate(3, dict(composite_delta=-3, type_deltas=passed['type_deltas']), 0, gate)
    assert not scope_gate(3, dict(composite_delta=0, type_deltas={'edges': 0, 'parallel_groups': -3, 'max_calls': 0}), 0, gate)
