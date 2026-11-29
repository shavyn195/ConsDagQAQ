"""Read and recompute a nonfinal snapshot without changing the running experiment."""
import json
from manage_structure_supplement import connect, command, ROOT
from manage_server_compiler_v4 import NEW_PY, REMOTE, RESULT, LOCAL

CODE = '''
import json, sys, hashlib, subprocess
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
root = Path(REMOTE)
sys.path.insert(0,str(root/'scripts/research_followup'))
sys.path.insert(0,str(root/'src'))
from audit_compiler_reward import record, summarize
out = root/RESULT
reg = json.loads((out/'registration.json').read_text())
for name,digest in reg['source_sha256'].items():
    assert hashlib.sha256((root/name).read_bytes()).hexdigest() == digest,name
panel = {}
for split in reg['config']['eval_splits']:
    for line in (out/'panel'/(split+'.jsonl')).read_text().splitlines():
        row=json.loads(line);panel[row['sample_id']]=(split,row)
text=(out/'results/calls.jsonl').read_text()
calls=[json.loads(line) for line in text.splitlines() if line]
arms=defaultdict(list)
for call in calls: arms[call['arm']].append(call)
result=dict(utc=datetime.now(timezone.utc).isoformat(),final=False,eval_calls=len(calls),evaluations={},training={})
for arm,calls in arms.items():
    complete=len(calls)==216 and {c['sample_id'] for c in calls}==set(panel)
    value=dict(calls=len(calls),complete=complete)
    if complete:
        records=[dict(split=panel[c['sample_id']][0],**record(panel[c['sample_id']][1],c['raw'])) for c in calls]
        value['all']=summarize(records)
        value['splits']={s:summarize([r for r in records if r['split']==s]) for s in reg['config']['eval_splits']}
    result['evaluations'][arm]=value
for arm in reg['config']['arms']:
    dest=out/'results'/arm
    value={}
    p=dest/'training.json'
    if p.exists():value['training']=json.loads(p.read_text())
    p=dest/'train_steps.jsonl'
    if p.exists():
        steps=[json.loads(l) for l in p.read_text().splitlines()]
        value['steps']=len(steps)
        value['last_update']=({k:steps[-1][k] for k in ['step','loss','grad_norm','elapsed_seconds','reward_mean']} if steps else None)
    p=dest/'rollouts.jsonl'
    if p.exists():
        rollouts=[json.loads(l) for l in p.read_text().splitlines()]
        groups=defaultdict(list)
        for r in rollouts:groups[r['sample_id']].append(r)
        value['rollouts']=len(rollouts)
        value['signal']={
            'complete_groups':sum(len(g)==4 for g in groups.values()),
            'F_variable_groups':sum(len({r['signal']['functional'] for r in g})>1 for g in groups.values()),
            'C_variable_groups':sum(len({r['signal']['semantic'] for r in g})>1 for g in groups.values()),
            'raw_variable_groups':sum(len({r['raw'] for r in g})>1 for g in groups.values())}
    if value:result['training'][arm]=value
result['state']=json.loads((out/'results/state.json').read_text())
result['gpu']=subprocess.check_output(['nvidia-smi','--query-gpu=timestamp,utilization.gpu,memory.used','--format=csv,noheader'],text=True)
result['audit_exists']=(out/'audit.json').exists()
if result['audit_exists']:
    result['audit']=json.loads((out/'audit.json').read_text())
    result['final']=result['audit']['status']=='complete_replay_verified' and (out/'sampling_audit.json').exists()
print(json.dumps(result))
'''

if __name__ == '__main__':
    with connect() as client:
        result=json.loads(command(client,[NEW_PY,'-c',
            'REMOTE='+repr(REMOTE)+'\nRESULT='+repr(RESULT)+'\n'+CODE]))
    (LOCAL/'progress_readout.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    compact={k:result[k] for k in ['utc','final','eval_calls','state','gpu','audit_exists']}
    compact['evaluations']={k:{n:v[n] for n in ['calls','complete','all'] if n in v} for k,v in result['evaluations'].items()}
    compact['training']={k:{n:v[n] for n in ['steps','rollouts','signal'] if n in v} for k,v in result['training'].items()}
    if 'audit' in result:compact['comparisons']=result['audit']['comparisons'];compact['next_seed_gate']=result['audit']['next_seed_gate']
    print(json.dumps(compact,indent=2))
