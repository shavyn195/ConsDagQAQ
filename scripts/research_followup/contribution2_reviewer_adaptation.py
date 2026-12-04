"""Frozen reviewer adaptation factorial: no new training or projection tuning."""
import argparse
import gc
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from common import read_rows, sha, summarize
from contribution2_binding_review import tasks_for, consume, write_json
from run_e1 import strict_parse

POLICIES = ('unreviewed', 'whole_triggered', 'whole_always', 'blind_triggered', 'blind_always')


def adapted_tasks(panel):
    tasks, assignments = tasks_for(panel)
    tasks = [t for t in tasks if t['arm'] in ('whole_review', 'blind_compile')]
    assignments = [dict(a, keys={k: v for k, v in a['keys'].items()
                                if k in ('whole_review', 'blind_compile')}) for a in assignments]
    return tasks, assignments


def decisions_for(panel, assignments, calls, reviewer_seed):
    calls = {c['key']: c for c in calls}
    decisions = []
    for item, assignment in zip(panel, assignments):
        row = item['row']
        for policy in POLICIES:
            use = policy != 'unreviewed' and (policy.endswith('_always') or assignment['triggered'])
            arm = 'whole_review' if policy.startswith('whole') else 'blind_compile'
            key = assignment['keys'][arm] if use else None
            parsed = strict_parse(calls[key]['raw'] if use else item['compiler_raw'])
            candidate, outcome = consume(row, parsed)
            decisions.append(dict(sample_id=row['sample_id'], compiler_seed=item['compiler_seed'],
                reviewer_seed=reviewer_seed, split=item['split'], stratum=item['stratum'],
                triggered=assignment['triggered'], policy=policy, call_key=key,
                applied_contract=parsed, plan=candidate, outcome=outcome))
    return decisions


