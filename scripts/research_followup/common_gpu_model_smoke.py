"""Real-model CUDA check, same model/adapter/row and explicit sampling on both hosts."""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from planner_grpo_core import token_logps,set_policy,clipped_loss
from compiler_policy_loader import load_policy_reference
from compiler_sampling_contract import checked_generation,SAMPLING_OVERRIDES
from require_common_runtime import verify_runtime


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--model',type=Path,required=True);parser.add_argument('--adapter',type=Path,required=True)
    parser.add_argument('--row',type=Path,required=True);parser.add_argument('--runtime-lock',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    # Caller must hold this project's GPU lock for this bounded process.
    import os
    assert os.environ.get('CONSDAG_PARITY_LOCK_HELD')=='1'
    import torch
    from transformers import AutoModelForCausalLM,AutoTokenizer
    from run_e1 import chat_messages,render_chat
    runtime=verify_runtime(args.runtime_lock)
    torch.set_num_threads(1);torch.manual_seed(20261129);torch.cuda.manual_seed_all(20261129)
    torch.backends.cuda.matmul.allow_tf32=False;torch.backends.cudnn.allow_tf32=False
    assert torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    tok=AutoTokenizer.from_pretrained(args.model,local_files_only=True)
    base=AutoModelForCausalLM.from_pretrained(args.model,local_files_only=True,torch_dtype=torch.bfloat16,device_map='cuda',attn_implementation='sdpa')
    model=load_policy_reference(base,args.adapter);model.eval();model.config.use_cache=True
    row=json.loads(args.row.read_text(encoding='utf8'))
    inp={k:v.to(model.device) for k,v in render_chat(tok,chat_messages(row),add_generation_prompt=True).items()}
    prefix=inp['input_ids'][0].tolist()
    generation,effective=checked_generation(model,tok,dict(max_new_tokens=16,samples_per_prompt=2))
    with torch.inference_mode():
        gen=model.generate(**inp,generation_config=generation,**SAMPLING_OVERRIDES,
            return_dict_in_generate=True,output_scores=True,output_logits=True)
    # At unit temperature with no filtering, sampling scores must equal raw logits.
    deltas=[float((a-b).abs().max()) for a,b in zip(gen.scores,gen.logits)]
    assert all(d==0 for d in deltas),deltas
    tail=tok.encode('{"query_state":"none","constraints":[]}',add_special_tokens=False)+[tok.eos_token_id]
    with torch.no_grad():
        old=token_logps(model,prefix,tail).detach()
        set_policy(model,'reference');reference=token_logps(model,prefix,tail).detach()
    assert torch.equal(old,reference)
    set_policy(model,'policy')
    before={n:p.detach().cpu().clone() for n,p in model.named_parameters() if p.requires_grad or '.reference.' in n}
    model.train();model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant':False})
    loss,metrics=clipped_loss(token_logps(model,prefix,tail),old,reference,1.,beta=.04,clip_epsilon=.2)
    assert metrics['ratio_max_abs_delta']<=.05
    optimizer=torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],lr=1e-5)
    loss.backward();norm=torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad],1.,error_if_nonfinite=True)
    optimizer.step();changed=0
    for n,p in model.named_parameters():
        if '.reference.' in n:assert torch.equal(before[n],p.detach().cpu()) and p.grad is None
        elif p.requires_grad:changed+=not torch.equal(before[n],p.detach().cpu())
    assert changed>0
    result=dict(status='PASS',runtime=runtime,model_hash=sha(args.model/'model.safetensors'),
        adapter_hash=sha(args.adapter/'adapter_model.safetensors'),tokenizer_hash=sha(args.model/'tokenizer.json'),
        row_hash=sha(args.row),prefix_ids=prefix,tail_ids=tail,effective_generation=effective,
        sampled_tokens=gen.sequences[:,len(prefix):].tolist(),raw_logits_score_max_difference=max(deltas),
        initial_reference_equal=True,reference_unchanged=True,changed_tensors=changed,
        teacher_logps=old.cpu().tolist(),loss=float(loss.detach()),gradient_norm=float(norm),
        peak_cuda_bytes=torch.cuda.max_memory_allocated(),gpu=torch.cuda.get_device_name(0))
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(result,indent=2))
    print(json.dumps({k:result[k] for k in ['status','gpu','changed_tensors','raw_logits_score_max_difference','peak_cuda_bytes']}),flush=True)

if __name__=='__main__':main()
