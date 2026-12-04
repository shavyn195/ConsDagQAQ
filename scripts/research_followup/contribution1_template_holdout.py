"""Frozen three-seed crossed interface evaluation on prespecified template holdout."""
from __future__ import annotations
import argparse
from contextlib import nullcontext
import gc
import hashlib
import json
import os
from pathlib import Path
import sys
import time

from common import evaluate_plan, public_row, read_rows, sha, summarize
from format_recovery import explicit_messages
from matched_content_controls import first_messages
from shared_planner_sft import write_json


def panel_check(root, checkout, cfg):
    for split, digest in cfg['dataset_sha256'].items():
        assert sha(root/'data/processed_v6'/f'{split}.jsonl') == digest
    assert sha(checkout/cfg['panel']) == cfg['panel_sha256']
    assert sha(checkout/cfg['manifest']) == cfg['manifest_sha256']
    panel = read_rows(checkout/cfg['panel'])
    manifest = json.loads((checkout/cfg['manifest']).read_text())
    all_rows = read_rows(root/'data/processed_v6/test_tpl_ho.jsonl')
    train = read_rows(root/'data/processed_v6/train.jsonl')
    expected_groups = sorted({r['group_id'] for r in all_rows},
        key=lambda g:hashlib.sha256((manifest['salt']+g).encode()).digest())[:48]
    assert manifest['selection_uses_predictions'] is False and manifest['group_ids'] == expected_groups
    assert panel == [r for g in expected_groups for r in all_rows if r['group_id'] == g]
    assert len(panel) == 144 and manifest['sample_ids'] == [r['sample_id'] for r in panel]
    assert not {r['group_id'] for r in panel} & {r['group_id'] for r in train}
    assert not {t for r in panel for t in r['template_ids']} & {t for r in train for t in r['template_ids']}
    for group in expected_groups:
        assert sorted(r['variant'] for r in panel if r['group_id']==group) == ['explicit','implicit','none']
    return panel


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--root',type=Path,required=True)
    p.add_argument('--config',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--prepare-only',action='store_true')
    a=p.parse_args();sys.path.insert(0,str(a.root/'src'));sys.path.insert(1,'/root/ConsDagSubmissionReview/src')
    cfg=json.loads(a.config.read_text());checkout=a.config.parents[1]
    a.out.mkdir(parents=True,exist_ok=True)
    assert not (a.out/'protocol.json').exists(), 'Preserve prior run'
    started=time.monotonic()
    try:
        rows=panel_check(a.root,checkout,cfg)
        paths={key:Path(cfg[key]) for key in ('parent','matched','fixed','fair','content','replication')}
        for key,receipt in cfg['source_receipts'].items():
            for name,digest in receipt.items():assert sha(paths[key]/name)==digest,(key,name)
        parent=json.loads((paths['parent']/'protocol.json').read_text())
        fixed=json.loads((paths['fixed']/'protocol.json').read_text())
        replication=json.loads((paths['replication']/'protocol.json').read_text())
        assert replication['config_sha256']==cfg['expected_replication_config_sha256']
        assert cfg['continuation_seeds']==[42,43,44]
        assert cfg['modes']==['raw','contract','generic']
        assert cfg['arms']==replication['config']['independent_eval_arms']
        model_path=a.root/'models'/cfg['model']
        assert {f.relative_to(model_path).as_posix():sha(f) for f in model_path.rglob('*') if f.is_file()}==parent['model_sha256']
        compiler=a.root/'outputs/e1_v6/Qwen3-4B-v6-seed42/adapter'
        assert {f.name:sha(f) for f in compiler.iterdir() if f.is_file()}==fixed['adapter_sha256']
        from run_e1 import load_model,render_chat,chat_messages
        from transformers import AutoTokenizer
        tok=AutoTokenizer.from_pretrained(str(model_path),local_files_only=True)
        tasks=[]
        for i,row in enumerate(rows):
            for mode in (('contract','generic') if i%2==0 else ('generic','contract')):
                messages=chat_messages(public_row(row)) if mode=='contract' else first_messages(row,mode)
                # Gold mutations cannot affect any model-facing prompt.
                altered=dict(row,gold={'constraints':[]},witness_plan=['sentinel'])
                alternative=chat_messages(public_row(altered)) if mode=='contract' else first_messages(altered,mode)
                assert messages==alternative
                n=int(render_chat(tok,messages,add_generation_prompt=True)['input_ids'].numel())
                assert n+cfg['first_stage_max_new_tokens']<=cfg['max_prompt_tokens']
                tasks.append((row,mode,messages))
        assert len(tasks)==cfg['expected_auxiliary_calls']==288
        assert len(rows)*len(cfg['arms'])*len(cfg['continuation_seeds'])==cfg['expected_planning_calls']==2160
        protocol=dict(config=cfg,config_sha256=sha(a.config),sample_ids=[r['sample_id'] for r in rows],
            model_sha256=parent['model_sha256'],compiler_sha256=fixed['adapter_sha256'],
            source_sha256={f.name:sha(f) for f in Path(__file__).parent.glob('*.py')},
            template_train_overlap=0,expected_auxiliary_calls=288,expected_planning_calls=2160)
        if a.prepare_only:
            write_json(a.out/'protocol.json',protocol)
            print(json.dumps(dict(status='preflight_passed',groups=48,rows=144,auxiliary=288,planning=2160,train_template_overlap=0)),flush=True)
            return
        done=json.loads((paths['replication']/'completion.json').read_text())
        assert done['status']=='complete' and done['results_sha256']==sha(paths['replication']/'results.json')
        assert done['calls_sha256']==sha(paths['replication']/'calls.jsonl')
        adapters={};hashes={}
        for seed in cfg['continuation_seeds']:
            for mode in cfg['modes']:
                label=f'seed{seed}/{mode}_sft'
                source=((paths['fair'] if mode=='generic' else paths['matched'])/f'{mode}_sft') if seed==42 else paths['replication']/label
                trained=json.loads((source/'training.json').read_text())
                assert trained['status']=='complete' and trained['steps']==trained['planned_steps']==24
                adapter=source/'adapter'
                assert {f.name:sha(f) for f in adapter.iterdir() if f.is_file()}==trained['adapter_sha256']
                adapters[label]=adapter;hashes[label]=trained['adapter_sha256']
        protocol['adapter_sha256']=hashes
        protocol['replication_completion_sha256']=sha(paths['replication']/'completion.json')
        write_json(a.out/'protocol.json',protocol)
        assert os.environ.get('CONSDAG_V6_LOCK_FD') and os.environ.get('CONSDAG_V6_GPU_UUID')
        import torch
        from peft import PeftModel
        from sub_e2_monolithic import parse_plan
        torch.set_num_threads(1);torch.manual_seed(cfg['seed'])
        active=time.monotonic()
        def guard():
            if time.monotonic()-active>cfg['active_seconds_cap']-90:raise TimeoutError('Active budget; all partial outputs retained')
        def generate(messages,limit,disable=False):
            guard()
            inp={k:v.to(model.device) for k,v in render_chat(tok,messages,add_generation_prompt=True).items()}
            n=int(inp['input_ids'].numel());assert n+limit<=cfg['max_prompt_tokens']
            torch.cuda.synchronize();tick=time.monotonic()
            with model.disable_adapter() if disable else nullcontext():
                with torch.inference_mode():
                    result=model.generate(**inp,do_sample=False,max_new_tokens=limit,pad_token_id=tok.pad_token_id,eos_token_id=tok.eos_token_id)
            torch.cuda.synchronize();new=result[0,n:]
            return dict(raw=tok.decode(new,skip_special_tokens=True),cap_hit=bool(new.numel()==limit and int(new[-1])!=tok.eos_token_id),
                cost=dict(calls=1,prompt_tokens=n,output_tokens=int(new.numel()),seconds=time.monotonic()-tick))
        base,tok=load_model(str(model_path),'bf16')
        model=PeftModel.from_pretrained(base,str(compiler),is_trainable=False);model.eval();model.config.use_cache=True
        cache={}
        with (a.out/'first_stage_calls.jsonl').open('x',encoding='utf-8') as log:
            for row,mode,messages in tasks:
                generated=generate(messages,cfg['first_stage_max_new_tokens'],disable=mode=='generic')
                record=dict(sample_id=row['sample_id'],cohort='test_tpl_ho',mode=mode,messages=messages,**generated)
                cache[(row['sample_id'],mode)]=record
                print(json.dumps(record,ensure_ascii=False),file=log,flush=True)
                print(json.dumps(dict(stage='auxiliary',calls=len(cache),expected=288)),flush=True)
        write_json(a.out/'first_stage_complete.json',dict(records=288,sha256=sha(a.out/'first_stage_calls.jsonl'),caps={m:sum(r['cap_hit'] for r in cache.values() if r['mode']==m) for m in cfg['modes'] if m!='raw'}))
        del model,base;gc.collect();torch.cuda.empty_cache()
        calls=[]
        with (a.out/'calls.jsonl').open('x',encoding='utf-8') as log:
            for label,adapter in adapters.items():
                guard();base,tok=load_model(str(model_path),'bf16')
                model=PeftModel.from_pretrained(base,str(adapter),is_trainable=False);model.eval();model.config.use_cache=True
                mode=label.split('/')[1][:-4];seed=int(label.split('/')[0][4:])
                conditions=('raw','contract') if mode in ('raw','contract') else ('generic',)
                for i,row in enumerate(rows):
                    for condition in conditions[i%len(conditions):]+conditions[:i%len(conditions)]:
                        auxiliary=None if condition=='raw' else cache[(row['sample_id'],condition)]['raw']
                        messages=explicit_messages(row,auxiliary)
                        assert messages==explicit_messages(dict(row,gold={'constraints':[]},witness_plan=['sentinel']),auxiliary)
                        generated=generate(messages,cfg['max_new_tokens'])
                        candidate=parse_plan(generated['raw'],public_row(row))
                        record=dict(sample_id=row['sample_id'],cohort='test_tpl_ho',seed=seed,arm=label+'/'+condition,messages=messages,plan=candidate,outcome=evaluate_plan(row,candidate),**generated)
                        calls.append(record);print(json.dumps(record,ensure_ascii=False),file=log,flush=True)
                        print(json.dumps(dict(stage='planning',calls=len(calls),expected=2160,arm=record['arm'])),flush=True)
                del model,base;gc.collect();torch.cuda.empty_cache()
        assert len(calls)==2160
        results=dict(status='complete',calls=2160,auxiliary_calls=288,elapsed_seconds=time.monotonic()-started,
            arms={arm:summarize([r['outcome'] for r in calls if r['arm']==arm]) for arm in sorted({r['arm'] for r in calls})},
            caveat=cfg['scope'])
        write_json(a.out/'results.json',results)
        write_json(a.out/'completion.json',dict(status='complete',results_sha256=sha(a.out/'results.json'),calls_sha256=sha(a.out/'calls.jsonl')))
    except Exception as exc:
        write_json(a.out/'failure.json',dict(error=type(exc).__name__,message=str(exc),elapsed_seconds=time.monotonic()-started))
        raise


if __name__=='__main__':main()