def main():
    p = argparse.ArgumentParser()
    for n in ('root', 'config', 'out'): p.add_argument('--'+n, type=Path, required=True)
    p.add_argument('--prepare-only', action='store_true'); a = p.parse_args()
    cfg = json.loads(a.config.read_text()); checkout = a.config.parents[1]
    a.out.mkdir(parents=True, exist_ok=True)
    assert not (a.out/'protocol.json').exists(), 'Preserve existing run'
    started = time.monotonic()
    try:
        assert sha(checkout/cfg['panel']) == cfg['panel_sha256']
        panel = read_rows(checkout/cfg['panel']); tasks, assignments = adapted_tasks(panel)
        assert len(panel) == 450 and len(tasks) == 379
        dependency = Path(cfg['dependency'])
        for n, digest in cfg['reference_sha256'].items(): assert sha(dependency/n) == digest, n
        previous = json.loads((dependency/'protocol.json').read_text())
        assert previous['config']['panel_sha256'] == cfg['panel_sha256']
        old_calls = {c['key']: c for c in read_rows(dependency/'calls.jsonl')}
        for t in tasks: assert all(old_calls[t['key']][k] == v for k, v in t.items())
        model_path = a.root/'models'/cfg['model']
        assert {f.relative_to(model_path).as_posix(): sha(f) for f in model_path.rglob('*') if f.is_file()} == cfg['model_sha256']
        for seed in cfg['reviewer_seeds']:
            source = a.root/f'outputs/e1_v6/Qwen3-4B-v6-seed{seed}'
            assert sha(source/'completion.json') == cfg['adapter_sources'][str(seed)]['completion_sha256']
            done = json.loads((source/'completion.json').read_text())
            assert done['status'] == 'complete' and done['seed'] == seed
            hashes = {f.name: sha(f) for f in (source/'adapter').iterdir() if f.is_file()}
            assert hashes == cfg['adapter_sources'][str(seed)]['adapter_sha256']
            for n in ('adapter_config.json', 'adapter_model.safetensors'):
                assert hashes[n] == done['artifact_sha256']['adapter/'+n]
        from transformers import AutoTokenizer
        from run_e1 import load_model, render_chat
        tok = AutoTokenizer.from_pretrained(str(model_path), local_files_only=True)
        lengths = {t['key']: int(render_chat(tok, t['messages'], add_generation_prompt=True)['input_ids'].numel()) for t in tasks}
        assert lengths == {k: previous['prompt_lengths'][k] for k in lengths}
        assert max(lengths.values())+cfg['max_new_tokens'] <= cfg['max_prompt_tokens']
        calibration = [next(t for t in tasks if t['arm'] == arm) for arm in ('whole_review', 'blind_compile')]
        protocol = dict(config=cfg, config_sha256=sha(a.config), assignments=assignments,
            prompt_lengths=lengths, expected_calls=len(tasks)*len(cfg['reviewer_seeds']),
            calibration_keys=[t['key'] for t in calibration],
            source_sha256={f.relative_to(checkout).as_posix(): sha(f) for folder in ('src','scripts/research_followup') for f in (checkout/folder).glob('*.py')})
        write_json(a.out/'protocol.json', protocol)
        if a.prepare_only:
            print(json.dumps(dict(status='preflight_passed',calls=1137,calibration=2,adapters=3,max_input=max(lengths.values()))),flush=True);return
        assert os.environ.get('CONSDAG_V6_LOCK_FD') and os.environ.get('CONSDAG_V6_GPU_UUID')
        import torch
        from peft import PeftModel
        torch.set_num_threads(1); torch.manual_seed(cfg['seed'])
        active = time.monotonic(); model, tok = load_model(str(model_path),'bf16')
        model.eval(); model.config.use_cache = True
        write_json(a.out/'runtime.json',dict(torch=torch.__version__,cuda=torch.version.cuda,
            gpu=torch.cuda.get_device_name(),precision='bf16',load_seconds=time.monotonic()-active))
        def generate(task):
            if time.monotonic()-active > cfg['active_seconds_cap']-90: raise TimeoutError('Preserve partial outputs at active cap')
            inp={k:v.to(model.device) for k,v in render_chat(tok,task['messages'],add_generation_prompt=True).items()}
            n=int(inp['input_ids'].numel());assert n==lengths[task['key']]
            torch.cuda.synchronize();tick=time.monotonic()
            with torch.inference_mode():
                output=model.generate(**inp,do_sample=False,max_new_tokens=cfg['max_new_tokens'],pad_token_id=tok.pad_token_id,eos_token_id=tok.eos_token_id)
            torch.cuda.synchronize();new=output[0,n:]
            return dict(**task,raw=tok.decode(new,skip_special_tokens=True),
                cap_hit=bool(new.numel()==cfg['max_new_tokens'] and int(new[-1])!=tok.eos_token_id),
                cost=dict(calls=1,prompt_tokens=n,output_tokens=int(new.numel()),seconds=time.monotonic()-tick))
        with (a.out/'calibration_calls.jsonl').open('x',encoding='utf-8') as log:
            for task in calibration:
                record=generate(task);print(json.dumps(record,ensure_ascii=False),file=log,flush=True)
                old=old_calls[task['key']]
                assert all(record[k]==old[k] for k in ('raw','cap_hit','messages'))
                assert all(record['cost'][k]==old['cost'][k] for k in ('calls','prompt_tokens','output_tokens')), 'Base calibration differs'
        del model;gc.collect();torch.cuda.empty_cache()
        calls=[]
        with (a.out/'calls.jsonl').open('x',encoding='utf-8') as log:
            for seed in cfg['reviewer_seeds']:
                base,tok=load_model(str(model_path),'bf16')
                adapter=a.root/f'outputs/e1_v6/Qwen3-4B-v6-seed{seed}/adapter'
                model=PeftModel.from_pretrained(base,str(adapter),is_trainable=False)
                model.eval();model.config.use_cache=True
                for task in tasks:
                    record=dict(reviewer_seed=seed,**generate(task));calls.append(record)
                    print(json.dumps(record,ensure_ascii=False),file=log,flush=True)
                    print(json.dumps(dict(stage='adapted_review',reviewer_seed=seed,calls=len(calls),expected=1137)),flush=True)
                del model,base;gc.collect();torch.cuda.empty_cache()
        # Freeze every model output before reading gold to evaluate any policy.
        decisions=[]
        for seed in cfg['reviewer_seeds']:
            decisions.extend(decisions_for(panel,assignments,[c for c in calls if c['reviewer_seed']==seed],seed))
        with (a.out/'decisions.jsonl').open('x',encoding='utf-8') as log:
            for d in decisions:print(json.dumps(d,ensure_ascii=False),file=log)
        results=dict(status='complete',calls=len(calls),decisions=len(decisions),elapsed_seconds=time.monotonic()-started,
            summaries={f'reviewer{seed}/{policy}':summarize([d['outcome'] for d in decisions if d['reviewer_seed']==seed and d['policy']==policy]) for seed in cfg['reviewer_seeds'] for policy in POLICIES})
        write_json(a.out/'results.json',results)
        write_json(a.out/'completion.json',dict(status='complete',results_sha256=sha(a.out/'results.json'),calls_sha256=sha(a.out/'calls.jsonl'),decisions_sha256=sha(a.out/'decisions.jsonl')))
    except Exception as exc:
        write_json(a.out/'failure.json',dict(error=type(exc).__name__,message=str(exc),elapsed_seconds=time.monotonic()-started));raise


if __name__=='__main__':main()
