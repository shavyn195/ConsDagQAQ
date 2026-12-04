"""Continuous resource feedback and matched placement, an inherited shaping baseline.

Budget/deadline quality is 1/(1+normalized excess), with zero for invalid or
incomplete plans. Other constraints stay binary. This changes training feedback,
not evaluation. It cannot distinguish identical all-failed sampled outcomes.
"""
import math
import statistics

from trust_env import check, execute, normalize_constraint
from planner_grpo_core import group_advantages
from contribution2_component_advantage import whiten_batch


def feedback_components(task, plan, constraints):
    """Return auditable per-constraint values; never provide validity by repair."""
    trace = execute(task, plan) if plan else None
    if not trace or not trace['valid'] or not trace['completed']:
        return [0.0] * len(constraints)
    violated = set(check(task, plan, constraints)['violations'])
    values = []
    for index, constraint in enumerate(constraints):
        norm = normalize_constraint(constraint, task)
        if norm is None:
            raise ValueError('Unrecognized constraint in frozen reward data')
        if norm['type'] in ('budget', 'deadline'):
            observed, limit = ((trace['cost'], norm['limit']) if norm['type'] == 'budget'
                               else (trace['minutes'], norm['minutes']))
            excess = max(0.0, observed - limit) / max(abs(limit), 1.0)
            values.append(1.0 / (1.0 + excess))
        else:
            values.append(float(index not in violated))
    return values


def _redistribute(vector, amount, spans, responsibility, mode):
    length = len(vector)
    weights = {}
    for stage in responsibility['stages']:
        span = spans.get(stage['position'], [])
        if not span:
            continue
        for index in span:
            if not 0 <= index < length:
                raise ValueError('Action token outside completion')
            target = ((index + max(1, length // 2)) % length) if mode == 'shifted' else index
            weights[target] = weights.get(target, 0.0) + stage['weight'] / len(span)
    total = sum(weights.values())
    if total <= 0:
        return 0
    for index in range(length):
        vector[index] += amount
    for index, weight in weights.items():
        vector[index] -= amount * length * weight / total
    return len(weights)


def assign_group(items, action_spans, *, n_constraints, mode, epsilon=1e-4):
    """Normalize identical feedback in all arms; move only negative resource credit.

For binary resource outcomes this reduces to the archived component routing.
Positive relative credit for a failed-but-better candidate stays sequence-level.
"""
    if mode not in ('sequence', 'counterfactual', 'shifted'):
        raise ValueError(mode)
    if len(items) < 2 or len(action_spans) != len(items):
        raise ValueError('Complete matching groups required')
    for item in items:
        values = item['feedback_components']
        if len(values) != n_constraints or not item['completion']:
            raise ValueError('Feedback dimension or completion length mismatch')
        if any(not math.isfinite(x) or not 0 <= x <= 1 for x in values):
            raise ValueError('Feedback must be finite and bounded')
        if (not item['outcome']['planned'] or not item['outcome']['completed']) and any(values):
            raise ValueError('Invalid/incomplete plan cannot earn feedback')
    components = [[item['feedback_components'][i] for item in items] for i in range(n_constraints)]
    component_adv = [group_advantages(values, epsilon) for values in components]
    faithful_adv = group_advantages([int(item['outcome']['faithful_success']) for item in items], epsilon)
    result = []
    for i, (item, spans) in enumerate(zip(items, action_spans)):
        scalar = (.75 * sum(a[i] for a in component_adv) / n_constraints + .25 * faithful_adv[i]
                  if n_constraints else faithful_adv[i])
        vector = [scalar] * len(item['completion'])
        applied = []
        if mode != 'sequence':
            for index, responsibility in item['responsibility'].items():
                if not 0 <= index < n_constraints:
                    raise ValueError('Bad component index')
                amount = .75 * max(0.0, -component_adv[index][i]) / n_constraints
                if amount <= 0:
                    continue
                count = _redistribute(vector, amount, spans, responsibility, mode)
                if count:
                    applied.append(dict(constraint=index, amount=amount, target_tokens=count, mode=mode))
        if not math.isclose(statistics.mean(vector), scalar, rel_tol=0, abs_tol=1e-7):
            raise ArithmeticError('Mean credit changed before whitening')
        result.append(dict(advantage_pre_whiten=scalar, token_advantage_pre_whiten=vector,
                           credit_applied=applied, component_advantages=[a[i] for a in component_adv],
                           faithful_component_advantage=faithful_adv[i]))
    return result
