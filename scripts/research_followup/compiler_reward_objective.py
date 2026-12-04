"""Same normalization factorial, using compiler F and semantic C without C gating."""
from planner_grpo_core import group_advantages


def assign_group(items, action_spans, *, n_constraints, mode, epsilon=1e-4, separation='merged'):
    assert mode == 'sequence' and separation in ('merged', 'separate', 'hierarchical')
    fs = [r['signal']['functional'] for r in items]
    cs = [r['signal']['semantic'] for r in items]
    af, ac = group_advantages(fs, epsilon), group_advantages(cs, epsilon)
    am = group_advantages([.5*(f+c) for f,c in zip(fs,cs)], epsilon)
    # A functional result is the primary objective. Constraint quality only
    # supplies a tie-break when every rollout in this GRPO group has the same
    # functional outcome; it cannot reverse a functional success/failure pair.
    ah = af if len(set(fs)) > 1 or not n_constraints else ac
    result = []
    for i, item in enumerate(items):
        if separation == 'merged':
            a = am[i]
        elif separation == 'separate':
            a = .5*(af[i]+ac[i]) if n_constraints else af[i]
        else:
            a = ah[i]
        result.append(dict(functional_reward=fs[i], constraint_reward=cs[i], functional_advantage=af[i],
            constraint_advantage=ac[i], merged_advantage=am[i], hierarchical_advantage=ah[i],
            advantage_pre_whiten=a,
            token_advantage_pre_whiten=[a]*len(item['completion']), credit_applied=[],
            component_advantages=[], faithful_component_advantage=None))
    return result
