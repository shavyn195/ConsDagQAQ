"""Analytic two-channel advantages: cancellation, independence and zero groups."""
import math
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/research_followup'))
from reward_separation_objective import channels, assign_group, scale_batch


def item(f, c, faithful=False):
    return dict(outcome=dict(planned=True, completed=bool(f), faithful_success=faithful),
                constraint_passes=c, completion=[1, 2])


def test_function_is_independent_of_constraint_and_faithful():
    # Identical completed function receives F=1 whether constraints pass or not.
    assert channels(item(1, [0], False))[0] == channels(item(1, [1], True))[0] == 1
    assert channels(item(0, [1])) == (0., 1.)


def test_channel_scaling_and_cancellation_known_values():
    rows = [item(0, [1, 1]), item(1, [1, 0]), item(1, [0, 0]), item(1, [0, 0])]
    a = assign_group(rows, [], n_constraints=2, mode='sequence', epsilon=0, separation='merged')
    b = assign_group(rows, [], n_constraints=2, mode='sequence', epsilon=0, separation='separate')
    # Merged rewards [0.5,0.75,0.5,0.5] -> standardized [-1/sqrt3,sqrt3,-1/sqrt3,-1/sqrt3].
    expected = [-1/math.sqrt(3), math.sqrt(3), -1/math.sqrt(3), -1/math.sqrt(3)]
    assert all(abs(x['advantage_pre_whiten']-v) < 1e-12 for x, v in zip(a, expected))
    assert a[0]['advantage_pre_whiten'] != b[0]['advantage_pre_whiten']
    assert abs(sum(r['advantage_pre_whiten'] for r in b)) < 1e-12


def test_none_and_zero_groups():
    rows = [item(1, []) for _ in range(4)]
    scores = assign_group(rows, [], n_constraints=0, mode='sequence', separation='separate')
    a = [{**r, **s} for r, s in zip(rows, scores)]
    scale_batch(a, enabled=True)
    assert all(r['advantage'] == 0 and r['constraint_reward'] == 0 for r in a)
    assert all(r['batch_whitening']['neutral_fallback'] for r in a)
