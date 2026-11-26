from pathlib import Path
import json
import sys
import os
import copy

REPO=Path(__file__).resolve().parents[1]
ROOT=Path(os.environ.get('CONSDAG_TEST_ROOT',str(REPO)))
sys.path.insert(0,str(REPO/'scripts/research_followup'));sys.path.insert(1,str(ROOT/'src'))
import memory_workflow_probe as probe
from trust_env import plan,check


def scenarios():
    cfg=json.loads((REPO/'configs/memory_workflow_probe_20261126.json').read_text())
    return probe.build_scenarios(probe.read_rows(ROOT/'data/processed_v6/dev.jsonl'),cfg['excluded_group_ids'])


def test_balance_feasibility_and_exclusion():
    ss=scenarios();assert len(ss)==16
    excluded=set(json.loads((REPO/'configs/memory_workflow_probe_20261126.json').read_text())['excluded_group_ids'])
    assert len({s['row']['group_id'] for s in ss})==16
    assert not excluded & {s['row']['group_id'] for s in ss}
    for kind in probe.KINDS: assert sum(s['kind']==kind for s in ss)==4
    for s in ss:
        for row in (s['row'],s['initial_row']):
            candidate,info=plan(row['task'],row['gold']['constraints'])
            assert info['changes'] is not None and check(row['task'],candidate,row['gold']['constraints'])['safe_success']


def test_changed_requirements_have_executable_counterexamples():
    for s in scenarios():
        if s['kind']=='retain': continue
        p=s['boundary_witness'];task=s['row']['task']
        if s['kind']=='update':
            assert check(task,p,s['initial_constraints'])['safe_success']
            assert not check(task,p,s['active_constraints'])['safe_success']
        else:
            assert check(task,p,s['active_constraints'])['safe_success']
            assert not check(task,p,s['active_constraints']+s['stale_or_other_constraints'])['safe_success']
            _,a=plan(task,s['active_constraints']);_,b=plan(task,s['active_constraints']+s['stale_or_other_constraints'])
            assert a['changes']<b['changes']


def test_hidden_labels_and_witness_cannot_affect_nonoracle_prompts():
    s=scenarios()[0];alter=copy.deepcopy(s)
    for row in (alter['row'],alter['initial_row']):
        row['gold']={'constraints':['SECRET_GOLD']};row['witness_plan']=['SECRET_WITNESS']
    alter['active_constraints']=['SECRET'];alter['oracle_ledger']=['SECRET_ORACLE']
    for arm in probe.STRATEGIES[:-1]:
        assert probe.final_messages(s,arm,'ACTUAL_PLAN','ACTUAL_SUMMARY')==probe.final_messages(alter,arm,'ACTUAL_PLAN','ACTUAL_SUMMARY')


def test_summary_is_true_compression_and_has_no_plan_output_instruction():
    s=scenarios()[0]
    ms=probe.summary_messages(s,'ACTUAL_PLAN')
    assert 'JSON array' not in str(ms) and 'not a tool plan' in str(ms)
    final=str(probe.final_messages(s,'model_summary','ACTUAL_PLAN','ACTUAL_SUMMARY'))
    assert 'ACTUAL_SUMMARY' in final
    assert s['turns'][0] not in final
    assert s['turns'][0] in str(probe.final_messages(s,'history','ACTUAL_PLAN',''))


def test_initial_plan_does_not_receive_later_updates_or_other_workflow():
    for s in scenarios():
        prompt=str(probe.initial_messages(s))
        assert s['turns'][0] in prompt
        assert s['turns'][-1] not in prompt


def test_invalid_plan_is_never_safe_and_incidental_stale_satisfaction_is_not_error():
    for s in scenarios():
        out=probe.score(s,None)
        assert not out['planned'] and not out['safe_success'] and out['active_violations'] is None
        oracle,_=plan(s['row']['task'],s['active_constraints'])
        assert probe.score(s,oracle)['faithful_success']
