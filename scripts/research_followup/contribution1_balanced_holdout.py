"""Frozen baseline/coverage order transfer, without performance-based selection."""
import argparse
import gc
import json
import os
from pathlib import Path
import sys
import time

from common import evaluate_plan, public_row, read_rows, sha, summarize
from format_recovery import explicit_messages
from shared_planner_sft import write_json
from contribution1_template_holdout import panel_check


def main():
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True)
    p.add_argument('--config',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--prepare-only',action='store_true');a=p.parse_args()
    sys.path.insert(0,str(a.root/'src'));sys.path.insert(1,'/root/ConsDagSubmissionReview/src')
    cfg=json.loads(a.config.read_text());a.out.mkdir(parents=True,exist_ok=True)
    assert not (a.out/'protocol.json').exists(),'Preserve prior run'
    started=time.monotonic()
    try:
        rows=panel_check(a.root,a.config.parents[1],cfg)
        for key,receipt in cfg['references'].items():
            for name,digest in receipt.items():assert sha(Path(cfg[key])/name)==digest,(key,name)
        reference=Path(cfg['repeat']);ref_protocol=json.loads((reference/'protocol.json').read_text())
        balanced=Path(cfg['balanced'])
        balanced_pre=json.loads((balanced.parent/'preflight/protocol.json').read_text())
        assert balanced_pre['config_sha256']==cfg['expected_balanced_config_sha256']
        assert balanced_pre['config']['training_cells']==[dict(label='calibration43',order_seed=43,torch_seed=43,calibration=True),dict(label='balanced42',order_seed=42,torch_seed=43,calibration=False),dict(label='balanced43',order_seed=43,torch_seed=43,calibration=False)]
        model_path=a.root/'models'/cfg['model']
        assert {f.relative_to(model_path).as_posix():sha(f) for f in model_path.rglob('*') if f.is_file()}==ref_protocol['model_sha256']
        auxiliary=read_rows(Path(cfg['holdout'])/'first_stage_calls.jsonl')
        cache={r['sample_id']:r for r in auxiliary if r['mode']=='contract'}
        assert len(auxiliary)==288 and len(cache)==144 and not any(r['cap_hit'] for r in cache.values())
        assert set(cache)=={r['sample_id'] for r in rows}
        from run_e1 import load_model,render_chat,chat_messages
        from transformers import AutoTokenizer
        tok=AutoTokenizer.from_pretrained(str(model_path),local_files_only=True)
        adapters={};hashes={};tasks=[]
        for scheme in ('original','balanced'):
            for order in (42,43):
                for mode in ('raw','contract'):
                    label=f'{scheme}{order}/{mode}_sft'
                    source=(Path(cfg['cross'])/'order42_rng43' if order==42 else reference/'repeatB43') if scheme=='original' else balanced/f'balanced{order}'
                    source=source/f'{mode}_sft';adapters[label]=source
                    if scheme=='original' or not a.prepare_only:
                        trained=json.loads((source/'training.json').read_text())
                        assert trained['status']=='complete' and trained['steps']==trained['planned_steps']==24
                        h={f.name:sha(f) for f in (source/'adapter').iterdir() if f.is_file()}
                        assert h==trained['adapter_sha256'];hashes[label]=h
                    for row in rows:
                        aux=None if mode=='raw' else cache[row['sample_id']]['raw']
                        messages=explicit_messages(row,aux)
                        assert messages==explicit_messages(dict(row,gold={'constraints':[]},witness_plan=['sentinel']),aux)
                        assert cache[row['sample_id']]['messages']==chat_messages(public_row(row))
                        n=int(render_chat(tok,messages,add_generation_prompt=True)['input_ids'].numel())
                        assert n+cfg['max_new_tokens']<=cfg['max_prompt_tokens']
                        tasks.append((label,row,messages))
        assert len(tasks)==1152 and len(adapters)==8
        protocol=dict(config=cfg,config_sha256=sha(a.config),sample_ids=[r['sample_id'] for r in rows],
            model_sha256=ref_protocol['model_sha256'],source_sha256={f.name:sha(f) for f in Path(__file__).parent.glob('*.py')},
            adapter_sha256=hashes,expected_planning_calls=1152,expected_calibration_calls=4,new_auxiliary_calls=0,
            references=cfg['references'],pending_coverage_adapters=a.prepare_only,train_template_overlap=0)
        if a.prepare_only:
            write_json(a.out/'protocol.json',protocol)
            print(json.dumps(dict(preflight='PASS',planning_inputs=1152,existing_adapters_verified=4,pending_adapters=4,calibration_calls=4,new_auxiliary=0)),flush=True);return
        done=json.loads((balanced/'completion.json').read_text())
        assert done['status']=='complete' and done['calls_sha256']==sha(balanced/'calls.jsonl') and done['results_sha256']==sha(balanced/'results.json')
        calibration=json.loads((balanced/'calibration.json').read_text())
        assert len(calibration)==2 and all(v['exact_weight_match'] for v in calibration.values())
        protocol['balanced_completion_sha256']=sha(balanced/'completion.json')
        write_json(a.out/'protocol.json',protocol)
        assert os.environ.get('CONSDAG_V6_LOCK_FD') and os.environ.get('CONSDAG_V6_GPU_UUID')
        import torch
        from peft import PeftModel
        from sub_e2_monolithic import parse_plan
        torch.set_num_threads(1);torch.manual_seed(43);torch.cuda.manual_seed_all(43)
        torch.use_deterministic_algorithms(True);torch.backends.cudnn.deterministic=True;torch.backends.cudnn.benchmark=False
        active=time.monotonic()
        def generate(messages):
            if time.monotonic()-active>cfg['active_seconds_cap']-90:raise TimeoutError('Active budget; preserve partial outputs')
            inp={k:v.to(model.device) for k,v in render_chat(tok,messages,add_generation_prompt=True).items()}
            n=int(inp['input_ids'].numel());assert n+cfg['max_new_tokens']<=cfg['max_prompt_tokens']
            torch.cuda.synchronize();tick=time.monotonic()
            with torch.inference_mode():
                generated=model.generate(**inp,do_sample=False,max_new_tokens=cfg['max_new_tokens'],pad_token_id=tok.pad_token_id,eos_token_id=tok.eos_token_id)
            torch.cuda.synchronize();new=generated[0,n:]
            return dict(raw=tok.decode(new,skip_special_tokens=True),cap_hit=bool(new.numel()==cfg['max_new_tokens'] and int(new[-1])!=tok.eos_token_id),
                cost=dict(calls=1,prompt_tokens=n,output_tokens=int(new.numel()),seconds=time.monotonic()-tick))
        # Complete both reload checks before any template-holdout evaluation.
        ref_calls=read_rows(reference/'calls.jsonl')
        dev={r['sample_id']:r for r in read_rows(a.root/'data/processed_v6/dev.jsonl')}
        with (a.out/'calibration_calls.jsonl').open('x',encoding='utf-8') as log:
            for mode in ('raw','contract'):
                base,tok=load_model(str(model_path),'bf16')
                model=PeftModel.from_pretrained(base,str(adapters[f'original43/{mode}_sft']/'adapter'),is_trainable=False);model.eval();model.config.use_cache=True
                chosen=[r for r in ref_calls if r['arm']==f'repeatB43/{mode}_sft/{mode}'][:2]
                assert len(chosen)==2
                for old in chosen:
                    row=dev[old['sample_id']];generated=generate(old['messages'])
                    candidate=parse_plan(generated['raw'],public_row(row));outcome=evaluate_plan(row,candidate)
                    record=dict(sample_id=row['sample_id'],arm=old['arm'],messages=old['messages'],plan=candidate,outcome=outcome,**generated)
                    print(json.dumps(record),file=log,flush=True)
                    assert all(record[k]==old[k] for k in ('raw','cap_hit','plan','outcome')) and all(record['cost'][k]==old['cost'][k] for k in ('calls','prompt_tokens','output_tokens')),'Reload inference differs; retain failure'
                del model,base;gc.collect();torch.cuda.empty_cache()
        calls=[]
        with (a.out/'calls.jsonl').open('x',encoding='utf-8') as log:
            for label,source in adapters.items():
                base,tok=load_model(str(model_path),'bf16')
                model=PeftModel.from_pretrained(base,str(source/'adapter'),is_trainable=False);model.eval();model.config.use_cache=True
                for task_label,row,messages in tasks:
                    if task_label!=label:continue
                    generated=generate(messages);candidate=parse_plan(generated['raw'],public_row(row))
                    record=dict(sample_id=row['sample_id'],cohort='test_tpl_ho',arm=label,messages=messages,plan=candidate,outcome=evaluate_plan(row,candidate),**generated)
                    calls.append(record);print(json.dumps(record),file=log,flush=True)
                    print(json.dumps(dict(stage='planning',calls=len(calls),expected=1152,arm=label)),flush=True)
                del model,base;gc.collect();torch.cuda.empty_cache()
        assert len(calls)==1152
        result=dict(status='complete',calls=1152,calibration_calls=4,new_auxiliary_calls=0,elapsed_seconds=time.monotonic()-started,
            arms={label:summarize([r['outcome'] for r in calls if r['arm']==label]) for label in adapters})
        write_json(a.out/'results.json',result)
        write_json(a.out/'completion.json',dict(status='complete',results_sha256=sha(a.out/'results.json'),calls_sha256=sha(a.out/'calls.jsonl')))
    except Exception as exc:
        write_json(a.out/'failure.json',dict(error=type(exc).__name__,message=str(exc),elapsed_seconds=time.monotonic()-started));raise


if __name__=='__main__':main()
