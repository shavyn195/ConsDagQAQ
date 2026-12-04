"""Two continuation-seed replications with frozen raw/contract/generic inputs."""
from __future__ import annotations
import argparse
from contextlib import nullcontext
import gc
import os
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
    a.out.mkdir(parents=True, exist_ok=True)
    assert not (a.out/"protocol.json").exists(), "Preserve prior run"
    started = time.monotonic()
    try:
        paths = {key:Path(cfg[key]) for key in ('parent','matched','content','fixed','fair')}
        for key, names in cfg['source_receipts'].items():
            for name, digest in names.items():
                assert sha(paths[key]/name) == digest, (key,name)
        prior = json.loads((paths['matched']/'protocol.json').read_text())
        parent = json.loads((paths['parent']/'protocol.json').read_text())
        for key in ('model','epochs','learning_rate','lora_rank','lora_alpha','lora_dropout','target_modules','gradient_accumulation_steps','weight_decay','gradient_checkpointing','initial_planner_adapter','max_new_tokens'):
            assert cfg[key] == prior['config'][key], key
        assert cfg['continuation_seeds']==[43,44]
        assert cfg['training_inputs']==['raw','contract','generic']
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
        fair_protocol=json.loads((paths['fair']/'protocol.json').read_text())
        assert fair_protocol['train_sample_ids']==prior['train_sample_ids']
        for name in ('shared_planner_sft.py','format_recovery.py','common.py'):
            assert sha(Path(__file__).with_name(name))==fair_protocol['source_sha256'][name], name
        cache={}
        for call in read_rows(paths['fair']/'first_stage_calls.jsonl'):
            if call['cohort'] in ('train','independent') and call['mode'] in ('generic','contract'):
                cache[(call['sample_id'],call['mode'])]=call
        for call in read_rows(paths['matched']/'compiler_calls.jsonl'):
            cache[(call['sample_id'],'contract')]=dict(call,cohort='train',mode='contract',reused=True)
        for cohort,rows in (('train',training),('independent',independent)):
            for row in rows:
                for mode in ('contract','generic'):
                    call=cache[(row['sample_id'],mode)]
                    assert call['cohort']==cohort
                    messages=chat_messages(public_row(row)) if mode=='contract' else first_messages(row,mode)
                    assert reusable(call,messages), (row['sample_id'],mode,'incomplete cache')
        assert len(cache)==336
        examples={mode:[] for mode in cfg['training_inputs']}
        input_records=[]
        for mode in cfg['training_inputs']:
            for row in training:
                aux=None if mode=='raw' else cache[(row['sample_id'],mode)]['raw']
                messages=explicit_messages(row,aux)
                prefix=render_chat(tok,messages,add_generation_prompt=True)['input_ids'][0].tolist()
                rendered=tok.apply_chat_template(messages,tokenize=False,add_generation_prompt=True,enable_thinking=False)
                assert tok(rendered,add_special_tokens=False)['input_ids']==prefix
                answer=tok(targets[row['sample_id']]+tok.eos_token,add_special_tokens=False)['input_ids']
                assert len(prefix)+len(answer)<=cfg['max_seq_len'], 'No truncation or dropped example'
                example=dict(sample_id=row['sample_id'],ids=prefix+answer,labels=[-100]*len(prefix)+answer,prompt_tokens=len(prefix))
                examples[mode].append(example)
                input_records.append(dict(mode=mode,messages=messages,rendered=rendered,target=targets[row['sample_id']],answer_ids=answer,**example))
        assert len({sum(len(e['ids'])-e['prompt_tokens'] for e in es) for es in examples.values()})==1
        with (a.out/'training_inputs.jsonl').open('x',encoding='utf-8') as f:
            for item in input_records: print(json.dumps(item,ensure_ascii=False),file=f)
        with (a.out/'reused_auxiliary.jsonl').open('x',encoding='utf-8') as f:
            for key in sorted(cache): print(json.dumps(cache[key],ensure_ascii=False),file=f)
        protocol=dict(config=cfg,config_sha256=sha(a.config),train_sample_ids=prior['train_sample_ids'],
            independent_sample_ids=panel['sample_ids'],old_eval_sample_ids=prior['eval_sample_ids'],
            expected_new_auxiliary_calls=0,reused_auxiliary_records=len(cache),expected_new_planning_calls=720,
            initial_adapter_sha256=initial_expected,model_sha256=parent['model_sha256'],
            data_sha256=prior['data_sha256'],
            input_sha256={n:sha(a.out/n) for n in ('training_inputs.jsonl','reused_auxiliary.jsonl')},
            source_sha256={f.name:sha(f) for f in Path(__file__).parent.glob('*.py')},
            changes='Continuation seeds43/44 only; compiler and shared initial adapter remain seed42. All raw/contract/generic models retrained with the same96 targets/24updates. No new auxiliary inference; exact frozen complete caches.')
        write_json(a.out/'protocol.json',protocol)
        write_json(a.out/'training_input_preflight.json',dict(max_tokens={m:max(len(e['ids']) for e in es) for m,es in examples.items()},target_tokens={m:sum(len(e['ids'])-e['prompt_tokens'] for e in es) for m,es in examples.items()}))
        if a.prepare_only:
            print(json.dumps(dict(preflight='passed',new_auxiliary_calls=0,new_planning_calls=720,seeds=cfg['continuation_seeds'],training_input_rows=len(input_records))),flush=True)
            return
        # The shared waiter acquired and passed the GPU lock before this worker.
        assert os.environ.get('CONSDAG_V6_LOCK_FD') and os.environ.get('CONSDAG_V6_GPU_UUID')
        with nullcontext():
            import torch
            from peft import PeftModel
            from sub_e2_monolithic import parse_plan
            torch.set_num_threads(1);torch.manual_seed(cfg['seed'])
            active=time.monotonic()
            def guard():
                if time.monotonic()-active > cfg['active_seconds_cap']-60:
                    raise TimeoutError('Whole-run budget; incomplete panel retained')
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
            trained={};records=[]
            with (a.out/'calls.jsonl').open('x',encoding='utf-8') as log:
                for seed in cfg['continuation_seeds']:
                    for mode in cfg['training_inputs']:
                        guard();label=f'seed{seed}/{mode}_sft'
                        torch.manual_seed(seed);torch.cuda.manual_seed_all(seed);torch.cuda.reset_peak_memory_stats()
                        tick=time.monotonic();base,tok=load_model(str(model_path),'bf16')
                        dest=a.out/label;dest.mkdir(parents=True,exist_ok=False)
                        model,training_result=train(base,tok,examples[mode],dict(cfg,seed=seed),dest,tick)
                        if training_result['status']!='complete':raise RuntimeError('Partial training retained')
                        trained[label]=training_result
                        conditions=('raw','contract') if mode in ('raw','contract') else ('generic',)
                        for i,row in enumerate(independent):
                            for condition in conditions[i%len(conditions):]+conditions[:i%len(conditions)]:
                                aux=None if condition=='raw' else cache[(row['sample_id'],condition)]['raw']
                                messages=explicit_messages(row,aux)
                                generated=generate(messages,cfg['max_new_tokens'])
                                candidate=parse_plan(generated['raw'],public_row(row))
                                record=dict(sample_id=row['sample_id'],seed=seed,cohort='independent',arm=label+'/'+condition,messages=messages,plan=candidate,outcome=evaluate_plan(row,candidate),**generated)
                                records.append(record);print(json.dumps(record),file=log,flush=True)
                                print(json.dumps(dict(stage='planning',calls=len(records),expected=720,arm=record['arm'])),flush=True)
                        del model,base;gc.collect();torch.cuda.empty_cache()
            result=dict(status='complete',calls=len(records),new_auxiliary_calls=0,elapsed_seconds=time.monotonic()-started,training=trained,
                cohorts={cohort:{arm:summarize([r['outcome'] for r in records if r['cohort']==cohort and r['arm']==arm]) for arm in sorted({r['arm'] for r in records if r['cohort']==cohort})} for cohort in ('independent',)},
                residual_auxiliary_caps={mode:sum(r['cap_hit'] for r in cache.values() if r['mode']==mode) for mode in ('generic','contract')},
                caveat='Continuation training-seed replications43/44 with compiler and shared initialization frozen at42; not end-to-end pipeline seeds or an unseen final test. Reused auxiliary costs are retained separately; same examples/updates are not equal FLOPs.')
            assert len(records)==720
            write_json(a.out/'results.json',result)
            write_json(a.out/'completion.json',dict(status='complete',results_sha256=sha(a.out/'results.json'),calls_sha256=sha(a.out/'calls.jsonl')))
    except Exception as exc:
        write_json(a.out/'failure.json',dict(error=type(exc).__name__,message=str(exc),elapsed_seconds=time.monotonic()-started))
        raise


if __name__=='__main__':main()
