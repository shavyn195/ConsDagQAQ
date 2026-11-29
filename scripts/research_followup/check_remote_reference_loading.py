"""CPU-only precision diagnostic; no running job or GPU state is modified."""
import json
from pathlib import Path
from manage_reward_separation import REMOTE, LOCAL
from manage_structure_supplement import connect, command, PYTHON

CODE = r'''
import json,sys,tempfile,torch,peft
from pathlib import Path
from safetensors.torch import load_file
from peft import LoraConfig,get_peft_model
from transformers import Qwen3Config,Qwen3ForCausalLM
root=Path(REMOTE)
sys.path.insert(0,str(root/'scripts/research_followup'))
from planner_grpo_core import load_policy_reference
torch.set_num_threads(1)
cfg=json.loads((root/'configs/reward_separation_20261129.json').read_text())
saved=load_file(str(Path(cfg['memory_adapter'])/'adapter_model.safetensors'))
stats={'saved_dtypes':sorted({str(x.dtype) for x in saved.values()}),
 'saved_tensors':len(saved),'tensors_changed_by_bf16':sum(not torch.equal(x,x.bfloat16().to(x.dtype)) for x in saved.values()),
 'maximum_bf16_roundtrip_error':max(float((x-x.bfloat16().to(x.dtype)).abs().max()) for x in saved.values())}
tc=Qwen3Config(vocab_size=32,hidden_size=16,intermediate_size=32,num_hidden_layers=1,num_attention_heads=2,num_key_value_heads=2,head_dim=8)
with tempfile.TemporaryDirectory(prefix='consdag_reference_cpu_') as tmp:
 initial=get_peft_model(Qwen3ForCausalLM(tc).bfloat16(),LoraConfig(r=2,lora_alpha=4,target_modules=['q_proj','v_proj'],task_type='CAUSAL_LM'))
 with torch.no_grad():
  for n,p in initial.named_parameters():
   if 'lora_' in n:p.normal_(0,.03)
 initial.save_pretrained(tmp)
 loaded=load_policy_reference(Qwen3ForCausalLM(tc).bfloat16(),Path(tmp))
 ps=dict(loaded.named_parameters())
 pairs=[(p,ps[n.replace('.policy.','.reference.')]) for n,p in ps.items() if '.policy.' in n]
 stats.update(tiny_loader_pairs=len(pairs),tiny_loader_equal=all(torch.equal(a,b) for a,b in pairs),
  tiny_max_error=max(float((a-b).abs().max()) for a,b in pairs),peft=peft.__version__,torch=torch.__version__)
stats['first_step_kl']={}
for arm in cfg['arms']:
 f=root/'results'/arm/'train_steps.jsonl'
 if f.exists() and f.stat().st_size:
  row=json.loads(f.open().readline());stats['first_step_kl'][arm]=row['metrics']['kl']
print(json.dumps(stats))
'''

if __name__=='__main__':
    with connect() as client:
        result=json.loads(command(client,['env','CUDA_VISIBLE_DEVICES=','OMP_NUM_THREADS=1',PYTHON,'-c','REMOTE='+repr(REMOTE)+'\n'+CODE]))
    (LOCAL/'reference_loading_cpu_diagnostic.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))
