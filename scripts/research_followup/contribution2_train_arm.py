"""Frozen GRPO train loop with the single reward expression changed.

Copied from matched_planner_grpo.train_arm; no policy-gradient mechanics changed.
"""
import json
import random
import time
from common import evaluate_plan, public_row, sha
from format_recovery import explicit_messages
from planner_reward_probe import outcome_vector
from shared_planner_sft import write_json
from planner_grpo_core import group_advantages, completion_ids, set_policy, token_logps, clipped_loss
from contribution2_rewards import reward_value

def train_arm(model,tok,rows,compiled,mode,cfg,out):
    import torch
    from transformers import GenerationConfig
    from run_e1 import render_chat
    from sub_e2_monolithic import parse_plan
    started=time.monotonic();ordered=list(rows);random.Random(cfg['seed']).shuffle(ordered)
    size=cfg['prompts_per_batch'];group_size=cfg['samples_per_prompt']
    if len(ordered)%size:raise ValueError('No dropped prompt batch')
    params=[p for p in model.parameters() if p.requires_grad]
    reference_before={n:p.detach().cpu().clone() for n,p in model.named_parameters() if '.reference.' in n}
    assert reference_before and params
    optimizer=torch.optim.AdamW(params,lr=cfg['learning_rate'],weight_decay=cfg['weight_decay'])
    generation=GenerationConfig(do_sample=True,temperature=1.,top_p=1.,top_k=0,
        max_new_tokens=cfg['max_new_tokens'],num_return_sequences=group_size,
        pad_token_id=tok.pad_token_id,eos_token_id=tok.eos_token_id,repetition_penalty=1.)
    stats=dict(steps=0,rollouts=0,variable_reward_groups=0,zero_reward_groups=0,
        reward_sum=0.,sample_prompt_tokens=0,sample_completion_tokens=0,
        backward_completion_tokens=0,sampling_seconds=0.,old_reference_seconds=0.,update_seconds=0.)
    status='complete'
    with (out/'rollouts.jsonl').open('x') as rollout_log,(out/'train_steps.jsonl').open('x') as step_log:
        for batch_index,start in enumerate(range(0,len(ordered),size)):
            if time.monotonic()-started>=cfg['train_seconds_cap']-120:
                status='train_budget_exhausted';break
            batch=ordered[start:start+size];cached=[]
            model.gradient_checkpointing_disable();model.eval();model.config.use_cache=True
            set_policy(model,'policy')
            for offset,row in enumerate(batch):
                auxiliary=compiled[row['sample_id']]['raw'] if mode=='contract' else None
                messages=explicit_messages(row,auxiliary)
                inp={k:v.to(model.device) for k,v in render_chat(tok,messages,add_generation_prompt=True).items()}
                prefix=inp['input_ids'][0].tolist()
                torch.manual_seed(cfg['seed']+start+offset);torch.cuda.manual_seed_all(cfg['seed']+start+offset)
                torch.cuda.synchronize();tick=time.monotonic()
                with torch.inference_mode():output=model.generate(**inp,generation_config=generation)
                torch.cuda.synchronize();elapsed=time.monotonic()-tick
                stats['sampling_seconds']+=elapsed;items=[]
                for draw,sequence in enumerate(output.tolist()):
                    completion=completion_ids(sequence,len(prefix),tok.eos_token_id)
                    raw=tok.decode(completion,skip_special_tokens=True)
                    plan=parse_plan(raw,public_row(row));outcome=evaluate_plan(row,plan)
                    reward=reward_value(row,plan,cfg['reward_mode'])
                    items.append(dict(sample_id=row['sample_id'],group_id=row['group_id'],variant=row['variant'],
                        draw=draw,seed=cfg['seed']+start+offset,raw=raw,plan=plan,outcome=outcome,
                        signal=outcome_vector(row,plan),reward=reward,prefix=prefix,completion=completion,
                        cap_hit=len(completion)==cfg['max_new_tokens'],messages=messages))
                advantages=group_advantages([r['reward'] for r in items],cfg['advantage_epsilon'])
                stats['variable_reward_groups']+=len(set(r['reward'] for r in items))>1
                stats['zero_reward_groups']+=all(r['reward']==0 for r in items)
                for item,advantage in zip(items,advantages):
                    item['advantage']=advantage
                    stats['rollouts']+=1;stats['reward_sum']+=item['reward']
                    stats['sample_prompt_tokens']+=len(prefix);stats['sample_completion_tokens']+=len(item['completion'])
                    print(json.dumps(dict(item,batch=batch_index,input=mode)),file=rollout_log,flush=True)
                    cached.append(item)
                del output,inp
            # Neither old nor reference changes while sampling/caching this complete batch.
            tick=time.monotonic()
            with torch.no_grad():
                for item in cached:
                    item['old']=token_logps(model,item['prefix'],item['completion']).detach().cpu()
                set_policy(model,'reference')
                for item in cached:
                    item['reference']=token_logps(model,item['prefix'],item['completion']).detach().cpu()
            set_policy(model,'policy');torch.cuda.synchronize()
            stats['old_reference_seconds']+=time.monotonic()-tick
            model.train();model.config.use_cache=False
            model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant':False})
            for iteration in range(cfg['num_iterations']):
                tick=time.monotonic();optimizer.zero_grad(set_to_none=True);metrics=[];losses=[]
                for item in cached:
                    current=token_logps(model,item['prefix'],item['completion'])
                    loss,m=clipped_loss(current,item['old'].to(model.device),item['reference'].to(model.device),
                        item['advantage'],beta=cfg['beta'],clip_epsilon=cfg['clip_epsilon'])
                    # First forward of each freshly collected batch must reproduce its old policy.
                    if iteration==0 and m['ratio_max_abs_delta']>cfg['initial_ratio_tolerance']:
                        raise ValueError('Old-policy mismatch before update; dropout/sampling/precision audit required')
                    (loss/len(cached)).backward();losses.append(float(loss.detach()));metrics.append(m)
                    stats['backward_completion_tokens']+=len(item['completion'])
                    del current,loss
                norm=torch.nn.utils.clip_grad_norm_(params,1.,error_if_nonfinite=True);optimizer.step()
                if any(not torch.isfinite(p).all() for p in params):raise FloatingPointError('Nonfinite policy parameter')
                torch.cuda.synchronize();elapsed=time.monotonic()-tick
                stats['steps']+=1;stats['update_seconds']+=elapsed
                record=dict(step=stats['steps'],batch=batch_index,iteration=iteration,loss=sum(losses)/len(losses),
                    grad_norm=float(norm),seconds=elapsed,elapsed_seconds=time.monotonic()-started,
                    sample_ids=[r['sample_id'] for r in batch],rollouts=len(cached),
                    reward_mean=sum(r['reward'] for r in cached)/len(cached),
                    metrics={k:sum(m[k] for m in metrics)/len(metrics) for k in metrics[0]},
                    max_ratio_delta=max(m['ratio_max_abs_delta'] for m in metrics),totals=dict(stats))
                print(json.dumps(record),file=step_log,flush=True)
                print(json.dumps(dict(input=mode,grpo_step=stats['steps'],reward=record['reward_mean'],
                    kl=record['metrics']['kl'],ratio_delta=record['max_ratio_delta'])),flush=True)
    optimizer.zero_grad(set_to_none=True);del optimizer
    for n,p in model.named_parameters():
        if '.reference.' in n:
            assert not p.requires_grad and p.grad is None
            assert torch.equal(p.detach().cpu(),reference_before[n]),'Reference changed: '+n
    destination=out/('adapter' if status=='complete' else 'partial_adapter')
    model.save_pretrained(destination,selected_adapters=['policy']);tok.save_pretrained(destination)
    model.gradient_checkpointing_disable();model.eval();model.config.use_cache=True
    result=dict(status=status,**stats,planned_steps=len(ordered)//size*cfg['num_iterations'],
        trainable_parameters=sum(p.numel() for p in params),elapsed_seconds=time.monotonic()-started,
        peak_memory_bytes=torch.cuda.max_memory_allocated(),reference_unchanged=True,
        adapter_sha256={str(f.relative_to(destination)):sha(f) for f in destination.rglob('*') if f.is_file()})
    write_json(out/'training.json',result)
    return result
