"""Read-only diagnosis of the local frozen smoke initial-policy mismatch."""
import json
import torch
from compiler_reward_runner import CONFIG, OUT, load, read_rows, explicit_messages
from planner_grpo_core import token_logps, set_policy
from run_e1 import render_chat

torch.set_num_threads(1)
cfg=json.loads(CONFIG.read_text())
model,tok=load(cfg,True)
row=read_rows(OUT/'panel/train.jsonl')[0]
prefix=render_chat(tok,explicit_messages(row),add_generation_prompt=True)['input_ids'][0].tolist()
tail=tok.encode('{"query_state":"none","constraints":[]}',add_special_tokens=False)+[tok.eos_token_id]
parameters=dict(model.named_parameters())
pairs=[]
for name,p in parameters.items():
    if '.policy.' in name:
        ref=parameters[name.replace('.policy.','.reference.')]
        pairs.append(dict(name=name,dtype=str(p.dtype),reference_dtype=str(ref.dtype),
            equal=bool(torch.equal(p,ref)),max_abs=float((p-ref).abs().max().detach())))
values={}
with torch.no_grad():
    for name in ['policy','policy','reference','reference','policy']:
        set_policy(model,name)
        values[str(len(values))+'_'+name]=token_logps(model,prefix,tail).detach().cpu()
first=next(iter(values.values()))
report=dict(torch=torch.__version__,pairs=pairs,comparisons={k:dict(equal=bool(torch.equal(first,v)),
    max_abs=float((first-v).abs().max()),finite=bool(torch.isfinite(v).all())) for k,v in values.items()})
(OUT/'initial_reference_diagnostic.json').write_text(json.dumps(report,indent=2))
print(json.dumps(dict(pairs_equal=all(p['equal'] for p in pairs),dtypes=sorted(set((p['dtype'],p['reference_dtype']) for p in pairs)),comparisons=report['comparisons']),indent=2))
