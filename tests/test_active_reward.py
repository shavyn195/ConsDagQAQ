"""Analytical checks of constant-channel handling, not trained results."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts/research_followup'))
from active_reward_objective import assign_group
from planner_grpo_core import group_advantages

def run():
    def group(fs,cs,n=1):
        return assign_group([dict(outcome=dict(planned=True,completed=bool(f)),constraint_passes=[c] if n else [],completion=[1,2]) for f,c in zip(fs,cs)],[],n_constraints=n,mode='sequence')
    one=group([1,1,1,1],[0,0,1,1])
    assert [r['advantage_pre_whiten'] for r in one]==group_advantages([0,0,1,1])
    assert all(r['active_channels']==1 and not r['active_function'] and r['active_constraint'] for r in one)
    both=group([0,1,1,1],[0,0,1,1]);af=group_advantages([0,1,1,1]);ac=group_advantages([0,0,1,1])
    assert [r['advantage_pre_whiten'] for r in both]==[(f+c)/2 for f,c in zip(af,ac)]
    assert all(r['active_channels']==2 for r in both)
    zero=group([1,1,1,1],[1,1,1,1]);assert all(r['active_channels']==0 and r['advantage_pre_whiten']==0 for r in zero)
    none=group([0,1,1,1],[0,0,0,0],0)
    assert [r['advantage_pre_whiten'] for r in none]==group_advantages([0,1,1,1])
    print('PASS informative-only, both-variable, zero-signal and N-channel analytical checks')

if __name__=='__main__':run()
