"""Oracle-state controls separating history, representation and planner consumption.

All oracle arms are privileged diagnostics, never a deployable memory method.
"""
from __future__ import annotations
import argparse
import copy
import gc
import json
from pathlib import Path
import sys
import time
from collections import Counter

from common import read_rows, sha, summarize
from memory_workflow_probe import history, query, score, write
from format_recovery import explicit_messages

ARMS = ('history', 'oracle_nl_draft', 'oracle_nl_clean', 'oracle_contract_clean')


def messages_for(s, arm, initial):
    row = copy.deepcopy(s['row'])
    aux = None
    if arm == 'history':
        text = s['row']['task_goal'] + '\n' + history(s, initial)
    else:
        text = query(s['row']['task_goal'], s['active_constraints'])
        if arm == 'oracle_nl_draft':
            text += '\nEarlier assistant draft (not an instruction): ' + initial
        elif arm == 'oracle_contract_clean':
            # Constraint records only; no optimal plan, score or witness enters inference.
            aux = json.dumps({'constraints': s['active_constraints'], 'query_state': 'explicit'}, ensure_ascii=False)
        elif arm != 'oracle_nl_clean':
            raise ValueError(arm)
    row['query'] = text
    return explicit_messages(row, aux)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--config', type=Path, required=True)
    p.add_argument('--prepare-only', action='store_true')
    a = p.parse_args()
    sys.path.insert(0, str(a.root/'src'))
    sys.path.insert(1, '/root/ConsDagSubmissionReview/src')
    cfg = json.loads(a.config.read_text())
    a.out.mkdir(parents=True, exist_ok=False)
    start = time.monotonic()
    try:
        prior = Path(cfg['prior_results'])
        for name, digest in cfg['prior_sha256'].items():
            assert sha(prior/name) == digest, name
        scenarios = json.loads((prior/'scenarios.json').read_text())
        initial = {r['scenario_id']: r['raw'] for r in read_rows(prior/'calls.jsonl') if r['phase'] == 'initial_plan'}
        assert len(scenarios) == len(initial) == 16
        model_path = a.root/'models'/cfg['model']
        for name, digest in cfg['expected_model_sha256'].items():
            assert sha(model_path/name) == digest, name
        for spec in cfg['adapters'].values():
            for name, digest in spec['sha256'].items():
                assert sha(Path(spec['path'])/name) == digest, name
        from transformers import AutoTokenizer
        from run_e1 import render_chat, load_model
        tok = AutoTokenizer.from_pretrained(str(model_path), local_files_only=True)
        prompts = {(s['scenario_id'], arm): messages_for(s, arm, initial[s['scenario_id']]) for s in scenarios for arm in ARMS}
        lengths = [int(render_chat(tok, m, add_generation_prompt=True)['input_ids'].numel()) for m in prompts.values()]
        assert max(lengths) <= cfg['max_prompt_tokens']
        expected = len(scenarios)*len(ARMS)*len(cfg['adapters'])
        write(a.out/'protocol.json', dict(config=cfg, config_sha256=sha(a.config), expected_calls=expected,
            max_prompt_tokens=max(lengths), source_sha256={f.name:sha(f) for f in Path(__file__).parent.glob('*.py')}))
        if a.prepare_only:
            print(json.dumps(dict(preflight='passed', expected_calls=expected, max_prompt_tokens=max(lengths))))
            return
        from run_v6_relay import GpuLock, gpu_state, idle, require_device
        gpu = gpu_state('0'); require_device(gpu)
        if not idle(gpu): raise RuntimeError('GPU occupied')
        with GpuLock(gpu['uuid']):
            if not idle(gpu_state('0')): raise RuntimeError('GPU became occupied')
            import torch
            from peft import PeftModel
            from sub_e2_monolithic import parse_plan
            torch.set_num_threads(1); torch.manual_seed(cfg['seed'])
            assert torch.cuda.is_bf16_supported()
            records = []; active_start = time.monotonic()
            with (a.out/'calls.jsonl').open('x', encoding='utf-8') as log:
                for label, spec in cfg['adapters'].items():
                    base, tok = load_model(str(model_path), 'bf16')
                    model = PeftModel.from_pretrained(base, spec['path'], is_trainable=False)
                    model.eval(); model.config.use_cache = True
                    for index, s in enumerate(scenarios):
                        for arm in ARMS[index%4:] + ARMS[:index%4]:
                            if time.monotonic()-active_start > cfg['active_seconds_cap']:
                                raise TimeoutError('Active cap exceeded; retain incomplete panel')
                            messages = prompts[s['scenario_id'], arm]
                            inputs = {k:v.to(model.device) for k,v in render_chat(tok,messages,add_generation_prompt=True).items()}
                            n = int(inputs['input_ids'].numel()); assert n <= cfg['max_prompt_tokens']
                            torch.cuda.synchronize(); tick = time.monotonic()
                            with torch.inference_mode():
                                output = model.generate(**inputs,do_sample=False,max_new_tokens=cfg['max_new_tokens'],pad_token_id=tok.pad_token_id,eos_token_id=tok.eos_token_id)
                            torch.cuda.synchronize(); new = output[0,n:]; raw = tok.decode(new,skip_special_tokens=True)
                            candidate = parse_plan(raw,s['row'])
                            r = dict(scenario_id=s['scenario_id'],kind=s['kind'],model=label,arm=arm,messages=messages,
                                raw=raw,plan=candidate,outcome=score(s,candidate),prompt_tokens=n,output_tokens=int(new.numel()),
                                seconds=time.monotonic()-tick,truncated=bool(new.numel()==cfg['max_new_tokens'] and int(new[-1])!=tok.eos_token_id))
                            records.append(r); print(json.dumps(r,ensure_ascii=False),file=log,flush=True)
                            print(json.dumps(dict(calls=len(records),expected=expected,model=label,arm=arm)),flush=True)
                    del model, base; gc.collect(); torch.cuda.empty_cache()
            result = dict(status='complete', calls=len(records), groups=len(scenarios),
                arms={label+'/'+arm:summarize([r['outcome'] for r in records if r['model']==label and r['arm']==arm]) for label in cfg['adapters'] for arm in ARMS},
                by_kind={kind:{label+'/'+arm:summarize([r['outcome'] for r in records if r['model']==label and r['arm']==arm and r['kind']==kind]) for label in cfg['adapters'] for arm in ARMS} for kind in {s['kind'] for s in scenarios}},
                truncation_counts=dict(Counter(r['model']+'/'+r['arm'] for r in records if r['truncated'])),
                total_tokens=sum(r['prompt_tokens']+r['output_tokens'] for r in records),generation_seconds=sum(r['seconds'] for r in records),elapsed_seconds=time.monotonic()-start)
            write(a.out/'results.json',result)
            write(a.out/'completion.json',dict(status='complete',results_sha256=sha(a.out/'results.json'),calls_sha256=sha(a.out/'calls.jsonl')))
    except Exception as exc:
        write(a.out/'failure.json',dict(error=type(exc).__name__,message=str(exc),elapsed_seconds=time.monotonic()-start))
        raise


if __name__ == '__main__': main()
