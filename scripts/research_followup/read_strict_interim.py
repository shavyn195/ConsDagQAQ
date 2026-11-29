"""Read-only replay of fully evaluated strict-reward arms while the queue runs."""
import json
from datetime import datetime, timezone
from manage_strict_control import LOCAL, RESULT
from manage_structure_supplement import connect, command
from manage_server_compiler_early128_v1 import REMOTE, NEW_PY

CODE = r'''
import sys,json,hashlib,subprocess
from pathlib import Path
from collections import defaultdict
from datetime import datetime,timezone
import numpy as np
root=Path(REMOTE)
sys.path.insert(0,str(root/'scripts/research_followup'))
sys.path.insert(0,str(root/'src'))
from common import sha,read_rows
from audit_compiler_reward import record,summarize
from compiler_strict_control import verify_parent
from compiler_strict_reward import strict_signal,strict_reward,strict_semantic_f1
from compiler_reward_components import parse_plan,outcome_vector,evaluate_plan
from compiler_reward_objective import assign_group
from reward_separation_objective import scale_batch
from audit_compiler_sampling_v3 import audit_sampling
reg_parent=verify_parent()
out=root/RESULT
reg=json.loads((out/'registration.json').read_text());cfg=reg['config']
for n,h in reg['additions_sha256'].items():assert sha(root/n)==h,n
assert sha(out/'registered_additions.zip')==reg['additions_archive_sha256']
parent=root/'outputs/compiler_reward_separation_20261129_early128_v1'
assert sha(parent/'results/calls.jsonl')==reg['parent_calls_sha256']
rows={r['sample_id']:r for p in (out/'panel').glob('*.jsonl') for r in read_rows(p)}
for p in (out/'panel').glob('*.jsonl'):assert sha(p)==reg_parent['panel_sha256'][p.name]
# Snapshot a growing file only through the last complete newline.
raw=(out/'results/calls.jsonl').read_bytes();prefix=raw[:raw.rfind(bytes([10]))+1]
calls=[json.loads(line) for line in prefix.splitlines()]
oldcalls=read_rows(parent/'results/calls.jsonl')
byarm=defaultdict(list);old=defaultdict(list)
for r in calls:byarm[r['arm']].append(r)
for r in oldcalls:old[r['arm']].append(r)
assert len(byarm['sft'])==216
calibration={r['sample_id']:r['raw'] for r in byarm['sft']}=={r['sample_id']:r['raw'] for r in old['sft']}
first=read_rows(parent/'results/separate_plain/rollouts.jsonl')[:32]
first_fields=['sample_id','draw','raw','prefix','completion']
summaries={};comparisons={};training={}
for arm in ['sft']+cfg['arms']:
 if len(byarm[arm])!=216:continue
 assert len({r['sample_id'] for r in byarm[arm]})==216
 if arm!='sft':
  dest=out/'results'/arm;t=json.loads((dest/'training.json').read_text())
  assert t['status']=='complete' and t['reference_unchanged']
  steps=read_rows(dest/'train_steps.jsonl');assert len(steps)==t['steps']==24
  items=read_rows(dest/'rollouts.jsonl');assert len(items)==384
  assert [{k:r[k] for k in first_fields} for r in items[:32]]==[{k:r[k] for k in first_fields} for r in first]
  batches=defaultdict(list)
  for item in items:
   row=rows[item['sample_id']]
   assert item['plan']==parse_plan(item['raw'])
   assert item['signal']==strict_signal(row,item['plan'])
   assert item['reward']==strict_reward(row,item['plan'],cfg['reward_mode'])
   assert item['outcome']==evaluate_plan(row,item['plan'])
   assert item['constraint_passes']==[strict_semantic_f1(row,item['plan'])]
   batches[item['batch']].append(item)
  for batch in batches.values():
   groups=defaultdict(list)
   for item in batch:groups[item['sample_id']].append(item)
   assert len(batch)==32 and len(groups)==8
   rebuilt=[]
   for group in groups.values():
    assert len(group)==4
    scores=assign_group(group,[],n_constraints=1,mode='sequence',epsilon=cfg['advantage_epsilon'],separation=arm.split('_')[0])
    for item,score in zip(group,scores):
     assert all(item[k]==v for k,v in score.items())
     rebuilt.append(dict(item,**score))
   scale_batch(rebuilt,epsilon=cfg['advantage_epsilon'],enabled=arm.endswith('_whiten'))
   assert all(a['advantage']==b['advantage'] and a['token_advantage_vector']==b['token_advantage_vector'] for a,b in zip(batch,rebuilt))
  training[arm]=dict(steps=t['steps'],rollouts=t['rollouts'],seconds=t['elapsed_seconds'],sample_completion_tokens=t['sample_completion_tokens'],last_step_kl=steps[-1]['metrics']['kl'])
 records=[];baseline=[]
 for source,dest in [(byarm[arm],records),(old[arm],baseline)]:
  for item in source:
   row=rows[item['sample_id']];rebuilt=record(row,item['raw'])
   assert rebuilt['outcome']==item['outcome']
   assert item['parsed']==parse_plan(item['raw']) and item['signal']==outcome_vector(row,item['parsed'])
   dest.append(rebuilt)
 a,b=summarize(baseline),summarize(records)
 summaries[arm]=dict(new_strict_reward=b,old_core_reward=a)
 if arm!='sft':
  assert [r['sample_id'] for r in baseline]==[r['sample_id'] for r in records]
  groups=sorted({r['group_id'] for r in records})
  idx=np.random.default_rng(20261130).integers(0,len(groups),(10000,len(groups)))
  comparison={k+'_delta':b[k]-a[k] for k in ['functional','safe','faithful','none_false_alarm','none_preserved']}
  for metric in ['core','strict']:
   boot=[]
   for records_i in [baseline,records]:
    counts=np.array([np.array([r[metric] for r in records_i if r['group_id']==g]).sum(0) for g in groups])
    v=counts[idx].sum(1);n=2*v[:,0];d=n+v[:,1]+v[:,2]
    boot.append(np.divide(n,d,out=np.ones_like(n,dtype=float),where=d!=0))
   comparison[metric+'_f1_delta']=b[metric+'_micro_f1']-a[metric+'_micro_f1']
   comparison[metric+'_ci95']=np.quantile(boot[1]-boot[0],[.025,.975]).tolist()
  comparisons[arm]=comparison
result=dict(status='partial_completed_arms_replay_verified',utc=datetime.now(timezone.utc).isoformat(),
 sft_exact_calibration=calibration,call_snapshot_sha256=hashlib.sha256(prefix).hexdigest(),
 calls_by_arm={k:len(v) for k,v in byarm.items()},summaries=summaries,comparisons=comparisons,training=training,
 sampling=audit_sampling(out,require_complete=False),
 gpu=subprocess.check_output(['nvidia-smi','--query-gpu=timestamp,utilization.gpu,memory.used','--format=csv,noheader'],text=True),
 failure=json.loads((out/'failure.json').read_text()) if (out/'failure.json').exists() else None)
print(json.dumps(result))
'''


if __name__ == '__main__':
    with connect() as client:
        raw=command(client,[NEW_PY,'-c','REMOTE='+repr(REMOTE)+'\nRESULT='+repr(RESULT)+'\n'+CODE])
    result=json.loads(raw)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    path=LOCAL/('interim_'+stamp+'.json')
    with path.open('x',encoding='utf8') as handle:
        json.dump(result,handle,indent=2)
    print(json.dumps(dict(receipt=str(path),**result)))
