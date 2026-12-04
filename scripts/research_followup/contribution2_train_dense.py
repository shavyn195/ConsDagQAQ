"""Continuous resource feedback probe; original runner preserved.

Per-component group standardization and common scalar batch whitening precede
the same PPO loop. This is not an official GDPO reproduction.
"""
import json
import random
import statistics
from pathlib import Path
import time
from common import evaluate_plan, public_row, sha
from format_recovery import explicit_messages
from planner_reward_probe import outcome_vector
from shared_planner_sft import write_json
from planner_grpo_core import group_advantages, completion_ids, set_policy, token_logps, clipped_loss
from contribution2_rewards import reward_value
from contribution2_dense_feedback import assign_group, whiten_batch, feedback_components
from contribution2_coupled_credit import counterfactual_responsibility, role_token_spans, token_advantages


def train_arm(model,tok,rows,compiled,mode,cfg,out,credit_mode='sequence'):
    import torch
    from transformers import GenerationConfig
    from run_e1 import render_chat
    from sub_e2_monolithic import parse_plan
    from trust_env import check
    if credit_mode not in ('sequence','counterfactual','shifted'):
        raise ValueError('Unknown credit mode: '+credit_mode)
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
        localized_constraints=0,credit_anchor_misses=0,credit_zero_signal_groups=0,
        credit_zero_signal_constraints=0,
        counterfactual_seconds=0.,credit_assignment_seconds=0.,batch_whitening_fallbacks=0,
        feedback_seconds=0.,feedback_reward_sum=0.,reward_sum=0.,sample_prompt_tokens=0,sample_completion_tokens=0,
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
                    constraints=row['gold']['constraints']
                    if plan is None:
                        passes=[0]*len(constraints)
                    else:
                        checked=check(row['task'],plan,constraints)
                        passes=[int(index not in checked['violations']) for index in range(len(constraints))]
                    feedback_tick=time.monotonic()
                    feedback=feedback_components(row['task'],plan,constraints)
                    shaped=(.75*sum(feedback)/len(feedback)+.25*int(outcome['faithful_success'])
                            if feedback else float(outcome['faithful_success']))
                    stats['feedback_seconds']+=time.monotonic()-feedback_tick
                    credit_tick=time.monotonic()
                    responsibility=(counterfactual_responsibility(row['task'],plan,constraints)
                                    if credit_mode!='sequence' else {})
                    stats['counterfactual_seconds']+=time.monotonic()-credit_tick
                    items.append(dict(sample_id=row['sample_id'],group_id=row['group_id'],variant=row['variant'],
                        draw=draw,seed=cfg['seed']+start+offset,raw=raw,plan=plan,outcome=outcome,
                        signal=outcome_vector(row,plan),constraint_passes=passes,
                        responsibility=responsibility,feedback_components=feedback,feedback_reward=shaped,
                        reward=reward,prefix=prefix,completion=completion,
                        cap_hit=len(completion)==cfg['max_new_tokens'],messages=messages))
                group_rewards=[r['reward'] for r in items]
                advantages=group_advantages(group_rewards,cfg['advantage_epsilon'])
                tick=time.monotonic()
                spans=[role_token_spans(tok,item['completion'],item['plan']) for item in items]
                scores=assign_group(items,spans,n_constraints=len(row['gold']['constraints']),
                                    mode=credit_mode,epsilon=cfg['advantage_epsilon'])
                for item,score in zip(items,scores):
                    item.update(score)
                    stats['localized_constraints']+=len(score['credit_applied'])
                    stats['credit_zero_signal_constraints']+=sum(
                        not any(score['component_advantages'][index] != other['component_advantages'][index]
                                for other in scores) for index in item['responsibility'])
                stats['credit_assignment_seconds']+=time.monotonic()-tick
                if len(set(r['reward'] for r in items))==1:
                    stats['credit_zero_signal_groups']+=1
                stats['variable_reward_groups']+=len(set(r['reward'] for r in items))>1
                stats['zero_reward_groups']+=all(r['reward']==0 for r in items)
                for item,advantage in zip(items,advantages):
                    item['scalar_grpo_advantage']=advantage
                    stats['rollouts']+=1;stats['reward_sum']+=item['reward'];stats['feedback_reward_sum']+=item['feedback_reward']
                    stats['sample_prompt_tokens']+=len(prefix);stats['sample_completion_tokens']+=len(item['completion'])
                    item.update(batch=batch_index,input=mode)
                    cached.append(item)
                del output,inp
            if batch_index == 0:
                source=__import__('common').read_rows(Path(cfg['baseline_results'])/'counterfactual/rollouts.jsonl')[:32]
                keys=('sample_id','draw','raw','prefix','completion','reward','messages')
                assert [{k:x[k] for k in keys} for x in cached]==[{k:x[k] for k in keys} for x in source], 'Initial raw samples changed'
            whiten_batch(cached,epsilon=cfg['advantage_epsilon'])
            stats['batch_whitening_fallbacks']+=cached[0]['batch_whitening']['neutral_fallback']
            for item in cached:
                print(json.dumps(item),file=rollout_log,flush=True)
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
                    token_advantage=item.get('token_advantage_vector')
                    if token_advantage is not None:
                        token_advantage=torch.tensor(token_advantage,device=model.device,dtype=current.dtype)
                    else:
                        token_advantage=item['advantage']
                    loss,m=clipped_loss(current,item['old'].to(model.device),item['reference'].to(model.device),
                        token_advantage,beta=cfg['beta'],clip_epsilon=cfg['clip_epsilon'])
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
                    feedback_reward_mean=sum(r['feedback_reward'] for r in cached)/len(cached),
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
