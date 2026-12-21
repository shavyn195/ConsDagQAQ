"""Audited single-card CC-OPD reproduction with local Qwen checkpoints.

This follows the upstream sampled-token OPD/LOO code path, but records the
substituted model/data setting explicitly. It is a reproduction probe, not a
claim of the paper's 7-benchmark table.
"""
from __future__ import annotations
import argparse, gc, hashlib, json, pathlib, random, sys, time
import numpy as np
import torch
from transformers import AutoTokenizer, AutoModelForCausalLM, set_seed
from peft import LoraConfig, get_peft_model, PeftModel

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'code'))
sys.path.insert(0, str(ROOT / 'training' / 'scripts'))
from prepare_hir16k import load_raw_rows, normalize_row
from dataclasses import dataclass
import re
@dataclass(frozen=True)
class Job:
    sample_index:int; rubric_index:int; total_rubrics:int; selected_count:int; scale:float; instruction:str
def build_jobs(full, criteria, step):
    jobs=[]
    for i,c in enumerate(criteria):
        pos=full.find(c)
        if pos<0: raise ValueError('criterion not found')
        cf=(full[:pos]+full[pos+len(c):]).strip()
        cf=re.sub(r' {2,}',' ',cf); cf=re.sub(r'\n{3,}','\n\n',cf)
        jobs.append(Job(0,i,len(criteria),len(criteria),1.,cf))
    return jobs
def build_cf(jobs,response,tok):
    ins=[]; masks=[]
    for j in jobs:
        ids=tok.apply_chat_template([{'role':'user','content':j.instruction}],add_generation_prompt=True,return_tensors='pt')[0]
        inp=torch.cat([ids,response[0].detach().cpu()])
        ins.append(inp); masks.append(torch.ones_like(inp))
    maxn=max(len(x) for x in ins); I=[]; M=[]
    for x,m in zip(ins,masks):
        pad=maxn-len(x); I.append(torch.nn.functional.pad(x,(pad,0),value=tok.pad_token_id)); M.append(torch.nn.functional.pad(m,(pad,0),value=0))
    return torch.stack(I),torch.stack(M)
def aggregate(full,cf,jobs,mask):
    delta=torch.zeros_like(full)
    for i,j in enumerate(jobs): delta[0]+=j.scale*(full[0]-cf[i])
    return delta*mask
def advantage(data,cc):
    out=data['ref_log_prob']-data['old_log_probs']
    if cc: out=out+2*data['cc_delta_log_probs'].clamp(-5,5)
    return out
def policy_loss(old,new,adv,mask):
    ratio=torch.exp(new-old); return (-ratio*adv*mask).sum()/mask.sum()

def dump(p, x):
    p.parent.mkdir(parents=True, exist_ok=True); p.write_text(json.dumps(x, ensure_ascii=False, indent=2), encoding='utf8')

def sha(p):
    h=hashlib.sha256();
    with open(p,'rb') as f:
        for b in iter(lambda:f.read(4*1024*1024), b''): h.update(b)
    return h.hexdigest()

def prompt_ids(tok, text, device='cuda'):
    return tok.apply_chat_template([{'role':'user','content':text}], add_generation_prompt=True, return_tensors='pt').to(device)

def log_probs(model, ids, mask, response):
    first=mask.bool().any(dim=0).nonzero(as_tuple=False)[0,0].item()
    if first: ids, mask = ids[:,first:], mask[:,first:]
    positions=(mask.long().cumsum(-1)-1).clamp_min(0)
    out=model(input_ids=ids, attention_mask=mask, position_ids=positions, use_cache=False)
    n=response.shape[-1]
    logits=out.logits[:,-n-1:-1].float()
    lp=-torch.nn.functional.cross_entropy(logits.flatten(0,1), response.flatten(), reduction='none').reshape_as(response)
    del out, logits
    return lp

