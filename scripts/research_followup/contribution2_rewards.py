"""Executable reward baselines, not a claimed new RL algorithm.

The same verifier defines evaluation in every arm. Critical-first shaping is a
bounded lexicographic preference, not a proof of safe deployment.
"""
from __future__ import annotations

from common import evaluate_plan

CRITICAL = frozenset(('privacy', 'tool_auth'))
MODES = ('fraction', 'critical_first')


def reward_from_checks(constraints, passes, *, valid, completed, faithful, mode):
    if mode not in MODES:
        raise ValueError(mode)
    if len(constraints) != len(passes) or any(x not in (0, 1, False, True) for x in passes):
        raise ValueError('Constraint pass vector mismatch')
    if not valid or not completed:
        return 0.0
    if not constraints:
        return float(faithful)  # N must preserve the default; no vacuous credit.
    if faithful and not all(passes):
        raise ValueError('Faithful cannot violate a constraint')
    fraction = sum(passes)/len(passes)
    if mode == 'fraction':
        return .75*fraction + .25*float(faithful)
    hard = [p for c, p in zip(constraints, passes) if c['type'] in CRITICAL]
    remaining = [p for c, p in zip(constraints, passes) if c['type'] not in CRITICAL]
    if not hard:
        return .75*fraction + .25*float(faithful)
    if not all(hard):
        return .5*sum(hard)/len(hard)
    # Every hard-feasible plan outranks every hard-infeasible plan, even if all
    # noncritical constraints are violated. Hard-infeasible plans still receive
    # progress feedback for fixing other critical constraints.
    return .5 + .375*(sum(remaining)/len(remaining) if remaining else 1.) + .125*float(faithful)


def reward_value(row, candidate, mode):
    from trust_env import check
    outcome = evaluate_plan(row, candidate)
    cs = row['gold']['constraints']
    verified = check(row['task'], candidate, cs) if outcome['planned'] else None
    passes = [int(i not in verified['violations']) for i in range(len(cs))] if verified else [0]*len(cs)
    return reward_from_checks(cs, passes, valid=outcome['planned'],
        completed=outcome['completed'], faithful=outcome['faithful_success'], mode=mode)
