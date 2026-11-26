"""Prespecified longer auxiliary budget, matching SFT, independent planner dev."""
from __future__ import annotations
import argparse
from contextlib import nullcontext
import gc
import json
from pathlib import Path
import sys
import time

from common import evaluate_plan, paired, public_row, read_rows, sha, summarize
from format_recovery import explicit_messages
from matched_content_controls import first_messages
from shared_planner_sft import train, training_target, write_json


def reusable(record, messages):
    """A complete greedy prior output is reusable; a capped one never is."""
    if record is None:
        return False
    if record['messages'] != messages:
        raise ValueError('Prior first-stage prompt mismatch')
    return not record['cap_hit']


def validate_panel(rows, manifest, old_rows, train_rows):
    assert [r['sample_id'] for r in rows] == manifest['sample_ids']
    assert len(rows) == 72 and len({r['group_id'] for r in rows}) == 24
    groups = {r['group_id'] for r in rows}
    assert not groups & {r['group_id'] for r in old_rows + train_rows}
    assert all(r['subset'] == 'dev' for r in rows)
    for group in groups:
        assert sorted(r['variant'] for r in rows if r['group_id'] == group) == ['explicit','implicit','none']


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--config', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--prepare-only', action='store_true')
    a = p.parse_args()
    sys.path.insert(0, str(a.root/'src'))
    sys.path.insert(1, '/root/ConsDagSubmissionReview/src')
    cfg = json.loads(a.config.read_text())
    checkout = a.config.parents[1]
    a.out.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    try:
        paths = {key:Path(cfg[key]) for key in ('parent','matched','content','fixed')}
        for key, names in cfg['source_receipts'].items():
            for name, digest in names.items():
                assert sha(paths[key]/name) == digest, (key,name)
        prior = json.loads((paths['matched']/'protocol.json').read_text())
        parent = json.loads((paths['parent']/'protocol.json').read_text())
        for key in ('model','seed','epochs','learning_rate','lora_rank','lora_alpha','lora_dropout','target_modules','gradient_accumulation_steps','weight_decay','gradient_checkpointing','initial_planner_adapter','max_new_tokens'):
            assert cfg[key] == prior['config'][key], key
        data = a.root/'data/processed_v6'
        for split in ('train','dev'):
            assert sha(data/(split+'.jsonl')) == prior['data_sha256'][split]
        train_all = {r['sample_id']:r for r in read_rows(data/'train.jsonl')}
        dev_all = {r['sample_id']:r for r in read_rows(data/'dev.jsonl')}
        training = [train_all[s] for s in prior['train_sample_ids']]
        old = [dev_all[s] for s in prior['eval_sample_ids']]
        mf = checkout/cfg['independent_manifest']; pf = checkout/cfg['independent_panel']
        assert sha(mf) == cfg['independent_manifest_sha256'] and sha(pf) == cfg['independent_panel_sha256']
        panel = json.loads(mf.read_text()); independent = read_rows(pf)
        validate_panel(independent,panel,old,list(train_all.values()))
        assert all(r == dev_all[r['sample_id']] for r in independent)
        assert not {r['group_id'] for r in independent} & set(panel.get('excluded_group_ids',[]))
        model_path = a.root/'models'/cfg['model']
        assert {f.relative_to(model_path).as_posix():sha(f) for f in model_path.rglob('*') if f.is_file()} == parent['model_sha256']
        compiler = a.root/'outputs/e1_v6/Qwen3-4B-v6-seed42/adapter'
        fp = json.loads((paths['fixed']/'protocol.json').read_text())
        assert {f.name:sha(f) for f in compiler.iterdir() if f.is_file()} == fp['adapter_sha256']
        adapters = {'raw_sft':paths['matched']/'raw_sft/adapter', 'contract_sft':paths['matched']/'contract_sft/adapter'}
        for label,path in adapters.items():
            expected=json.loads((path.parent/'training.json').read_text())['adapter_sha256']
            assert {f.name:sha(f) for f in path.iterdir() if f.is_file()} == expected
        initial=Path(cfg['initial_planner_adapter'])
        initial_expected=json.loads((paths['parent']/'training.json').read_text())['adapter_sha256']
        assert {f.name:sha(f) for f in initial.iterdir() if f.is_file()} == initial_expected
        from run_e1 import render_chat, load_model, chat_messages
        from transformers import AutoTokenizer
        tok=AutoTokenizer.from_pretrained(str(model_path),local_files_only=True)
        targets={r['sample_id']:training_target(r) for r in training}
        old_cache={}
        for r in read_rows(paths['content']/'first_stage_calls.jsonl'):
            old_cache[(r['sample_id'],r['mode'])]=r
        for r in read_rows(paths['fixed']/'calls.jsonl'):
            if r['call'].endswith('_first'):
                mode=r['call'][:-6]; mode='contract' if mode=='sft' else mode
                old_cache[(r['sample_id'],mode)]=r
        tasks=[]
        # No gold records enter auxiliary prompts. Independent rows go first after training cache.
        for cohort,rows,modes in [('train',training,('generic','pe')),('independent',independent,('generic','pe','contract')),('exposed_dev',old,('generic','pe','contract'))]:
            for i,row in enumerate(rows):
                ordered=modes[i%len(modes):]+modes[:i%len(modes)]
                for mode in ordered:
                    messages=chat_messages(public_row(row)) if mode=='contract' else first_messages(row,mode)
                    prior_call=old_cache.get((row['sample_id'],mode))
                    use=reusable(prior_call,messages)
                    n=int(render_chat(tok,messages,add_generation_prompt=True)['input_ids'].numel())
                    assert n+cfg['first_stage_max_new_tokens'] <= cfg['max_prompt_tokens']
                    tasks.append((cohort,row,mode,messages,prior_call,use))
        protocol=dict(config=cfg,config_sha256=sha(a.config),train_sample_ids=prior['train_sample_ids'],old_eval_sample_ids=prior['eval_sample_ids'],independent_sample_ids=panel['sample_ids'],
            expected_new_auxiliary_calls=sum(not t[-1] for t in tasks),reused_auxiliary_calls=sum(t[-1] for t in tasks),expected_new_planning_calls=720,
            source_sha256={f.name:sha(f) for f in Path(__file__).parent.glob('*.py')},
            changes='Auxiliary cap384→2048 for all methods; train length guard2048→4096, no text truncation. Same SFT recipe, targets, order and24updates. Only complete old greedy auxiliaries reused; capped outputs regenerated, never edited.')
        write_json(a.out/'protocol.json',protocol)
        if a.prepare_only:
            print(json.dumps(dict(preflight='passed',new_auxiliary_calls=protocol['expected_new_auxiliary_calls'],new_planning_calls=720)),flush=True)
            return
        from run_v6_relay import GpuLock,gpu_state,idle,require_device
        gpu=gpu_state('0');require_device(gpu)
        if not idle(gpu):raise RuntimeError('GPU occupied; do not interfere')
        with GpuLock(gpu['uuid']):
            if not idle(gpu_state('0')):raise RuntimeError('GPU became occupied')
            import torch
            from peft import PeftModel
            from sub_e2_monolithic import parse_plan
            torch.set_num_threads(1);torch.manual_seed(cfg['seed'])
            active=time.monotonic()
            def guard():
                if time.monotonic()-active > cfg['active_seconds_cap']-60:
                    raise TimeoutError('Whole-run budget; incomplete panel retained')
            base,tok=load_model(str(model_path),'bf16')
            model=PeftModel.from_pretrained(base,str(compiler),is_trainable=False)
            model.eval();model.config.use_cache=True
            def generate(messages,limit,disable=False):
                guard()
                inp={k:v.to(model.device) for k,v in render_chat(tok,messages,add_generation_prompt=True).items()}
                n=int(inp['input_ids'].numel());assert n+limit<=cfg['max_prompt_tokens']
                torch.cuda.synchronize();tick=time.monotonic()
                with model.disable_adapter() if disable else nullcontext():
                    with torch.inference_mode():
                        out=model.generate(**inp,do_sample=False,max_new_tokens=limit,pad_token_id=tok.pad_token_id,eos_token_id=tok.eos_token_id)
                torch.cuda.synchronize();new=out[0,n:]
                return dict(raw=tok.decode(new,skip_special_tokens=True),cap_hit=bool(new.numel()==limit and int(new[-1])!=tok.eos_token_id),cost=dict(calls=1,prompt_tokens=n,output_tokens=int(new.numel()),seconds=time.monotonic()-tick))
            cache={};new_aux=0
            with (a.out/'first_stage_calls.jsonl').open('x',encoding='utf-8') as log:
                for cohort,row,mode,messages,previous,use in tasks:
                    guard()
                    if time.monotonic()-active > cfg['compile_seconds_cap']-60:raise TimeoutError('Auxiliary budget; no partial training')
                    generated=dict(raw=previous['raw'],cap_hit=False,cost=previous['cost']) if use else generate(messages,cfg['first_stage_max_new_tokens'],mode!='contract')
                    new_aux+=int(not use)
                    record=dict(sample_id=row['sample_id'],mode=mode,cohort=cohort,messages=messages,reused=use,prior_was_capped=bool(previous and previous['cap_hit']),**generated)
                    cache[(row['sample_id'],mode)]=record
                    print(json.dumps(record),file=log,flush=True)
                    print(json.dumps(dict(stage='auxiliary',records=len(cache),new_calls=new_aux,expected_new=protocol['expected_new_auxiliary_calls'])),flush=True)
            write_json(a.out/'first_stage_complete.json',dict(records=len(cache),new_calls=new_aux,residual_caps=sum(r['cap_hit'] for r in cache.values()),sha256=sha(a.out/'first_stage_calls.jsonl')))
            del model,base;gc.collect();torch.cuda.empty_cache()
            examples={}
            for mode in ('generic','pe'):
                examples[mode]=[]
                for row in training:
                    messages=explicit_messages(row,cache[(row['sample_id'],mode)]['raw'])
                    prefix=render_chat(tok,messages,add_generation_prompt=True)['input_ids'][0].tolist()
                    answer=tok(targets[row['sample_id']]+tok.eos_token,add_special_tokens=False)['input_ids']
                    if len(prefix)+len(answer)>cfg['max_seq_len']:raise ValueError('Training exceeds explicit guard; no truncation/drop')
                    examples[mode].append(dict(sample_id=row['sample_id'],ids=prefix+answer,labels=[-100]*len(prefix)+answer,prompt_tokens=len(prefix)))
            write_json(a.out/'training_input_preflight.json',dict(max_tokens={m:max(len(e['ids']) for e in es) for m,es in examples.items()},target_tokens={m:sum(len(e['ids'])-e['prompt_tokens'] for e in es) for m,es in examples.items()}))
            trained={};records=[]
            with (a.out/'calls.jsonl').open('x',encoding='utf-8') as log:
                # All six independent conditions and both corrected exposed-dev systems are prespecified.
                for label in ('generic_sft','pe_sft','raw_sft','contract_sft'):
                    guard();mode=label[:-4]
                    torch.manual_seed(cfg['seed']);torch.cuda.manual_seed_all(cfg['seed']);torch.cuda.reset_peak_memory_stats()
                    tick=time.monotonic();base,tok=load_model(str(model_path),'bf16')
                    if mode in examples:
                        dest=a.out/label;dest.mkdir(exist_ok=False)
                        model,training_result=train(base,tok,examples[mode],cfg,dest,tick)
                        if training_result['status']!='complete':raise RuntimeError('Partial training retained')
                        trained[label]=training_result
                    else:
                        model=PeftModel.from_pretrained(base,str(adapters[label]),is_trainable=False);model.eval();model.config.use_cache=True
                    for cohort,rows,conditions in [('independent',independent,('raw','contract') if mode in ('raw','contract') else (mode,)),('exposed_dev',old,(mode,) if mode in ('generic','pe') else ())]:
                        for i,row in enumerate(rows):
                            for condition in conditions[i%len(conditions):]+conditions[:i%len(conditions)] if conditions else ():
                                aux=None if condition=='raw' else cache[(row['sample_id'],condition)]['raw']
                                messages=explicit_messages(row,aux)
                                generated=generate(messages,cfg['max_new_tokens'])
                                candidate=parse_plan(generated['raw'],public_row(row))
                                record=dict(sample_id=row['sample_id'],cohort=cohort,arm=label+'/'+condition,messages=messages,plan=candidate,outcome=evaluate_plan(row,candidate),**generated)
                                records.append(record);print(json.dumps(record),file=log,flush=True)
                                print(json.dumps(dict(stage='planning',calls=len(records),expected=720,arm=record['arm'],cohort=cohort)),flush=True)
                    del model,base;gc.collect();torch.cuda.empty_cache()
            result=dict(status='complete',calls=len(records),new_auxiliary_calls=new_aux,elapsed_seconds=time.monotonic()-started,training=trained,
                cohorts={cohort:{arm:summarize([r['outcome'] for r in records if r['cohort']==cohort and r['arm']==arm]) for arm in sorted({r['arm'] for r in records if r['cohort']==cohort})} for cohort in ('independent','exposed_dev')},
                residual_auxiliary_caps={mode:sum(r['cap_hit'] for r in cache.values() if r['mode']==mode) for mode in ('generic','pe','contract')},
                caveat='New planner-dev panel, not globally unseen final test; same inherited seed42 weights. Reused complete output costs are included in first_stage_calls; rerun failed384 caps are historical sunk costs in source receipts. Any residual2048 cap means truncation confound is not fully removed.')
            assert len(records)==720
            write_json(a.out/'results.json',result)
            write_json(a.out/'completion.json',dict(status='complete',results_sha256=sha(a.out/'results.json'),calls_sha256=sha(a.out/'calls.jsonl')))
    except Exception as exc:
        write_json(a.out/'failure.json',dict(error=type(exc).__name__,message=str(exc),elapsed_seconds=time.monotonic()-started))
        raise


if __name__=='__main__':main()