class Batch: pass

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--student', type=pathlib.Path, default=ROOT.parents[2]/'models/Qwen3-0.6B')
    ap.add_argument('--teacher', type=pathlib.Path, default=ROOT.parents[2]/'models/Qwen3-1.7B')
    ap.add_argument('--data', type=pathlib.Path, default=ROOT/'data/prepared/hir16k_train.jsonl')
    ap.add_argument('--out', type=pathlib.Path, default=ROOT/'runs/local_qwen3_repro_v1')
    ap.add_argument('--steps', type=int, default=80)
    ap.add_argument('--holdout', type=int, default=32)
    args=ap.parse_args(); args.out.mkdir(parents=True, exist_ok=False)
    torch.set_num_threads(4); set_seed(42); random.seed(42)
    rows=[]
    for i,line in enumerate(args.data.read_text(encoding='utf8').splitlines()):
        row=json.loads(line); criteria=row['extra_info']['criteria']; full=row['extra_info']['full_instruction']
        if 1 <= len(criteria) <= 8 and all(isinstance(x,str) and x.strip() for x in criteria) and all(full.count(x)==1 for x in criteria):
            rows.append(row)
    random.Random(42).shuffle(rows)
    train, hold = rows[:args.steps], rows[args.steps:args.steps+args.holdout]
    tok=AutoTokenizer.from_pretrained(args.student, local_files_only=True)
    if tok.pad_token_id is None: tok.pad_token_id=tok.eos_token_id
    manifest={'status':'running','scope':'upstream CC-OPD mechanism reproduction on public HIR-16K with local Qwen3 checkpoints','student':str(args.student),'teacher':str(args.teacher),'data':str(args.data),'steps_per_arm':args.steps,'holdout':len(hold),'arms':['opd','loo'],'seed':42,'lr':2e-6,'prompt_cap':1024,'response_cap':96,'source_commit':(ROOT/'UPSTREAM_COMMIT.txt').read_text().strip(),'source_sha':{str(p.relative_to(ROOT)):sha(p) for p in [ROOT/'code/verl/trainer/ppo/core_algos.py',ROOT/'code/verl/trainer/ppo/cc_opd.py']},'limitations':['single-card HF rollout rather than paper Ray/vLLM','Qwen3-0.6B/1.7B substituted for paper models','public HIR bullet prompts rather than teacher-aligned inline prompts','80-step probe; not the paper 1,500/3,000-step training']}
    dump(args.out/'manifest.json',manifest)
    ref=AutoModelForCausalLM.from_pretrained(args.teacher, local_files_only=True, torch_dtype=torch.bfloat16, attn_implementation='sdpa').to('cuda').eval(); ref.requires_grad_(False)
    results={}
    for arm in ['opd','loo']:
        set_seed(42); torch.cuda.reset_peak_memory_stats(); start=time.time()
        model=AutoModelForCausalLM.from_pretrained(args.student, local_files_only=True, torch_dtype=torch.bfloat16, attn_implementation='sdpa').to('cuda')
        model=get_peft_model(model,LoraConfig(r=8,lora_alpha=16,lora_dropout=0.,target_modules=['q_proj','v_proj'],bias='none',task_type='CAUSAL_LM'))
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant':False}); model.enable_input_require_grads(); model.config.use_cache=False
        params=[p for p in model.parameters() if p.requires_grad]; opt=torch.optim.AdamW(params,lr=2e-6)
        arm_dir=args.out/arm; arm_dir.mkdir(); logs=[]
        for step,row in enumerate(train):
            model.eval(); full=row['extra_info']['full_instruction']; ids=prompt_ids(tok,full)
            with torch.no_grad():
                all_ids=model.generate(ids,attention_mask=torch.ones_like(ids),do_sample=True,temperature=1.,top_p=1.,top_k=0,max_new_tokens=96,pad_token_id=tok.pad_token_id)
                response=all_ids[:,ids.shape[-1]:]; mask=torch.ones_like(response,dtype=torch.float32)
                old=log_probs(model,all_ids,torch.ones_like(all_ids),response).detach(); ref_lp=log_probs(ref,all_ids,torch.ones_like(all_ids),response).detach()
                delta=torch.zeros_like(old); jobs=[]; diag={}
                if arm=='loo':
                    jobs=build_jobs(full,row['extra_info']['criteria'],step)
                    cf_ids,cf_mask=build_cf(jobs,response,tok)
                    cf_lp=torch.cat([log_probs(ref,cf_ids[j:j+1].to('cuda'),cf_mask[j:j+1].to('cuda'),response) for j in range(len(jobs))])
                    delta=aggregate(ref_lp,cf_lp,jobs,mask)
                data={'old_log_probs':old,'ref_log_prob':ref_lp,'cc_delta_log_probs':delta}
                adv=advantage(data,arm=='loo')
                expected=ref_lp-old+(2*delta.clamp(-5,5) if arm=='loo' else 0)
                if not torch.allclose(adv,expected,atol=1e-6): raise AssertionError('upstream advantage mismatch')
            model.train(); opt.zero_grad(set_to_none=True); lp=log_probs(model,all_ids,torch.ones_like(all_ids),response)
            loss=policy_loss(old,lp,adv.detach(),mask); loss.backward(); norm=torch.nn.utils.clip_grad_norm_(params,1.)
            if not torch.isfinite(loss) or not torch.isfinite(norm) or norm<=0: raise ArithmeticError('invalid update')
            opt.step(); rec={'step':step+1,'id':row['extra_info']['id'],'loss':float(loss.detach()),'grad_norm':float(norm),'tokens':int(response.numel()),'loo_jobs':len(jobs),'cc_delta_abs_mean':float(delta.abs().mean()) if delta.numel() else 0.0,'seconds':time.time()-start}; logs.append(rec)
            if (step+1)%10==0: dump(arm_dir/'steps.json',logs); print(json.dumps({'arm':arm,**rec}),flush=True)
            del lp,loss,all_ids,response,old,ref_lp,adv,data,delta
        dump(arm_dir/'steps.json',logs); model.eval(); inspections=[]
        with torch.inference_mode():
            for row in hold:
                ids=prompt_ids(tok,row['extra_info']['full_instruction']); gen=model.generate(ids,attention_mask=torch.ones_like(ids),do_sample=False,max_new_tokens=96,pad_token_id=tok.pad_token_id); inspections.append({'id':row['extra_info']['id'],'response':tok.decode(gen[0,ids.shape[-1]:],skip_special_tokens=True)})
        dump(arm_dir/'holdout_outputs.json',inspections); model.save_pretrained(arm_dir/'adapter'); tok.save_pretrained(arm_dir/'adapter'); results[arm]={'steps':len(logs),'mean_loss':float(np.mean([x['loss'] for x in logs])),'mean_cc_delta_abs':float(np.mean([x['cc_delta_abs_mean'] for x in logs])),'peak_mib':torch.cuda.max_memory_allocated()/2**20,'holdout_outputs':len(inspections)}
        del opt,params,model; gc.collect(); torch.cuda.empty_cache()
    results['comparison']={'loo_minus_opd_mean_cc_delta_abs':results['loo']['mean_cc_delta_abs']-results['opd']['mean_cc_delta_abs'],'mechanism_signal_nonzero':results['loo']['mean_cc_delta_abs']>0}; dump(args.out/'results.json',results); manifest.update(status='PASS',results=results); dump(args.out/'manifest.json',manifest); dump(args.out/'completion.json',{'status':'PASS','scope':manifest['scope'],'results':results})

if __name__=='__main__': main()
