"""Compare stored normalized rewards to native-Python replay, no GPU imports."""
from collections import defaultdict
import json
from pathlib import Path
import sys
from reward_separation_objective import assign_group, scale_batch

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'outputs/reward_separation_20261129_v1'
cfg=json.loads((ROOT/'configs/reward_separation_20261129.json').read_text())
maximum=0.;different=0;first=[]

def compare(a,b,path):
    global maximum,different
    if isinstance(a,dict):
        assert set(a)==set(b),path
        for k in a:compare(a[k],b[k],path+'/'+k)
    elif isinstance(a,list):
        assert len(a)==len(b),path
        for i,(x,y) in enumerate(zip(a,b)):compare(x,y,path+'/'+str(i))
    elif a!=b:
        assert isinstance(a,(float,int)) and isinstance(b,(float,int)),path
        maximum=max(maximum,abs(a-b));different+=1
        if len(first)<5:first.append(dict(path=path,saved=a,recomputed=b,delta=a-b))

for arm in cfg['arms']:
    batches=defaultdict(list)
    for line in (OUT/'results'/arm/'rollouts.jsonl').read_text().splitlines():
        r=json.loads(line);batches[r['batch']].append(r)
    for bi,batch in batches.items():
        groups=defaultdict(list)
        for r in batch:groups[r['sample_id']].append(r)
        rebuilt=[]
        for group in groups.values():
            fresh=assign_group(group,[],n_constraints=len(group[0]['constraint_passes']),mode='sequence',
                separation=arm.split('_')[0],epsilon=cfg['advantage_epsilon'])
            for old,new in zip(group,fresh):
                compare({k:old[k] for k in new},new,arm+'/'+str(bi))
                rebuilt.append({**old,**new})
        scale_batch(rebuilt,epsilon=cfg['advantage_epsilon'],enabled=arm.endswith('_whiten'))
        for old,new in zip(batch,rebuilt):
            keys=['advantage','token_advantage_vector','batch_whitening']
            compare({k:old[k] for k in keys},{k:new[k] for k in keys},arm+'/'+str(bi)+'/scale')
result=dict(python=sys.version,maximum_absolute_error=maximum,different_numeric_leaves=different,first=first)
(OUT/('rounding_diagnostic_py'+str(sys.version_info.major)+str(sys.version_info.minor)+'.json')).write_text(json.dumps(result,indent=2))
print(json.dumps(result,indent=2))
