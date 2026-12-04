"""Fixed-budget train-category coverage, with unchanged trainer and exact calibration."""
import argparse
import hashlib
import gc
import json
import os
from pathlib import Path
import random
import sys
import time

from common import evaluate_plan, public_row, read_rows, sha, summarize
from format_recovery import explicit_messages
from shared_planner_sft import train, training_target, write_json
from contribution1_balanced_schedule import category, schedule, before_trainer_shuffle


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--root',type=Path,required=True)
    p.add_argument('--config',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--prepare-only',action='store_true')
    a=p.parse_args();sys.path.insert(0,str(a.root/'src'));sys.path.insert(1,'/root/ConsDagSubmissionReview/src')
    cfg=json.loads(a.config.read_text());a.out.mkdir(parents=True,exist_ok=True)
    assert not (a.out/'protocol.json').exists(),'Preserve prior run'
    started=time.monotonic()
    try:
        prior=Path(cfg['replication'])
        for name,digest in cfg['replication_receipt'].items():assert sha(prior/name)==digest,name
        source=json.loads((prior/'protocol.json').read_text())
        for key in ('model','epochs','learning_rate','lora_rank','lora_alpha','lora_dropout','target_modules',
                    'gradient_accumulation_steps','weight_decay','gradient_checkpointing','initial_planner_adapter','max_new_tokens','max_seq_len'):
            assert cfg[key]==source['config'][key],key
        for name in ('common.py','format_recovery.py','shared_planner_sft.py'):
            assert sha(Path(__file__).with_name(name))==source['source_sha256'][name],name
        assert cfg['training_inputs']==['raw','contract']
        assert cfg['training_cells']==[dict(label='calibration43',order_seed=43,torch_seed=43,calibration=True),dict(label='balanced42',order_seed=42,torch_seed=43,calibration=False),dict(label='balanced43',order_seed=43,torch_seed=43,calibration=False)]
        crossed=Path(cfg['cross_reference'])
        for name,digest in cfg['cross_receipt'].items():assert sha(crossed/name)==digest,name
        crossed_done=json.loads((crossed/'completion.json').read_text())
        assert crossed_done['status']=='complete' and crossed_done['calls_sha256']==sha(crossed/'calls.jsonl') and crossed_done['results_sha256']==sha(crossed/'results.json')
        reference=Path(cfg['calibration_reference'])
        ref_protocol=json.loads((reference/'protocol.json').read_text())
        assert ref_protocol['config_sha256']==cfg['expected_calibration_config_sha256']
        for key in ('model','epochs','learning_rate','lora_rank','lora_alpha','lora_dropout','target_modules','gradient_accumulation_steps','weight_decay','gradient_checkpointing','initial_planner_adapter','max_new_tokens','max_seq_len','deterministic_algorithms','training_sdpa_backend','cublas_workspace_config'):
            assert cfg[key]==ref_protocol['config'][key],key
        assert cfg['deterministic_algorithms'] and cfg['training_sdpa_backend']=='math'
        assert os.environ['CUBLAS_WORKSPACE_CONFIG']==cfg['cublas_workspace_config']
        data=a.root/'data/processed_v6'
        for split in ('train','dev'):assert sha(data/f'{split}.jsonl')==source['data_sha256'][split]
        all_rows={r['sample_id']:r for split in ('train','dev') for r in read_rows(data/f'{split}.jsonl')}
        evaluation=[all_rows[s] for s in source['independent_sample_ids']]
        assert len(evaluation)==72
        initial=Path(cfg['initial_planner_adapter'])
        assert {f.name:sha(f) for f in initial.iterdir() if f.is_file()}==source['initial_adapter_sha256']
        model_path=a.root/'models'/cfg['model']
        assert {f.relative_to(model_path).as_posix():sha(f) for f in model_path.rglob('*') if f.is_file()}==source['model_sha256']
        from run_e1 import load_model,render_chat
        from transformers import AutoTokenizer
        tok=AutoTokenizer.from_pretrained(str(model_path),local_files_only=True)
        inputs=read_rows(prior/'training_inputs.jsonl');aux=read_rows(prior/'reused_auxiliary.jsonl')
        cache={(r['sample_id'],r['mode']):r for r in aux}
        assert len(cache)==336 and not any(r['cap_hit'] for r in cache.values())
        examples={m:[] for m in cfg['training_inputs']}
        for item in inputs:
            mode=item['mode']
            if mode not in examples:continue
            row=all_rows[item['sample_id']]
            messages=explicit_messages(row,None if mode=='raw' else cache[(row['sample_id'],mode)]['raw'])
            assert item['messages']==messages and item['target']==training_target(row)
            prefix=render_chat(tok,messages,add_generation_prompt=True)['input_ids'][0].tolist()
            answer=tok(item['target']+tok.eos_token,add_special_tokens=False)['input_ids']
            assert item['ids']==prefix+answer and item['labels']==[-100]*len(prefix)+answer
            assert item['prompt_tokens']==len(prefix) and len(item['ids'])<=cfg['max_seq_len']
            examples[mode].append({k:item[k] for k in ('sample_id','ids','labels','prompt_tokens')})
        for mode,items in examples.items():
            assert [r['sample_id'] for r in items]==source['train_sample_ids'] and len(items)==96
        planned_orders={}
        for cell in cfg['training_cells']:
            ordered=schedule(source['train_sample_ids'],all_rows,cell['order_seed'],not cell['calibration'])
            planned_orders[cell['label']]=ordered
            for mode in cfg['training_inputs']:
                before_trainer_shuffle(examples[mode],ordered,cell['order_seed'])
            if not cell['calibration']:
                assert all(set(category(all_rows[s]) for s in ordered[i:i+4])=={'none','resource','nonresource'} for i in range(0,96,4))
        assert planned_orders['balanced42']!=planned_orders['balanced43']
        protocol=dict(config=cfg,config_sha256=sha(a.config),input_sha256=source['input_sha256'],
            initial_adapter_sha256=source['initial_adapter_sha256'],model_sha256=source['model_sha256'],
            train_sample_ids=source['train_sample_ids'],eval_sample_ids=source['independent_sample_ids'],
            data_sha256=source['data_sha256'],planned_orders=planned_orders,
            source_sha256={f.name:sha(f) for f in Path(__file__).parent.glob('*.py')},
            new_auxiliary_calls=0,expected_new_evaluations=576,
            explanation='Only train-category coverage schedule changes; all samples/targets/24 updates preserved, same RNG43. Prior shuffle retained within each stratum.')
        write_json(a.out/'protocol.json',protocol)
        if a.prepare_only:
            print(json.dumps(dict(preflight='passed',training_representations=192,calibration_runs=2,new_crossed_runs=4,new_evaluations=576,new_auxiliary=0)),flush=True);return
        ref_done=json.loads((reference/'completion.json').read_text())
        assert ref_done['status']=='complete' and ref_done['results_sha256']==sha(reference/'results.json') and ref_done['calls_sha256']==sha(reference/'calls.jsonl')
        ref_calibration=json.loads((reference/'calibration.json').read_text())
        assert len(ref_calibration)==2 and all(x['exact_weight_match'] for x in ref_calibration.values())
        write_json(a.out/'dependency_verified.json',dict(completion_sha256=sha(reference/'completion.json'),protocol_sha256=sha(reference/'protocol.json'),calibration_sha256=sha(reference/'calibration.json')))
        assert os.environ.get('CONSDAG_V6_LOCK_FD') and os.environ.get('CONSDAG_V6_GPU_UUID')
        import torch
        from safetensors.torch import load_file
        from sub_e2_monolithic import parse_plan
        from peft import PeftModel
        from torch.nn.attention import sdpa_kernel, SDPBackend
        torch.use_deterministic_algorithms(True)
        torch.backends.cudnn.deterministic=True
        torch.backends.cudnn.benchmark=False
        torch.set_num_threads(1)
        active=time.monotonic();trained={};calibration={};records=[]
        def guard():
            if time.monotonic()-active>cfg['active_seconds_cap']-90:raise TimeoutError('Active budget; partial results retained')
        def generate(messages):
            guard();inp={k:v.to(model.device) for k,v in render_chat(tok,messages,add_generation_prompt=True).items()}
            n=int(inp['input_ids'].numel());assert n+cfg['max_new_tokens']<=cfg['max_prompt_tokens']
            torch.cuda.synchronize();tick=time.monotonic()
            with torch.inference_mode():
                out=model.generate(**inp,do_sample=False,max_new_tokens=cfg['max_new_tokens'],pad_token_id=tok.pad_token_id,eos_token_id=tok.eos_token_id)
            torch.cuda.synchronize();new=out[0,n:]
            return dict(raw=tok.decode(new,skip_special_tokens=True),cap_hit=bool(new.numel()==cfg['max_new_tokens'] and int(new[-1])!=tok.eos_token_id),
                cost=dict(calls=1,prompt_tokens=n,output_tokens=int(new.numel()),seconds=time.monotonic()-tick))
        with (a.out/'calls.jsonl').open('x',encoding='utf-8') as log:
            for cell in cfg['training_cells']:
                for mode in cfg['training_inputs']:
                    guard();label=cell['label']+'/'+mode+'_sft';dest=a.out/label;dest.mkdir(parents=True,exist_ok=False)
                    torch.manual_seed(cell['torch_seed']);torch.cuda.manual_seed_all(cell['torch_seed']);torch.cuda.reset_peak_memory_stats()
                    rng=lambda:dict(cpu=hashlib.sha256(bytes(torch.get_rng_state().tolist())).hexdigest(),cuda=hashlib.sha256(bytes(torch.cuda.get_rng_state().tolist())).hexdigest())
                    before_load=rng()
                    tick=time.monotonic();base,tok=load_model(str(model_path),'bf16')
                    write_json(dest/'runtime.json',dict(torch=torch.__version__,cuda=torch.version.cuda,deterministic=torch.are_deterministic_algorithms_enabled(),cublas=os.environ.get('CUBLAS_WORKSPACE_CONFIG'),attn=base.config._attn_implementation,training_sdpa='math',rng_before_load=before_load,rng_after_load=rng()))
                    with sdpa_kernel(SDPBackend.MATH):
                        prepared=before_trainer_shuffle(examples[mode],planned_orders[cell['label']],cell['order_seed'])
                        model,result=train(base,tok,prepared,dict(cfg,seed=cell['order_seed']),dest,tick)
                    assert result['status']=='complete' and result['steps']==24
                    steps=read_rows(dest/'train_steps.jsonl')
                    assert [sid for step in steps for sid in step['sample_ids']]==planned_orders[cell['label']]
                    trained[label]=result
                    if cell['calibration']:
                        expected=reference/f'repeatB43/{mode}_sft'
                        previous=json.loads((expected/'training.json').read_text())
                        for name,digest in previous['adapter_sha256'].items():assert sha(expected/'adapter'/name)==digest
                        left=load_file(str(dest/'adapter/adapter_model.safetensors'),device='cpu')
                        right=load_file(str(expected/'adapter/adapter_model.safetensors'),device='cpu')
                        assert set(left)==set(right)
                        differences={n:float((left[n].float()-right[n].float()).abs().max()) for n in left}
                        exact=all(torch.equal(left[n],right[n]) for n in left)
                        old_steps=read_rows(expected/'train_steps.jsonl')
                        record=dict(exact_weight_match=exact,tensors=len(left),max_abs_weight_difference=max(differences.values()),
                            max_loss_difference=max(abs(x['loss']-y['loss']) for x,y in zip(steps,old_steps)),
                            new_adapter_sha256=result['adapter_sha256'],old_adapter_sha256=previous['adapter_sha256'])
                        calibration[label]=record;write_json(a.out/'calibration.json',calibration)
                        del left,right
                        assert exact,'Fresh-process diagonal differed: preserve failure, no order/RNG attribution'
                    if not cell['calibration']:
                        for i,row in enumerate(evaluation):
                            for condition in (('raw','contract') if i%2==0 else ('contract','raw')):
                                auxiliary=None if condition=='raw' else cache[(row['sample_id'],condition)]['raw']
                                messages=explicit_messages(row,auxiliary);generated=generate(messages)
                                candidate=parse_plan(generated['raw'],public_row(row))
                                record=dict(sample_id=row['sample_id'],cohort='independent',arm=label+'/'+condition,
                                    order_seed=cell['order_seed'],torch_seed=cell['torch_seed'],messages=messages,
                                    plan=candidate,outcome=evaluate_plan(row,candidate),**generated)
                                records.append(record);print(json.dumps(record),file=log,flush=True)
                                print(json.dumps(dict(stage='planning',calls=len(records),expected=576,arm=record['arm'])),flush=True)
                    del model,base;gc.collect();torch.cuda.empty_cache()
        assert len(records)==576 and len(calibration)==2
        results=dict(status='complete',calls=576,new_auxiliary_calls=0,training=trained,calibration=calibration,
            elapsed_seconds=time.monotonic()-started,
            arms={arm:summarize([r['outcome'] for r in records if r['arm']==arm]) for arm in sorted({r['arm'] for r in records})})
        write_json(a.out/'results.json',results)
        write_json(a.out/'completion.json',dict(status='complete',results_sha256=sha(a.out/'results.json'),calls_sha256=sha(a.out/'calls.jsonl')))
    except Exception as exc:
        write_json(a.out/'failure.json',dict(error=type(exc).__name__,message=str(exc),elapsed_seconds=time.monotonic()-started));raise


if __name__=='__main__':main()
