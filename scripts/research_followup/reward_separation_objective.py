"""Pure functional/constraint channels, with inherited GRPO/GDPO normalization."""
import math
from planner_grpo_core import group_advantages


def channels(item):
    outcome = item['outcome']
    functional = float(outcome['planned'] and outcome['completed'])
    passes = item['constraint_passes']
    constraint = sum(passes) / len(passes) if passes and outcome['planned'] else 0.0
    return functional, constraint


def reward_value(row, candidate, mode):
    from common import evaluate_plan
    from trust_env import check
    assert mode == 'pure_function_constraint'
    outcome = evaluate_plan(row, candidate)
    cs = row['gold']['constraints']
    checks = check(row['task'], candidate, cs) if outcome['planned'] else None
    passes = [int(i not in checks['violations']) for i in range(len(cs))] if checks else [0] * len(cs)
    f, c = channels(dict(outcome=outcome, constraint_passes=passes))
    return .5 * (f + c) if cs else f


def assign_group(items, action_spans, *, n_constraints, mode, epsilon=1e-4, separation='merged'):
    assert mode == 'sequence' and separation in ('merged', 'separate')
    fc = [channels(item) for item in items]
    functions, constraints = [v[0] for v in fc], [v[1] for v in fc]
    af, ac = group_advantages(functions, epsilon), group_advantages(constraints, epsilon)
    merged = group_advantages([.5 * (f + c) if n_constraints else f for f, c in fc], epsilon)
    result = []
    for i, item in enumerate(items):
        a = merged[i] if separation == 'merged' else (.5 * (af[i] + ac[i]) if n_constraints else af[i])
        result.append(dict(functional_reward=functions[i], constraint_reward=constraints[i],
            functional_advantage=af[i], constraint_advantage=ac[i], merged_advantage=merged[i],
            advantage_pre_whiten=a, token_advantage_pre_whiten=[a] * len(item['completion']),
            credit_applied=[], component_advantages=[], faithful_component_advantage=None))
    return result


def scale_batch(items, *, epsilon=1e-4, enabled=True):
    values = [r['advantage_pre_whiten'] for r in items]
    mean = sum(values) / len(values)
    std = math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))
    # Same global operation for each factorial pair; zero batches remain zero.
    scale = std + epsilon if enabled and std > 0 else 1.0
    shift = mean if enabled else 0.0
    for item in items:
        a = (item['advantage_pre_whiten'] - shift) / scale
        item.update(advantage=a, token_advantage_vector=[a] * len(item['completion']),
            batch_whitening=dict(enabled=enabled, mean=mean, std=std, scale=scale, neutral_fallback=std == 0))
