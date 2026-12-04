from pathlib import Path
import math
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'scripts/research_followup'), str(ROOT/'src'), str(ROOT/'tests')]
from test_contribution2_coupled_credit import toy_task
from test_contribution2_component_advantage import item
from contribution2_dense_feedback import feedback_components, assign_group, whiten_batch
from contribution2_component_advantage import assign_group as binary_assign


def test_resource_feedback_matches_hand_calculation_and_strict_invalid_zero():
    task = toy_task()
    cs = [{'type': 'budget', 'params': {'max_total_cost_cny': 5}},
          {'type': 'deadline', 'params': {'max_duration_hours': 5/60}}]
    # Toy executor totals: expensive13, mixed8, cheap3. Cap5 gives 5/13,5/8,1.
    for plan, expected in [(['a_costly','b_costly','finish'],5/13),
                           (['a_costly','b_cheap','finish'],5/8),
                           (['a_cheap','b_cheap','finish'],1.)]:
        assert all(math.isclose(x, expected, abs_tol=1e-12) for x in feedback_components(task,plan,cs))
    assert feedback_components(task,None,cs) == [0.,0.]
    assert feedback_components(task,['a_cheap'],cs) == [0.,0.]


def test_nonresource_is_binary_and_no_constraint_has_no_resource_feedback():
    task = toy_task()
    cs = [{'type':'order','params':{'before_role':'a_cheap','after_role':'b_cheap'}}]
    assert feedback_components(task,['a_cheap','b_cheap','finish'],cs) == [1.]
    assert feedback_components(task,['b_cheap','a_cheap','finish'],cs) == [0.]
    assert feedback_components(task,['a_cheap','b_cheap','finish'],[]) == []


def test_binary_values_reproduce_archived_credit_for_each_mode():
    responsibility = {0:{'stages':[{'position':0,'weight':1.0}]}}
    rs = [item([0,1],responsibility=responsibility),item([1,1],True),
          item([0,1],responsibility=responsibility),item([1,1],True)]
    for r in rs:r['feedback_components']=list(r['constraint_passes'])
    for mode in ('sequence','counterfactual','shifted'):
        actual=assign_group(rs,[{0:[1,2]}]*4,n_constraints=2,mode=mode)
        reference=binary_assign(rs,[{0:[1,2]}]*4,n_constraints=2,mode=mode)
        for a,b in zip(actual,reference):
            assert math.isclose(a['advantage_pre_whiten'],b['advantage_pre_whiten'],abs_tol=1e-12)
            assert all(math.isclose(x,y,abs_tol=1e-12) for x,y in zip(a['token_advantage_pre_whiten'],b['token_advantage_pre_whiten']))


def test_all_failed_different_excess_has_analytic_signal_and_shifted_control():
    responsibility={0:{'stages':[{'position':0,'weight':1.0}]}}
    rs=[item([0],responsibility=responsibility) for _ in range(4)]
    for r,v in zip(rs,[.25,.75,.25,.75]):r['feedback_components']=[v]
    direct=assign_group(rs,[{0:[1,2]}]*4,n_constraints=1,mode='counterfactual')
    shifted=assign_group(rs,[{0:[1,2]}]*4,n_constraints=1,mode='shifted')
    # Mean .5, population std .25, weight .75; no faithful variation.
    amount=.75*.25/(.25+1e-4)
    assert math.isclose(direct[0]['advantage_pre_whiten'],-amount)
    assert math.isclose(direct[0]['token_advantage_pre_whiten'][1],-4*amount)
    assert direct[1]['credit_applied']==[]
    assert sorted(direct[0]['token_advantage_pre_whiten'])==sorted(shifted[0]['token_advantage_pre_whiten'])
    assert direct[0]['token_advantage_pre_whiten']!=shifted[0]['token_advantage_pre_whiten']
    whiten_batch(direct)
    assert all(math.isclose(sum(x['token_advantage_vector'])/8,x['advantage'],abs_tol=1e-12) for x in direct)


def test_identical_failures_remain_zero_and_N_uses_faithful_only():
    rs=[item([0],responsibility={0:{'stages':[{'position':0,'weight':1.}]}}) for _ in range(4)]
    for r in rs:r['feedback_components']=[.5]
    scored=assign_group(rs,[{0:[1]}]*4,n_constraints=1,mode='counterfactual')
    assert all(x['token_advantage_pre_whiten']==[0.]*8 and x['credit_applied']==[] for x in scored)
    ns=[item([],True),item([],False)]
    for r in ns:r['feedback_components']=[]
    result=assign_group(ns,[{},{}],n_constraints=0,mode='sequence')
    expected=.5/(.5+1e-4)
    assert math.isclose(result[0]['advantage_pre_whiten'],expected)
    assert math.isclose(result[1]['advantage_pre_whiten'],-expected)
