"""Replay contribution 2 outputs with original parser/verifier; never infer completion."""
import argparse
import hashlib
import json
import math
from collections import Counter
from pathlib import Path
import sys
import zipfile
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from common import public_row,read_rows,sha,summarize
from contribution2_memory import ARMS,messages_for,parse_state,state_messages
from contribution2_memory_grpo import outcome_with_types,type_report
from contribution2_rewards import reward_value
from memory_workflow_probe import score
from planner_grpo_core import group_advantages
from audit_planner_learning_readout import original_parser


def main():
    p=argparse.ArgumentParser();p.add_argument('--results',type=Path,default=ROOT/'outputs/contribution2_memory_grpo_20261126/results');a=p.parse_args()
    parse_plan,parser_sha=original_parser()
    receipt=json.loads((a.results.parent/'receipt.json').read_text())
    for name,digest in receipt.items():assert sha(a.results/name)==digest,name
    deployment=json.loads((a.results.parent/'deployment.json').read_text())
    with zipfile.ZipFile(a.results.parent/'run_source_bytes.zip') as archive:
        for name,digest in deployment['source_sha256'].items():
            assert hashlib.sha256(archive.read(name)).hexdigest()==digest,name
    done=json.loads((a.results/'completion.json').read_text())
    assert done['status']=='complete'
    for name,key in [('results.json','results_sha256'),('calls.jsonl','calls_sha256'),('memory/calls.jsonl','memory_calls_sha256')]:assert sha(a.results/name)==done[key]
    protocol=json.loads((a.results/'protocol.json').read_text());cfg=protocol['config']
    assert hashlib.sha256(archive_config_bytes(a.results.parent/'run_source_bytes.zip')).hexdigest()==protocol['config_sha256']
    rows={r['sample_id']:r for n in ('train','dev') for r in read_rows(ROOT/'data/processed_v6'/f'{n}.jsonl')}
    independent=read_rows(ROOT/cfg['independent_panel'])
    assert sha(ROOT/cfg['independent_panel'])==cfg['independent_panel_sha256']
    rows.update({r['sample_id']:r for r in independent})
    prior=ROOT/'outputs/memory_workflow_probe_20261126_v3/results'
    scenarios={s['scenario_id']:s for s in json.loads((prior/'scenarios.json').read_text())}
    old=read_rows(prior/'calls.jsonl')
    drafts={r['scenario_id']:r['raw'] for r in old if r['phase']=='initial_plan'}
    summaries={r['scenario_id']:r['raw'] for r in old if r['phase']=='summary'}
    memory=read_rows(a.results/'memory/calls.jsonl');assert len(memory)==80
    states={r['scenario_id']:r for r in memory if r['phase']=='state'};assert len(states)==16
    for r in memory:
        sid=r['scenario_id'];s=scenarios[sid]
        if r['phase']=='state':
            assert r['messages']==state_messages(s,drafts[sid]) and r['parsed']==parse_state(r['raw'])
        else:
            assert r['messages']==messages_for(s,r['phase'],drafts[sid],summaries[sid],states[sid]['raw'])
            plan=parse_plan(r['raw'],public_row(s['row']))
            assert plan==r['plan'] and score(s,plan)==r['outcome']
    calls=read_rows(a.results/'calls.jsonl');decisions=read_rows(a.results/'decisions.jsonl')
    expected={(sid,arm,'exposed') for sid in protocol['eval_sample_ids'] for arm in cfg['reward_modes']}
    expected|={(sid,arm,'independent') for sid in protocol['independent_sample_ids'] for arm in cfg['reward_modes']+['scalar','matched_sft']}
    key=lambda r:(r['sample_id'],r['arm'],r['cohort'])
    assert len(calls)==len(decisions)==len(expected)==576
    assert {key(r) for r in calls}=={key(r) for r in decisions}==expected
    assert len({key(r) for r in calls})==len(calls)
    for call,decision in zip(calls,decisions):
        assert all(call[k]==decision[k] for k in ('sample_id','arm','cohort'))
        row=rows[call['sample_id']];plan=parse_plan(call['raw'],public_row(row))
        assert plan==decision['plan'] and outcome_with_types(row,plan)==decision['outcome']
    reward_checks={}
    reported=json.loads((a.results/'results.json').read_text())
    for cohort,field,arms in [('exposed','arms',cfg['reward_modes']),('independent','independent_arms',cfg['reward_modes']+['scalar','matched_sft'])]:
        for arm in arms:
            outcomes=[r['outcome'] for r in decisions if r['arm']==arm and r['cohort']==cohort]
            assert summarize(outcomes)==reported[field][arm]
            assert type_report(outcomes)==reported['by_constraint_type' if cohort=='exposed' else 'independent_by_constraint_type'][arm]
    assert reported['memory']['arms']=={arm:summarize([r['outcome'] for r in memory if r['phase']==arm]) for arm in ARMS}
    for mode in cfg['reward_modes']:
        rollout=read_rows(a.results/mode/'rollouts.jsonl');steps=read_rows(a.results/mode/'train_steps.jsonl')
        assert len(rollout)==384 and len(steps)==24
        assert Counter(r['sample_id'] for r in rollout)==Counter({sid:4 for sid in protocol['train_sample_ids']})
        for r in rollout:
            row=rows[r['sample_id']];plan=parse_plan(r['raw'],public_row(row))
            assert plan==r['plan'] and math.isclose(reward_value(row,plan,mode),r['reward'],abs_tol=1e-12)
        for start in range(0,len(rollout),4):
            group=rollout[start:start+4];assert len({r['sample_id'] for r in group})==1
            expected=group_advantages([r['reward'] for r in group],cfg['advantage_epsilon'])
            assert all(math.isclose(a,r['advantage'],abs_tol=1e-12) for a,r in zip(expected,group))
        assert all(math.isfinite(r['loss']) and math.isfinite(r['grad_norm']) for r in steps)
        train=json.loads((a.results/mode/'training.json').read_text())
        assert train['status']=='complete' and train['steps']==24 and train['rollouts']==384 and train['reference_unchanged']
        reward_checks[mode]=dict(rollouts=384,updates=24,advantage_groups=96,reference_unchanged=True)
    result=dict(status='PASS',parser_sha256=parser_sha,receipt_files=len(receipt),source_archive_verified=True,
        memory_messages_and_scores=80,planning_scores=len(calls),reward_checks=reward_checks,
        memory_by_kind={arm:{kind:summarize([r['outcome'] for r in memory if r['phase']==arm and r['kind']==kind])
            for kind in sorted({s['kind'] for s in scenarios.values()})} for arm in ARMS},
        memory_state_format_valid=sum(r['parsed'] is not None for r in states.values()),
        note='JSON validity is not state semantic accuracy. Existing exposed dev diagnostics remain exploratory.')
    (a.results/'audit.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result))


def archive_config_bytes(path):
    with zipfile.ZipFile(path) as archive:
        return archive.read('configs/contribution2_memory_grpo_20261126.json')


if __name__=='__main__':main()
