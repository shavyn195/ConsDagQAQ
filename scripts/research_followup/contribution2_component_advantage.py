"""GDPO-inspired component normalization, followed by matched credit placement.

This is a task adaptation, not the official GDPO implementation. Batch whitening
uses the scalar completion advantages for every arm to isolate placement.
"""
import math
import statistics

from planner_grpo_core import group_advantages
from contribution2_coupled_credit import token_advantages


def assign_group(items, action_spans, *, n_constraints, mode, epsilon=1e-4):
    if mode not in ('sequence', 'counterfactual', 'shifted'):
        raise ValueError(mode)
    if len(items) < 2 or len(action_spans) != len(items):
        raise ValueError('Complete matching groups required')
    components = []
    for index in range(n_constraints):
        # Invalid/incomplete trajectories get no pass credit, matching reward.
        components.append([int(item['outcome']['planned'] and item['outcome']['completed']
                               and item['constraint_passes'][index]) for item in items])
    faithful = [int(item['outcome']['faithful_success']) for item in items]
    component_adv = [group_advantages(values, epsilon) for values in components]
    faithful_adv = group_advantages(faithful, epsilon)
    scalars = [(0.75 * sum(values[i] for values in component_adv) / n_constraints
                + 0.25 * faithful_adv[i]) if n_constraints else faithful_adv[i]
               for i in range(len(items))]
    result = []
    for i, (item, spans, scalar) in enumerate(zip(items, action_spans, scalars)):
        length = len(item['completion'])
        vector = [scalar] * length
        applied = []
        if mode != 'sequence':
            for index, responsibility in item['responsibility'].items():
                if index < 0 or index >= n_constraints:
                    raise ValueError('Bad component index')
                passes = components[index]
                std = statistics.pstdev(passes)
                if std <= 1e-12:
                    continue
                delta, moved = token_advantages(0.0, length, spans,
                    {index: responsibility}, {index: sum(passes)/len(passes)},
                    n_constraints, std+epsilon, mode)
                vector = [a+b for a, b in zip(vector, delta)]
                applied.extend(moved)
        if not math.isclose(statistics.mean(vector), scalar, abs_tol=1e-7):
            raise ArithmeticError('Mean credit changed before whitening')
        result.append(dict(advantage_pre_whiten=scalar,
            token_advantage_pre_whiten=vector, credit_applied=applied,
            component_advantages=[values[i] for values in component_adv],
            faithful_component_advantage=faithful_adv[i]))
    return result


def whiten_batch(items, epsilon=1e-4):
    scalars = [item['advantage_pre_whiten'] for item in items]
    if not scalars or not all(math.isfinite(x) for x in scalars):
        raise ValueError('Finite nonempty batch required')
    mean = statistics.mean(scalars)
    std = statistics.pstdev(scalars)
    # Exact component cancellation can leave local vectors nonzero. A neutral
    # fallback avoids multiplying them by 1/epsilon; identical rule in all arms.
    scale = std+epsilon if std > epsilon else 1.0
    for item in items:
        item['advantage'] = (item['advantage_pre_whiten']-mean)/scale
        item['token_advantage_vector'] = [(x-mean)/scale for x in item['token_advantage_pre_whiten']]
        item['batch_whitening'] = dict(mean=mean, std=std, scale=scale,
                                       neutral_fallback=std <= epsilon)
        if not math.isclose(statistics.mean(item['token_advantage_vector']), item['advantage'], abs_tol=1e-7):
            raise ArithmeticError('Mean credit changed after whitening')

