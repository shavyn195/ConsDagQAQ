"""Tiny Qwen3 runtime behavior check; CPU by default, no downloaded weights.

The protocol compares invariants and declared tolerances, not cross-platform
random floating-point bit identity. CUDA execution requires an external lock.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import sys
import traceback


SEED = 314159
# Set before inspecting any output. Generated scores and generated raw logits
# use the very same forward pass and must be exactly equal without processors.
# A separate full-prefix forward may choose different kernels than generation.
TOLERANCES = {
    'generated_score_vs_same_forward_logit': {'atol': 0., 'rtol': 0.},
    'independent_forward_bfloat16': {'atol': 0.005, 'rtol': 0.001},
    'independent_forward_float32': {'atol': 1e-5, 'rtol': 1e-5},
    'saved_and_loaded_adapter_parameters': {'atol': 0., 'rtol': 0.},
    'frozen_parameters_after_update': {'atol': 0., 'rtol': 0.},
}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tensor_summary(tensor):
    t = tensor.detach().cpu().contiguous()
    values = t.double()
    return dict(shape=list(t.shape), dtype=str(t.dtype),
        sha256=hashlib.sha256(t.view(__import__('torch').uint8).numpy().tobytes()).hexdigest(),
        sum=float(values.sum()), mean=float(values.mean()),
        l2=float(values.square().sum().sqrt()), min=float(values.min()), max=float(values.max()))


def parameter_digest(items):
    h = hashlib.sha256()
    for name, tensor in sorted(items.items()):
        h.update(name.encode());h.update(tensor_summary(tensor)['sha256'].encode())
    return h.hexdigest()


def run_case(device, dtype, destination):
    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import GenerationConfig, Qwen3Config, Qwen3ForCausalLM
    from compiler_policy_loader import load_policy_reference
    from planner_grpo_core import set_policy, token_logps, clipped_loss

    destination.mkdir(parents=True,exist_ok=False)
    torch.manual_seed(SEED)
    cfg = Qwen3Config(vocab_size=32, hidden_size=16, intermediate_size=32,
        num_hidden_layers=1, num_attention_heads=2, num_key_value_heads=2,
        head_dim=8, max_position_embeddings=64, bos_token_id=1,
        eos_token_id=31, pad_token_id=0, attention_dropout=0.)
    cfg._attn_implementation = 'eager'
    base = Qwen3ForCausalLM(cfg)
    base_weights = {n:p.detach().cpu().clone() for n,p in base.state_dict().items()}
    base.to(device=device, dtype=dtype)
    original = get_peft_model(base, LoraConfig(r=2,lora_alpha=4,
        target_modules=['q_proj','v_proj'],lora_dropout=0.,bias='none',task_type='CAUSAL_LM'))
    # Nonzero fp32 LoRA A/B fixture makes a lossy bf16 reload observable.
    # The fixture is seeded on CPU before any device copy.
    torch.manual_seed(SEED + 1)
    with torch.no_grad():
        for name,p in original.named_parameters():
            if 'lora_' in name:
                p.copy_(torch.randn(p.shape,dtype=torch.float32,device='cpu').to(device)*0.03)
    original.eval()
    prompt = torch.tensor([[1,5,8,7]],dtype=torch.long,device=device)
    with torch.no_grad():
        baseline_logits = original(input_ids=prompt,attention_mask=torch.ones_like(prompt),use_cache=False).logits.detach().clone()
    adapter = destination/'initial_adapter'
    original.save_pretrained(adapter)
    del original, base

    reloaded_base = Qwen3ForCausalLM(cfg)
    reloaded_base.load_state_dict(base_weights,strict=True)
    reloaded_base.to(device=device,dtype=dtype)
    model = load_policy_reference(reloaded_base,adapter)
    model.eval()
    params=dict(model.named_parameters())
    pairs=[(name,p,params[name.replace('.policy.','.reference.')])
           for name,p in params.items() if '.policy.' in name]
    assert pairs and all(torch.equal(p,r) for _,p,r in pairs)
    with torch.no_grad():
        policy_logits=model(input_ids=prompt,attention_mask=torch.ones_like(prompt),use_cache=False).logits.detach().clone()
        set_policy(model,'reference')
        reference_logits=model(input_ids=prompt,attention_mask=torch.ones_like(prompt),use_cache=False).logits.detach().clone()
    assert torch.equal(baseline_logits,policy_logits), 'Loaded policy differs from original saved-adapter model'
    assert torch.equal(policy_logits,reference_logits), 'Initial policy/reference behavior differs'
    set_policy(model,'policy')

    # Recreate nontrivial upstream model defaults to exercise the known trap.
    model.generation_config=GenerationConfig(bos_token_id=1,eos_token_id=31,
        pad_token_id=0,do_sample=True,temperature=.6,top_p=.95,top_k=20,
        transformers_version='4.51.0')
    model.base_model.model.generation_config=model.generation_config
    requested=GenerationConfig(do_sample=True,temperature=1.,top_p=1.,top_k=0,
        max_new_tokens=3,num_return_sequences=2,bos_token_id=1,eos_token_id=31,
        pad_token_id=0,repetition_penalty=1.)
    effective,_=model._prepare_generation_config(requested,temperature=1.,top_p=1.,top_k=0)
    assert (effective.temperature,effective.top_p,effective.top_k)==(1.,1.,0)
    torch.manual_seed(SEED + 2)
    if device.type=='cuda':torch.cuda.manual_seed_all(SEED + 2)
    with torch.no_grad():
        generated=model.generate(input_ids=prompt,attention_mask=torch.ones_like(prompt),
            generation_config=requested,temperature=1.,top_p=1.,top_k=0,
            return_dict_in_generate=True,output_scores=True,output_logits=True)
    assert generated.scores and len(generated.scores)==len(generated.logits)
    raw_score_diffs=[];forward_diffs=[]
    tolerance=TOLERANCES['independent_forward_bfloat16' if dtype==torch.bfloat16 else 'independent_forward_float32']
    for step,(scores,logits) in enumerate(zip(generated.scores,generated.logits)):
        assert torch.isfinite(scores).all() and torch.isfinite(logits).all()
        # Same forward, with no processor/warper: an analytical identity.
        assert torch.equal(scores,logits), 'Actual generation scores were warped or truncated'
        raw_score_diffs.append(float((scores-logits).abs().max()))
        prefix=generated.sequences[:,:prompt.shape[1]+step]
        with torch.no_grad():
            plain=model(input_ids=prefix,attention_mask=torch.ones_like(prefix),use_cache=False).logits[:,-1,:].float()
        torch.testing.assert_close(scores,plain,**tolerance)
        forward_diffs.append(float((scores-plain).abs().max()))

    before={n:p.detach().cpu().clone() for n,p in model.named_parameters()}
    prefix=[1,5,8,7];tail=[9,11,31]
    with torch.no_grad():
        old=token_logps(model,prefix,tail).detach()
        set_policy(model,'reference');reference=token_logps(model,prefix,tail).detach()
    assert torch.equal(old,reference)
    set_policy(model,'policy');model.train()
    trainable=[p for p in model.parameters() if p.requires_grad]
    assert trainable and all('.policy.' in n for n,p in model.named_parameters() if p.requires_grad)
    optimizer=torch.optim.AdamW(trainable,lr=1e-3,weight_decay=0.)
    loss,metrics=clipped_loss(token_logps(model,prefix,tail),old,reference,1.,beta=.04,clip_epsilon=.2)
    assert metrics['ratio_max_abs_delta']==0., 'Dropout-free initial ratio must be one'
    loss.backward()
    norm=torch.nn.utils.clip_grad_norm_(trainable,1.,error_if_nonfinite=True)
    assert float(norm)>0
    optimizer.step()
    changed=[]
    for name,p in model.named_parameters():
        assert torch.isfinite(p).all()
        if '.policy.' in name:
            if not torch.equal(p.detach().cpu(),before[name]):changed.append(name)
        else:
            assert torch.equal(p.detach().cpu(),before[name]),'Frozen tensor changed: '+name
            assert p.grad is None and not p.requires_grad,'Frozen tensor received gradients: '+name
    assert changed,'Policy did not update'
    model.eval()
    with torch.no_grad():
        after=token_logps(model,prefix,tail).detach()
        set_policy(model,'reference');reference_after=token_logps(model,prefix,tail).detach()
    assert torch.equal(reference_after,reference)
    assert not torch.equal(after,old),'Policy weights changed but the test behavior did not'
    return dict(status='PASS',device=str(device),dtype=str(dtype),seed=SEED,
        parameter_count=sum(p.numel() for p in model.parameters()),adapter_pairs=len(pairs),
        source_policy_reference_parameters_exact=True,baseline_policy_logits_exact=True,
        initial_policy_reference_logits_exact=True,reference_parameters_and_behavior_unchanged=True,
        base_parameters_unchanged=True,changed_policy_tensors=changed,
        effective_generation_config={k:getattr(effective,k) for k in ['do_sample','temperature','top_p','top_k','max_new_tokens','num_return_sequences']},
        generated_token_ids=generated.sequences.detach().cpu().tolist(),
        score_vs_same_forward_max_abs=raw_score_diffs,
        score_vs_independent_forward_max_abs=forward_diffs,
        loss=float(loss.detach()),gradient_norm=float(norm),initial_update_metrics=metrics,
        numeric_summary=dict(initial_logits=tensor_summary(policy_logits),
            initial_token_logps=tensor_summary(old),updated_token_logps=tensor_summary(after),
            policy_logp_max_change=float((after-old).abs().max())),
        base_fixture_sha256=parameter_digest(base_weights),
        initial_adapter_sha256={p.name:sha(p) for p in adapter.iterdir() if p.is_file()})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--device',choices=['cpu','cuda'],default='cpu')
    parser.add_argument('--dtype',choices=['auto','bfloat16','float32'],default='auto')
    args=parser.parse_args()
    assert not args.output.exists(),'Preserve existing report'
    args.output.parent.mkdir(parents=True,exist_ok=True)
    if args.device=='cpu':os.environ['CUDA_VISIBLE_DEVICES']=''
    import torch
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    device=torch.device(args.device)
    report=dict(started_utc=datetime.now(timezone.utc).isoformat(),python=sys.version,
        platform=platform.platform(),packages={name:importlib.metadata.version(name) for name in
            ['torch','transformers','peft','tokenizers','accelerate','numpy','safetensors']},
        cuda_build=torch.version.cuda,requested_device=args.device,requested_dtype=args.dtype,
        tolerances=TOLERANCES,
        tolerance_rationale='Same-forward no-op and frozen tensors require exact equality; independent prefix forward permits predeclared bf16/fp32 kernel rounding only. Hashes are provenance, not cross-platform equality gates.',
        source_sha256={name:sha(Path(__file__).with_name(name)) for name in
            ['test_common_runtime_parity.py','compiler_policy_loader.py','planner_grpo_core.py']},
        attempts=[])
    try:
        if device.type=='cuda':
            assert torch.cuda.is_available(),'CUDA unavailable'
            report['cuda_device']=torch.cuda.get_device_name(device)
        candidate=torch.float32 if args.dtype=='float32' else torch.bfloat16
        if args.dtype=='auto' and device.type=='cuda' and not torch.cuda.is_bf16_supported():
            report['dtype_fallback']='CUDA device reports bf16 unsupported';candidate=torch.float32
        try:
            result=run_case(device,candidate,args.output.with_suffix('').with_name(args.output.stem+'_assets')/str(candidate).split('.')[-1])
        except RuntimeError as exc:
            text=str(exc).lower()
            unsupported=any(s in text for s in ['not implemented','unsupported','not support'])
            if not (args.dtype=='auto' and device.type=='cpu' and candidate==torch.bfloat16 and unsupported):raise
            report['attempts'].append(dict(dtype='bfloat16',status='unsupported',error=str(exc)))
            result=run_case(device,torch.float32,args.output.with_suffix('').with_name(args.output.stem+'_assets')/'float32')
        report.update(status='PASS',result=result)
    except Exception as exc:
        report.update(status='FAIL',error=repr(exc),traceback=traceback.format_exc())
    report['completed_utc']=datetime.now(timezone.utc).isoformat()
    with args.output.open('x',encoding='utf8') as f:json.dump(report,f,indent=2)
    print(json.dumps(report,indent=2))
    if report['status']!='PASS':raise SystemExit(1)


if __name__=='__main__':main()
