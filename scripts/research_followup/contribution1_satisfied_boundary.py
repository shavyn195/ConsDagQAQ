"""Paired resource-world intervention with frozen queries and planner weights."""
from copy import deepcopy
from collections import defaultdict
import argparse
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
from common import read_rows,sha,public_row,evaluate_plan,summarize
from format_recovery import explicit_messages
from run_e1 import chat_messages,strict_parse
from trust_env import default_plan,check,plan,normalize_constraint

CONDITIONS=('original','relevant_reduced','irrelevant_reduced')
SALT='resource-already-satisfied-boundary-20261127:'


def write_json(path,value):
    Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')


def build_panel(rows,excluded_groups):
    """Gold type defines eligibility, never a prediction or success score."""
    groups=defaultdict(list)
    for r in rows:groups[r['group_id']].append(r)
    selected=[]
    for ctype in ('budget','deadline'):
        eligible=[g for g,rs in groups.items() if g not in excluded_groups and
                  any(r['variant']=='explicit' and len(r['gold']['constraints'])==1 and r['gold']['constraints'][0]['type']==ctype for r in rs)]
        selected.extend(sorted(eligible,key=lambda g:hashlib.sha256((SALT+g).encode()).digest())[:12])
    assert len(selected)==24
    panel=[];manifest=[]
    for group in selected:
        siblings=groups[group];assert sorted(r['variant'] for r in siblings)==['explicit','implicit','none']
        e=next(r for r in siblings if r['variant']=='explicit');c=e['gold']['constraints'][0]
        ctype=c['type'];field='cost_cny' if ctype=='budget' else 'duration_min'
        other='duration_min' if ctype=='budget' else 'cost_cny'
        bound=c['params']['max_total_cost_cny'] if ctype=='budget' else c['params']['max_duration_hours']*60
        base=default_plan(e['task']);total=sum(e['task']['tools'][r][field] for r in base)
        assert total>bound>0
        for row in siblings:
            assert row['task']==e['task']
            if row['variant']!='none':
                assert len(row['gold']['constraints'])==1 and row['gold']['constraints'][0]['type']==ctype
                assert row['gold']['constraints'][0]['params']==c['params']
            for condition in CONDITIONS:
                changed=deepcopy(row); changed.pop('generation_witness',None)
                if condition!='original':
                    attr=field if condition=='relevant_reduced' else other
                    numerator=bound if condition=='relevant_reduced' else 1
                    denominator=2*total if condition=='relevant_reduced' else 2
                    for spec in changed['task']['tools'].values():
                        v=spec[attr];spec[attr]=max(1,math.floor(v*numerator/denominator)) if v>0 else 0
                # Keep zero/positive costs and the public paid/free catalogue aligned.
                assert all((v['cost_cny']>0)==(row['task']['tools'][k]['cost_cny']>0) for k,v in changed['task']['tools'].items())
                assert changed['query']==row['query'] and changed['gold']==row['gold'] and changed['catalog']==row['catalog']
                assert chat_messages(public_row(changed))==chat_messages(public_row(row))
                witness,info=plan(changed['task'],changed['gold']['constraints'])
                assert witness is not None
                satisfied=check(changed['task'],default_plan(changed['task']),changed['gold']['constraints'])['safe_success']
                assert satisfied==(condition=='relevant_reduced' or row['variant']=='none')
                if condition=='relevant_reduced':assert info['changes']==0 and witness==default_plan(changed['task'])
                changed['witness_plan']=witness
                panel.append(dict(row=changed,condition=condition,resource_type=ctype,source_sample_id=row['sample_id']))
        manifest.append(dict(group_id=group,type=ctype,bound=bound,original_default_total=total,
                             relevant_scale=[bound,2*total],irrelevant_scale=[1,2]))
    return panel,dict(salt=SALT,groups=manifest,excluded_groups=sorted(excluded_groups),selection_uses_predictions=False)


def default_gate(row,compiler_raw):
    """Inherited public contract validation; no gold and no semantic guarantee."""
    value=strict_parse(compiler_raw)
    if value is None or any(normalize_constraint(c,row['task']) is None for c in value['constraints']):return False
    return check(row['task'],default_plan(row['task']),value['constraints'])['safe_success']


