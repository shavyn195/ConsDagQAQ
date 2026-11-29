"""Check fixed data order and unchanged signal math before starting GPU work."""
import ast
import json
from pathlib import Path
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from common import read_rows,sha
from compiler_early_sft import order_ids,order_sha


def main():
    import torch
    cfg=json.loads((ROOT/'configs/compiler_early_sft_20261129_v1.json').read_text())
    rows=read_rows(ROOT/cfg['data'])
    assert sha(ROOT/cfg['data'])==cfg['train_sha256'] and len(rows)==12000
    ids=order_ids(rows,cfg)
    assert len(ids)==512 and len(set(ids))==512
    assert order_sha(ids)==cfg['expected_order_prefix_sha256']
    old=ast.parse((Path(__file__).parent/'compiler_signal_probe.py').read_text())
    new=ast.parse((Path(__file__).parent/'compiler_early_signal_probe.py').read_text())
    funcs=lambda tree:{n.name:ast.dump(n,include_attributes=False) for n in tree.body if isinstance(n,ast.FunctionDef)}
    a,b=funcs(old),funcs(new)
    checked=[n for n in a if n!='main']
    assert all(a[n]==b[n] for n in checked)
    # Analytic scalar objective x^2: instrumentation must leave identical optimizer steps.
    x=torch.nn.Parameter(torch.tensor([2.]));y=torch.nn.Parameter(torch.tensor([2.]))
    first=torch.optim.AdamW([x],lr=.01);second=torch.optim.AdamW([y],lr=.01)
    count=[];handle=second.register_step_post_hook(lambda opt,args,kwargs:count.append(len(count)+1))
    for _ in range(3):
        for p,opt in [(x,first),(y,second)]:
            opt.zero_grad();p.square().sum().backward();opt.step()
        assert torch.equal(x,y)
    handle.remove();assert count==[1,2,3]
    # The inherited training path must stop at the registered optimizer count.
    from run_e1 import train_lora
    import run_e1
    from transformers import Qwen3Config,Qwen3ForCausalLM
    import argparse
    original_render=run_e1.render_chat;original_target=run_e1.target_json
    original_adamw=torch.optim.AdamW
    tracked=[]
    class TinyTokenizer:
        eos_token='eos'
        def __call__(self,*args,**kwargs):return {'input_ids':[4,5,2]}
    def instrumented(*args,**kwargs):
        opt=original_adamw(*args,**kwargs)
        opt.register_step_post_hook(lambda opt,args,kwargs:tracked.append(1))
        return opt
    run_e1.render_chat=lambda *args,**kwargs:{'input_ids':torch.tensor([[1,3]])}
    run_e1.target_json=lambda row:'target'
    original_messages=run_e1.chat_messages
    run_e1.chat_messages=lambda row:[]
    torch.optim.AdamW=instrumented
    try:
        model=Qwen3ForCausalLM(Qwen3Config(vocab_size=16,hidden_size=8,intermediate_size=16,
            num_hidden_layers=1,num_attention_heads=2,num_key_value_heads=1,head_dim=4))
        args=argparse.Namespace(lora_rank=2,lora_alpha=4,max_seq_len=32,learning_rate=.001,
            seed=42,gradient_accumulation_steps=2,epochs=1,smoke_train_steps=2,_t0=0)
        model=train_lora(model,TinyTokenizer(),[{} for _ in range(8)],args)
        assert len(tracked)==2
        assert any(torch.count_nonzero(p)>0 for n,p in model.named_parameters() if 'lora_B' in n)
    finally:
        run_e1.render_chat=original_render;run_e1.target_json=original_target
        run_e1.chat_messages=original_messages;torch.optim.AdamW=original_adamw
    result=dict(status='PASS',ordered_rows=512,order_sha256=order_sha(ids),
        inherited_probe_functions_unchanged=checked,optimizer_hook_preserves_updates=True,
        actual_early_stop_steps=2,scope='CPU data/order/mathematical and tiny-model checks; no GPU performance claim')
    out=ROOT/'outputs/compiler_early_sft_20261129_v1_local';out.mkdir(exist_ok=True)
    (out/'cpu_preflight.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result))


if __name__=='__main__':main()
