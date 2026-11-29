"""Replay compiler outputs, rewards and advantages; compare all final models."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys
import numpy as np
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from common import read_rows,sha
from compiler_reward_components import parse_plan,evaluate_plan,outcome_vector,reward_value
from compiler_reward_objective import assign_group
from reward_separation_objective import scale_batch
from run_e1 import core_key,constraint_key

OUT=ROOT/'outputs/compiler_reward_separation_20261129_v1'


def counts(row, parsed, key):
    pred=Counter(key(c) for c in parsed['constraints']) if parsed is not None else Counter()
    gold=Counter(key(c) for c in row['gold']['constraints'])
    tp=sum((pred & gold).values())
    return [tp,sum(pred.values())-tp,sum(gold.values())-tp]


def f1(values):
    tp,fp,fn=values
    return 2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else 1.


def record(row,raw):
    parsed=parse_plan(raw)
    return dict(sample_id=row['sample_id'],group_id=row['group_id'],variant=row['variant'],
        core=counts(row,parsed,core_key),strict=counts(row,parsed,constraint_key),
        state_correct=parsed is not None and parsed['query_state']==row['gold']['query_state'],
        record_exact=parsed is not None and parsed['query_state']==row['gold']['query_state'] and counts(row,parsed,constraint_key)[1:]==[0,0],
        none_false_alarm=row['variant']=='none' and parsed is not None and bool(parsed['constraints']),
        malformed=parsed is None,outcome=evaluate_plan(row,parsed))


def summarize(rows):
    ei=[r for r in rows if r['variant']!='none'];ns=[r for r in rows if r['variant']=='none']
    return dict(n=len(rows),core_micro_f1=f1(np.array([r['core'] for r in rows]).sum(0)),
        strict_micro_f1=f1(np.array([r['strict'] for r in rows]).sum(0)),
        functional=sum(r['outcome']['completed'] for r in rows),state_correct=sum(r['state_correct'] for r in rows),
        record_exact=sum(r['record_exact'] for r in rows),malformed=sum(r['malformed'] for r in rows),
        constrained_n=len(ei),safe=sum(r['outcome']['safe_success'] for r in ei),
        faithful=sum(r['outcome']['faithful_success'] for r in ei),none_n=len(ns),
        none_false_alarm=sum(r['none_false_alarm'] for r in ns),none_preserved=sum(r['outcome']['faithful_success'] for r in ns))


def main():
    reg=json.loads((OUT/'registration.json').read_text());cfg=reg['config'];run=OUT/'results'
    for kind in ['source_sha256','data_sha256','model_sha256','adapter_sha256']:
        for name,digest in reg[kind].items():assert sha(ROOT/name)==digest,name
    for name,digest in reg['panel_sha256'].items():assert sha(OUT/'panel'/name)==digest
    done=json.loads((run/'completion.json').read_text());assert done['status']=='complete'
    assert sha(run/'calls.jsonl')==done['calls_sha256']
    training={r['sample_id']:r for r in read_rows(OUT/'panel/train.jsonl')}
    train_stats={};first=[]
    for arm in cfg['arms']:
        rollouts=read_rows(run/arm/'rollouts.jsonl');assert len(rollouts)==384
        batches=defaultdict(list)
        for r in rollouts:
            row=training[r['sample_id']]
            assert parse_plan(r['raw'])==r['plan']
            assert r['signal']==outcome_vector(row,r['plan'])
            assert r['outcome']==evaluate_plan(row,r['plan'])
            assert r['reward']==reward_value(row,r['plan'],cfg['reward_mode'])
            batches[r['batch']].append(r)
        fv=cv=both=0
        for batch in batches.values():
            groups=defaultdict(list)
            for r in batch:groups[r['sample_id']].append(r)
            assert len(batch)==32 and len(groups)==8
            rebuilt=[]
            for group in groups.values():
                assert len(group)==4
                fresh=assign_group(group,[],n_constraints=1,mode='sequence',epsilon=cfg['advantage_epsilon'],separation=arm.split('_')[0])
                for old,new in zip(group,fresh):
                    assert all(old[k]==v for k,v in new.items())
                    rebuilt.append({**old,**new})
                f=len({r['functional_reward'] for r in fresh})>1;c=len({r['constraint_reward'] for r in fresh})>1
                fv+=f;cv+=c;both+=f and c
            scale_batch(rebuilt,epsilon=cfg['advantage_epsilon'],enabled=arm.endswith('_whiten'))
            assert all(a['advantage']==b['advantage'] and a['token_advantage_vector']==b['token_advantage_vector'] for a,b in zip(batch,rebuilt))
        steps=read_rows(run/arm/'train_steps.jsonl');summary=json.loads((run/arm/'training.json').read_text())
        assert summary['status']=='complete' and summary['reference_unchanged'] and len(steps)==summary['steps']==24
        first.append([{k:r[k] for k in ['sample_id','draw','raw','prefix','completion','reward']} for r in batches[0]])
        train_stats[arm]=dict(function_variable_groups=fv,constraint_variable_groups=cv,both_variable_groups=both,training=summary)
    assert all(v==first[0] for v in first)
    panel={r['sample_id']:(s,r) for s in cfg['eval_splits'] for r in read_rows(OUT/'panel'/(s+'.jsonl'))}
    calls=read_rows(run/'calls.jsonl');assert len(calls)==1080
    records=defaultdict(list)
    for call in calls:
        split,row=panel[call['sample_id']];assert split==call['split']
        assert call['parsed']==parse_plan(call['raw']) and call['outcome']==evaluate_plan(row,call['parsed'])
        assert call['signal']==outcome_vector(row,call['parsed'])
        records[call['arm']].append(dict(split=split,**record(row,call['raw'])))
    summaries={}
    for arm in ['sft']+cfg['arms']:
        rows=records[arm];assert len(rows)==216 and {r['sample_id'] for r in rows}==set(panel)
        summaries[arm]={'all':summarize(rows),**{s:summarize([r for r in rows if r['split']==s]) for s in cfg['eval_splits']}}
    comparisons={}
    for norm in ['plain','whiten']:
        a,b=records['merged_'+norm],records['separate_'+norm]
        assert [r['sample_id'] for r in a]==[r['sample_id'] for r in b]
        groups=sorted({r['group_id'] for r in a})
        ac=np.array([np.array([r['core'] for r in a if r['group_id']==g]).sum(0) for g in groups])
        bc=np.array([np.array([r['core'] for r in b if r['group_id']==g]).sum(0) for g in groups])
        rng=np.random.default_rng(20261129);d=[]
        for _ in range(10000):
            idx=rng.integers(0,len(groups),len(groups));d.append(f1(bc[idx].sum(0))-f1(ac[idx].sum(0)))
        sa,sb=summaries['merged_'+norm]['all'],summaries['separate_'+norm]['all']
        split_d={s:summaries['separate_'+norm][s]['core_micro_f1']-summaries['merged_'+norm][s]['core_micro_f1'] for s in cfg['eval_splits']}
        comparisons[norm]=dict(core_f1_delta=sb['core_micro_f1']-sa['core_micro_f1'],ci95=np.quantile(d,[.025,.975]).tolist(),
            functional_delta=sb['functional']-sa['functional'],none_false_alarm_delta=sb['none_false_alarm']-sa['none_false_alarm'],split_deltas=split_d)
    gate=all(c['core_f1_delta']>=0 for c in comparisons.values()) and any(c['core_f1_delta']>=.02 and c['functional_delta']>=-2 and c['none_false_alarm_delta']<=1 and min(c['split_deltas'].values())>=-.02 for c in comparisons.values())
    result=dict(status='complete_replay_verified',summaries=summaries,comparisons=comparisons,next_seed_gate=gate,train=train_stats,
        compiler_updated=True,exposure='fixed subset of previously exposed v5 splits')
    (OUT/'audit.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    print(json.dumps(dict(summaries=summaries,comparisons=comparisons,next_seed_gate=gate),indent=2))


if __name__=='__main__':main()
