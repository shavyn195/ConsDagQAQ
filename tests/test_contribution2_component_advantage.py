from pathlib import Path
import math
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts/research_followup'))
sys.path.insert(1, str(ROOT/'src'))
from contribution2_component_advantage import assign_group, whiten_batch


def item(passes, faithful=False, responsibility=None, valid=True):
    return dict(completion=[1]*8, constraint_passes=passes,
        outcome=dict(planned=valid, completed=valid, faithful_success=faithful),
        responsibility=responsibility or {})


def test_component_standardization_has_analytic_credit_and_shared_whitening():
    rs=[item([0,1]),item([1,1],True),item([0,1]),item([1,1],True)]
    scored=assign_group(rs,[{}]*4,n_constraints=2,mode='sequence')
    # Variable first constraint and faithful; constant second gives exactly zero.
    expected=0.625*0.5/(0.5+1e-4)
    assert all(math.isclose(abs(x['advantage_pre_whiten']),expected) for x in scored)
    assert [x['component_advantages'][1] for x in scored]==[0.0]*4
    whiten_batch(scored)
    assert math.isclose(sum(x['advantage'] for x in scored),0.0,abs_tol=1e-12)
    assert all(x['token_advantage_vector']==[x['advantage']]*8 for x in scored)


def test_equal_total_rewards_can_hide_components_but_are_not_fabricated_dense_credit():
    responsibility={0:{'stages':[{'position':0,'weight':1.0}]}}
    rs=[item([0,1],responsibility=responsibility),item([1,0]),
        item([0,1],responsibility=responsibility),item([1,0])]
    scored=assign_group(rs,[{0:[1,2]}]*4,n_constraints=2,mode='counterfactual')
    # Equal aggregate fraction, varying components. Mean zero, local vector nonzero.
    assert all(abs(x['advantage_pre_whiten'])<1e-12 for x in scored)
    assert len(scored[0]['credit_applied'])==1
    assert scored[0]['token_advantage_pre_whiten'][1]<0
    before=list(scored[0]['token_advantage_pre_whiten'])
    whiten_batch(scored)
    assert scored[0]['batch_whitening']['scale']==1.0
    assert scored[0]['token_advantage_vector']==before


def test_no_signal_no_local_credit_and_N_uses_faithful_only():
    same=[item([0],responsibility={0:{'stages':[{'position':0,'weight':1.0}]}}) for _ in range(4)]
    result=assign_group(same,[{0:[1]}]*4,n_constraints=1,mode='counterfactual')
    assert all(x['token_advantage_pre_whiten']==[0.0]*8 and not x['credit_applied'] for x in result)
    result=assign_group([item([],True),item([],False)],[{},{}],n_constraints=0,mode='sequence')
    assert result[0]['advantage_pre_whiten']>0 and result[1]['advantage_pre_whiten']<0


def test_shifted_preserves_magnitudes_and_invalid_has_no_pass_credit():
    rs=[item([0],responsibility={0:{'stages':[{'position':0,'weight':1.0}]}}),item([1],True)]
    direct=assign_group(rs,[{0:[1,2]}]*2,n_constraints=1,mode='counterfactual')
    shifted=assign_group(rs,[{0:[1,2]}]*2,n_constraints=1,mode='shifted')
    assert sorted(direct[0]['token_advantage_pre_whiten'])==sorted(shifted[0]['token_advantage_pre_whiten'])
    assert direct[0]['token_advantage_pre_whiten']!=shifted[0]['token_advantage_pre_whiten']
    invalid=assign_group([item([1],valid=False),item([1],True)],[{},{}],n_constraints=1,mode='sequence')
    assert invalid[0]['component_advantages'][0]<0
