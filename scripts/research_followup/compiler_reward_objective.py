"""Same normalization factorial, using compiler F and semantic C without C gating."""
from planner_grpo_core import group_advantages


def assign_group(items, action_spans, *, n_constraints, mode, epsilon=1e-4, separation='merged'):
    assert mode == 'sequence' and separation in ('merged', 'separate')
    fs = [r['signal']['functional'] for r in items]
    cs = [r['signal']['semantic'] for r in items]
    af, ac = group_advantages(fs, epsilon), group_advantages(cs, epsilon)
    am = group_advantages([.5*(f+c) for f,c in zip(fs,cs)], epsilon)
    result = []
    for i, item in enumerate(items):
        a = am[i] if separation == 'merged' else .5*(af[i]+ac[i])
        result.append(dict(functional_reward=fs[i], constraint_reward=cs[i], functional_advantage=af[i],
            constraint_advantage=ac[i], merged_advantage=am[i], advantage_pre_whiten=a,
            token_advantage_pre_whiten=[a]*len(item['completion']), credit_applied=[],
            component_advantages=[], faithful_component_advantage=None))
    return result