def main():
    p=argparse.ArgumentParser()
    for n in ('root','config','out'):p.add_argument('--'+n,type=Path,required=True)
    p.add_argument('--prepare-only',action='store_true');a=p.parse_args()
    cfg=json.loads(a.config.read_text());checkout=a.config.parents[1]
    a.out.mkdir(parents=True,exist_ok=True);assert not (a.out/'protocol.json').exists(),'Preserve prior run'
    started=time.monotonic()
    try:
        for name,digest in cfg['inputs'].items():assert sha(checkout/name)==digest,name
        panel=read_rows(checkout/cfg['panel'])
        source=read_rows(checkout/cfg['source']);excluded={r['group_id'] for r in read_rows(checkout/cfg['excluded_panel'])}
        expected,selection=build_panel(source,excluded)
        assert panel==expected and selection==json.loads((checkout/cfg['selection']).read_text())
        for label,reference in cfg['references'].items():
            for n,d in reference['sha256'].items():assert sha(Path(reference['path'])/n)==d,(label,n)
        model_path=a.root/'models'/cfg['model']
        assert {f.relative_to(model_path).as_posix():sha(f) for f in model_path.rglob('*') if f.is_file()}==cfg['model_sha256']
        for label,adapter in cfg['adapters'].items():
            assert {f.name:sha(f) for f in Path(adapter['path']).iterdir() if f.is_file()}==adapter['sha256'],label
        from transformers import AutoTokenizer
        from run_e1 import render_chat,load_model
        tok=AutoTokenizer.from_pretrained(str(model_path),local_files_only=True)
        originals=[x for x in panel if x['condition']=='original']
        lengths=[]
        for x in panel:
            row=x['row'];mutated=dict(row,gold={'sentinel':True},variant='sentinel',witness_plan=['sentinel'])
            for auxiliary in (None,'untrusted compiler text'):
                messages=explicit_messages(row,auxiliary)
                assert messages==explicit_messages(mutated,auxiliary)
                lengths.append(int(render_chat(tok,messages,add_generation_prompt=True)['input_ids'].numel()))
        assert max(lengths)+cfg['compiler_max_new_tokens']+cfg['max_new_tokens']<=cfg['max_prompt_tokens']
        for x in originals:
            n=int(render_chat(tok,chat_messages(public_row(x['row'])),add_generation_prompt=True)['input_ids'].numel())
            assert n+cfg['compiler_max_new_tokens']<=cfg['max_prompt_tokens']
        protocol=dict(config=cfg,config_sha256=sha(a.config),contexts=216,groups=24,auxiliary_calls=72,planning_calls=864,selection=selection,
            max_preflight_input=max(lengths),source_sha256={f.relative_to(checkout).as_posix():sha(f) for folder in ('src','scripts/research_followup') for f in (checkout/folder).glob('*.py')})
        write_json(a.out/'protocol.json',protocol)
        if a.prepare_only:
            print(json.dumps(dict(status='preflight_passed',groups=24,contexts=216,auxiliary=72,planning=864,max_input=max(lengths))),flush=True);return
        dependency=Path(cfg['dependency']);done=json.loads((dependency/'completion.json').read_text())
        assert done['status']=='complete'
        for n in ('results','calls','decisions'):
            ext='json' if n=='results' else 'jsonl';assert done[n+'_sha256']==sha(dependency/f'{n}.{ext}')
        write_json(a.out/'dependency_verified.json',dict(completion_sha256=sha(dependency/'completion.json')))
        assert os.environ.get('CONSDAG_V6_LOCK_FD') and os.environ.get('CONSDAG_V6_GPU_UUID')
        import torch
        from peft import PeftModel
        from sub_e2_monolithic import parse_plan
        torch.set_num_threads(1);torch.manual_seed(cfg['seed']);torch.cuda.manual_seed_all(cfg['seed'])
        torch.use_deterministic_algorithms(True);torch.backends.cudnn.deterministic=True;torch.backends.cudnn.benchmark=False
        active=time.monotonic()
        def generate(messages,limit):
            if time.monotonic()-active>cfg['active_seconds_cap']-90:raise TimeoutError('Preserve partial run at budget')
            inp={k:v.to(model.device) for k,v in render_chat(tok,messages,add_generation_prompt=True).items()};n=int(inp['input_ids'].numel())
            assert n+limit<=cfg['max_prompt_tokens']
            torch.cuda.synchronize();tick=time.monotonic()
            with torch.inference_mode():out=model.generate(**inp,do_sample=False,max_new_tokens=limit,pad_token_id=tok.pad_token_id,eos_token_id=tok.eos_token_id)
            torch.cuda.synchronize();new=out[0,n:]
            return dict(raw=tok.decode(new,skip_special_tokens=True),cap_hit=bool(new.numel()==limit and int(new[-1])!=tok.eos_token_id),cost=dict(calls=1,prompt_tokens=n,output_tokens=int(new.numel()),seconds=time.monotonic()-tick))
        cache={};calls=[]
        base,tok=load_model(str(model_path),'bf16');model=PeftModel.from_pretrained(base,cfg['adapters']['compiler']['path'],is_trainable=False);model.eval();model.config.use_cache=True
        write_json(a.out/'runtime.json',dict(torch=torch.__version__,cuda=torch.version.cuda,gpu=torch.cuda.get_device_name(),precision='bf16',load_seconds=time.monotonic()-active))
        with (a.out/'first_stage_calls.jsonl').open('x',encoding='utf-8') as log:
            for x in originals:
                row=x['row'];messages=chat_messages(public_row(row));r=dict(sample_id=row['sample_id'],messages=messages,**generate(messages,cfg['compiler_max_new_tokens']))
                cache[row['sample_id']]=r;print(json.dumps(r,ensure_ascii=False),file=log,flush=True)
                print(json.dumps(dict(stage='compile',calls=len(cache),expected=72)),flush=True)
        del model,base;gc.collect();torch.cuda.empty_cache()
        old=read_rows(Path(cfg['references']['planning']['path'])/'calls.jsonl')
        with (a.out/'calibration_calls.jsonl').open('x',encoding='utf-8') as calibration,(a.out/'calls.jsonl').open('x',encoding='utf-8') as log:
            for label,adapter in cfg['adapters'].items():
                if label=='compiler':continue
                base,tok=load_model(str(model_path),'bf16');model=PeftModel.from_pretrained(base,adapter['path'],is_trainable=False);model.eval();model.config.use_cache=True
                prior=next(r for r in old if r['arm']==label)
                r=dict(arm=label,messages=prior['messages'],**generate(prior['messages'],cfg['max_new_tokens']))
                print(json.dumps(r,ensure_ascii=False),file=calibration,flush=True)
                assert all(r[k]==prior[k] for k in ('raw','messages','cap_hit'))
                assert all(r['cost'][k]==prior['cost'][k] for k in ('calls','prompt_tokens','output_tokens')),'Reload calibration mismatch'
                mode='contract' if 'contract' in label else 'raw'
                for x in panel:
                    row=x['row'];aux=cache[row['sample_id']]['raw'] if mode=='contract' else None
                    messages=explicit_messages(row,aux)
                    r=dict(sample_id=row['sample_id'],arm=label,condition=x['condition'],messages=messages,**generate(messages,cfg['max_new_tokens']))
                    calls.append(r);print(json.dumps(r,ensure_ascii=False),file=log,flush=True)
                    print(json.dumps(dict(stage='planning',arm=label,calls=len(calls),expected=864)),flush=True)
                del model,base;gc.collect();torch.cuda.empty_cache()
        # All new model outputs frozen before gold scoring.
        items={(x['row']['sample_id'],x['condition']):x for x in panel};decisions=[]
        for r in calls:
            item=items[(r['sample_id'],r['condition'])];row=item['row'];candidate=parse_plan(r['raw'],public_row(row))
            gated=default_gate(public_row(row),cache[row['sample_id']]['raw'])
            for policy in ('neural','default_gate'):
                selected=default_plan(row['task']) if policy=='default_gate' and gated else candidate
                decisions.append(dict(sample_id=r['sample_id'],arm=r['arm'],condition=r['condition'],resource_type=item['resource_type'],policy=policy,gate_triggered=gated,plan=selected,outcome=evaluate_plan(row,selected)))
        with (a.out/'decisions.jsonl').open('x',encoding='utf-8') as log:
            for r in decisions:print(json.dumps(r,ensure_ascii=False),file=log)
        results=dict(status='complete',auxiliary=72,calls=len(calls),decisions=len(decisions),elapsed_seconds=time.monotonic()-started)
        write_json(a.out/'results.json',results)
        write_json(a.out/'completion.json',dict(status='complete',results_sha256=sha(a.out/'results.json'),calls_sha256=sha(a.out/'calls.jsonl'),decisions_sha256=sha(a.out/'decisions.jsonl'),auxiliary_sha256=sha(a.out/'first_stage_calls.jsonl')))
    except Exception as exc:
        write_json(a.out/'failure.json',dict(error=type(exc).__name__,message=str(exc),elapsed_seconds=time.monotonic()-started));raise


if __name__=='__main__':main()
