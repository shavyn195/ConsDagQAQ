"""Inherited component normalization with a mean over informative channels."""
from planner_grpo_core import group_advantages
from reward_separation_objective import channels, reward_value, scale_batch


def assign_group(items, action_spans, *, n_constraints, mode, epsilon=1e-4, separation='active'):
    assert mode=='sequence' and separation=='active'
    fc=[channels(r) for r in items];fs=[v[0] for v in fc];cs=[v[1] for v in fc]
    af=group_advantages(fs,epsilon);ac=group_advantages(cs,epsilon)
    active_f=len(set(fs))>1;active_c=bool(n_constraints) and len(set(cs))>1
    count=int(active_f)+int(active_c)
    merged=group_advantages([.5*(f+c) if n_constraints else f for f,c in fc],epsilon)
    result=[]
    for i,item in enumerate(items):
        a=((af[i] if active_f else 0.)+(ac[i] if active_c else 0.))/count if count else 0.
        result.append(dict(functional_reward=fs[i],constraint_reward=cs[i],
            functional_advantage=af[i],constraint_advantage=ac[i],merged_advantage=merged[i],
            advantage_pre_whiten=a,token_advantage_pre_whiten=[a]*len(item['completion']),
            active_channels=count,active_function=active_f,active_constraint=active_c,
            credit_applied=[],component_advantages=[],faithful_component_advantage=None))
    return result
