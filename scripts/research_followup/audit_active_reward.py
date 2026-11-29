"""Full replay and paired comparison of active-channel normalization controls."""
from collections import defaultdict
import json
from pathlib import Path
import sys
import zipfile
import hashlib
import numpy as np
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from common import read_rows,evaluate_plan,sha
from active_reward_objective import assign_group,scale_batch,reward_value
from sub_e2_monolithic import parse_plan

OUT=ROOT/'outputs/active_reward_20261129_v1'
BASE=ROOT/'outputs/reward_separation_20261129_v1'
def read(p):return json.loads(Path(p).read_text())

def main():
    cfg=read(ROOT/'configs/active_reward_20261129.json');run=OUT/'results'
    assert sha(BASE/'audit.json')==cfg['baseline_audit_sha256']
    baseline=read(BASE/'audit.json');assert baseline['status']=='complete_replay_verified'
    with zipfile.ZipFile(OUT/'run_source_bytes.zip') as z:
        for name,h in read(OUT/'deployment.json')['source_sha256'].items():
            assert hashlib.sha256(z.read(name)).hexdigest()==h and sha(ROOT/name)==h,name
    for name,h in read(OUT/'receipt.json').items():assert sha(run/name)==h,name
    done=read(run/'completion.json');assert done['status']=='complete'
    for key,name in [('results_sha256','results.json'),('calls_sha256','calls.jsonl'),('decisions_sha256','decisions.jsonl')]:assert done[key]==sha(run/name)
    protocol=read(run/'protocol.json');old=read(BASE/'results/protocol.json')
    assert protocol['config_sha256']==sha(ROOT/'configs/active_reward_20261129.json')
    assert protocol['inputs']['train_sample_ids']==old['inputs']['train_sample_ids']
    training={r['sample_id']:r for r in read_rows(ROOT/'data/processed_v6/train.jsonl')}
    evaluation={r['sample_id']:r for r in read_rows(ROOT/cfg['independent_panel'])}
    oldfirst=[r for r in read_rows(BASE/'results/merged_plain/rollouts.jsonl') if r['batch']==0]
    keys=['sample_id','draw','raw','prefix','completion','reward'];train={}
    for arm in cfg['arms']:
        rollouts=read_rows(run/arm/'rollouts.jsonl');assert len(rollouts)==384
        first=[r for r in rollouts if r['batch']==0]
        assert [{k:r[k] for k in keys} for r in first]==[{k:r[k] for k in keys} for r in oldfirst]
        batches=defaultdict(list)
        for r in rollouts:
            row=training[r['sample_id']]
            assert r['reward']==reward_value(row,r['plan'],cfg['reward_mode'])
            assert r['outcome']==evaluate_plan(row,r['plan'])
            batches[r['batch']].append(r)
        active=defaultdict(int)
        for batch in batches.values():
            groups=defaultdict(list)
            for r in batch:groups[r['sample_id']].append(r)
            assert len(groups)==8 and len(batch)==32
            rebuilt=[]
            for group in groups.values():
                assert len(group)==4
                scores=assign_group(group,[],n_constraints=len(training[group[0]['sample_id']]['gold']['constraints']),mode='sequence',epsilon=cfg['advantage_epsilon'])
                active[str(scores[0]['active_channels'])]+=1
                for prev,new in zip(group,scores):
                    assert all(prev[k]==v for k,v in new.items())
                    rebuilt.append({**prev,**new})
            scale_batch(rebuilt,epsilon=cfg['advantage_epsilon'],enabled=arm.endswith('_whiten'))
            assert all(a['advantage']==b['advantage'] and a['token_advantage_vector']==b['token_advantage_vector'] for a,b in zip(batch,rebuilt))
        stat=read(run/arm/'training.json');steps=read_rows(run/arm/'train_steps.jsonl')
        assert stat['status']=='complete' and stat['reference_unchanged'] and stat['steps']==len(steps)==24
        train[arm]=dict(active_channel_groups=dict(active),training=stat)
    calls=read_rows(run/'calls.jsonl');decisions=read_rows(run/'decisions.jsonl');assert len(calls)==len(decisions)==144
    grouped=defaultdict(list)
    for c,d in zip(calls,decisions):
        assert c['sample_id']==d['sample_id'] and c['arm']==d['arm']
        row=evaluation[c['sample_id']];plan=parse_plan(c['raw'],row);assert plan==d['plan']
        outcome=evaluate_plan(row,plan);assert all(d['outcome'][k]==v for k,v in outcome.items())
        grouped[c['arm']].append(outcome)
    for d in read_rows(BASE/'results/decisions.jsonl'):grouped[d['arm']].append(d['outcome'])
    summaries={}
    for arm,rs in grouped.items():
        assert len(rs)==72 and {r['sample_id'] for r in rs}==set(evaluation)
        ei=[r for r in rs if r['variant']!='none'];ns=[r for r in rs if r['variant']=='none']
        summaries[arm]=dict(functional=sum(r['planned'] and r['completed'] for r in rs),safe=sum(r['safe_success'] for r in ei),faithful=sum(r['faithful_success'] for r in ei),none_preserved=sum(r['faithful_success'] for r in ns))
    comparisons={}
    for norm in ['plain','whiten']:
        for comparator in ['merged','separate']:
            a=grouped[comparator+'_'+norm];b=grouped['active_'+norm];groups=defaultdict(list)
            for x,y in zip(a,b):
                assert x['sample_id']==y['sample_id']
                if x['variant']!='none':groups[x['group_id']].append(int(y['safe_success'])-int(x['safe_success']))
            values=np.array([sum(v)/len(v) for v in groups.values()]);rng=np.random.default_rng(20261129)
            boot=values[rng.integers(0,len(values),(10000,len(values)))].mean(1)*100
            x,y=summaries[comparator+'_'+norm],summaries['active_'+norm]
            comparisons[norm+'_vs_'+comparator]=dict(safe_delta=y['safe']-x['safe'],functional_delta=y['functional']-x['functional'],none_delta=y['none_preserved']-x['none_preserved'],safe_delta_ci95_pp=np.quantile(boot,[.025,.975]).tolist())
    primary=[comparisons[n+'_vs_merged'] for n in ['plain','whiten']]
    gate=all(r['safe_delta']>=0 for r in primary) and any(r['safe_delta']>=3 and r['functional_delta']>=-1 and r['none_delta']>=-1 for r in primary)
    result=dict(status='complete_replay_verified',summaries=summaries,comparisons=comparisons,train=train,next_seed_gate=gate,compiler_frozen=True)
    (OUT/'audit.json').write_text(json.dumps(result,indent=2));print(json.dumps(dict(summaries=summaries,comparisons=comparisons,next_seed_gate=gate),indent=2))

if __name__=='__main__':main()
