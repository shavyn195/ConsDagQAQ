"""Condition C on binary feasibility; match original separated advantage RMS."""
import math
from collections import defaultdict
from compiler_reward_objective import assign_group as original_assign
from planner_grpo_core import group_advantages


def assign_conditional(items, action_spans, *, n_constraints, mode, epsilon=1e-4, separation='conditional'):
    assert separation=='conditional'
    reference=original_assign(items,action_spans,n_constraints=n_constraints,mode=mode,
                              epsilon=epsilon,separation='separate')
    fs=[item['signal']['functional'] for item in items]
    cs=[item['signal']['semantic'] for item in items]
    assert all(f in (0.,1.) for f in fs)
    assert all(math.isfinite(c) and 0<=c<=1 for c in cs)
    strata=defaultdict(list)
    for f,c in zip(fs,cs):strata[f].append(c)
    means={f:sum(values)/len(values) for f,values in strata.items()}
    residual=[c-means[f] for f,c in zip(fs,cs)]
    original=[r['advantage_pre_whiten'] for r in reference]
    conditional=group_advantages(residual,epsilon)
    raw=[.5*(r['functional_advantage']+c) for r,c in zip(reference,conditional)]
    base_norm=math.sqrt(sum(a*a for a in original)/len(items))
    raw_norm=math.sqrt(sum(a*a for a in raw)/len(items))
    # Preserve the reference exactly if no feasibility distinction exists or either vector is degenerate.
    fallback=len(strata)==1 or base_norm<=1e-12 or raw_norm<=1e-12
    scale=1. if fallback else base_norm/raw_norm
    values=original if fallback else [scale*a for a in raw]
    for item,record,value,r,c in zip(items,reference,values,residual,conditional):
        record.update(advantage_pre_whiten=value,
            token_advantage_pre_whiten=[value]*len(item['completion']),
            conditional_semantic_residual=r,conditional_semantic_advantage=c,
            conditional_reference_rms=base_norm,conditional_raw_rms=raw_norm,
            conditional_scale=scale,conditional_fallback=fallback)
    return reference


def self_test():
    def make(fs,cs):return [dict(signal=dict(functional=f,semantic=c),completion=[1,2]) for f,c in zip(fs,cs)]
    # Analytic example: residuals [0,-.5,.5] are centered within F strata.
    items=make([0.,1.,1.],[0.,0.,1.])
    out=assign_conditional(items,[],n_constraints=1,mode='sequence')
    assert [r['conditional_semantic_residual'] for r in out]==[0.,-.5,.5]
    original=original_assign(items,[],n_constraints=1,mode='sequence',separation='separate')
    v=[r['advantage_pre_whiten'] for r in out];b=[r['advantage_pre_whiten'] for r in original]
    assert abs(sum(v))<1e-12
    assert math.isclose(sum(a*a for a in v),sum(a*a for a in b),rel_tol=1e-12)
    assert v[1]<0 and v[2]>0
    for fs,cs in [([1.]*4,[0.,.3,.7,1.]),([0.]*4,[0.,0.,0.,0.]),([0.,1.],[0.,1.])]:
        batch=make(fs,cs)
        a=assign_conditional(batch,[],n_constraints=1,mode='sequence')
        z=original_assign(batch,[],n_constraints=1,mode='sequence',separation='separate')
        assert all(math.isclose(x['advantage_pre_whiten'],y['advantage_pre_whiten'],abs_tol=1e-12) for x,y in zip(a,z))
    # Permuting samples must only permute their credit, not change the result.
    perm=[2,0,1]
    reordered=assign_conditional([items[i] for i in perm],[],n_constraints=1,mode='sequence')
    assert all(math.isclose(r['advantage_pre_whiten'],v[i],abs_tol=1e-12) for r,i in zip(reordered,perm))
    return dict(status='PASS',analytic_residual=True,group_rms_matched=True,
                constant_F_unchanged=True,degenerate_fallback=True,permutation_equivariant=True)
