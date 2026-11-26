"""Frozen-weight paired wording diagnostic; no new training or changed targets."""
from __future__ import annotations
import argparse
from contextlib import nullcontext
import gc
import json
from pathlib import Path
import sys
import time

from common import evaluate_plan, paired, public_row, read_rows, sha, summarize
from fixed_planner import summary_messages
from format_recovery import explicit_messages


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False), encoding='utf-8')


def validate_pairs(challenge, mapping, source):
    pairs = {r['rewritten_sample_id']: r['source_sample_id'] for r in mapping}
    assert len(pairs) == len(challenge) == 48
    assert len({r['group_id'] for r in challenge}) == 24
    for row in challenge:
        original = source[pairs[row['sample_id']]]
        assert row['wording_provenance']['source_sample_id'] == original['sample_id']
        assert row['variant'] == original['variant'] and row['variant'] in ('explicit', 'none')
        assert row['group_id'] == original['group_id'] and row['task'] == original['task']
        assert row['catalog'] == original['catalog']
        assert row['witness_plan'] == original['witness_plan'] and row['query'] != original['query']
        core = lambda r: sorted(json.dumps({k: v for k, v in c.items() if k != 'evidence_span'}, sort_keys=True)
                                for c in r['gold']['constraints'])
        assert core(row) == core(original)
        assert row['gold']['query_state'] == original['gold']['query_state']
    return pairs


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--config', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--prepare-only', action='store_true')
    a = p.parse_args()
    sys.path.insert(0, str(a.root / 'src'))
    sys.path.insert(1, '/root/ConsDagSubmissionReview/src')
    cfg = json.loads(a.config.read_text())
    checkout = a.config.parents[1]
    a.out.mkdir(parents=True, exist_ok=True)
    assert not (a.out / 'protocol.json').exists(), 'Preserve prior run artifacts'
    started = time.monotonic()
    try:
        for key in ('challenge', 'manifest'):
            assert sha(checkout / cfg[key]) == cfg[key + '_sha256']
        challenge = read_rows(checkout / cfg['challenge'])
        manifest = json.loads((checkout / cfg['manifest']).read_text())
        fair = Path(cfg['fair'])
        done = json.loads((fair / 'completion.json').read_text()) if (fair / 'completion.json').exists() else {}
        if done:
            assert done['status'] == 'complete'
            assert done['results_sha256'] == sha(fair / 'results.json') and done['calls_sha256'] == sha(fair / 'calls.jsonl')
        elif not a.prepare_only:
            raise ValueError('The full main experiment must complete before wording inference')
        fair_protocol = json.loads((fair / 'protocol.json').read_text())
        dev = {r['sample_id']: r for r in read_rows(a.root / 'data/processed_v6/dev.jsonl')}
        sources = {sid: dev[sid] for sid in fair_protocol['independent_sample_ids']}
        mapping = validate_pairs(challenge, manifest['mapping'], sources)
        prior = [r for r in read_rows(fair / 'calls.jsonl') if r['cohort'] == 'independent'
                 and r['sample_id'] in mapping.values() and r['arm'] in cfg['arms']] if done else []
        if done: assert len(prior) == 144
        model_path = a.root / 'models' / cfg['model']
        parent = json.loads((Path(cfg['parent']) / 'protocol.json').read_text())
        assert {f.relative_to(model_path).as_posix(): sha(f) for f in model_path.rglob('*') if f.is_file()} == parent['model_sha256']
        compiler = a.root / 'outputs/e1_v6/Qwen3-4B-v6-seed42/adapter'
        fixed = json.loads((Path(cfg['fixed']) / 'protocol.json').read_text())
        assert {f.name: sha(f) for f in compiler.iterdir() if f.is_file()} == fixed['adapter_sha256']
        adapters = {'raw_sft/raw': Path(cfg['matched']) / 'raw_sft/adapter',
                    'generic_sft/generic': fair / 'generic_sft/adapter',
                    'contract_sft/contract': Path(cfg['matched']) / 'contract_sft/adapter'}
        pending = []
        for path in adapters.values():
            if not path.exists() and a.prepare_only and path == adapters['generic_sft/generic']:
                pending.append(str(path)); continue
            trained = json.loads((path.parent / 'training.json').read_text())
            assert trained['status'] == 'complete'
            assert {f.name: sha(f) for f in path.iterdir() if f.is_file()} == trained['adapter_sha256']
        from run_e1 import chat_messages, load_model, render_chat
        from transformers import AutoTokenizer
        tok = AutoTokenizer.from_pretrained(str(model_path), local_files_only=True)
        for row in challenge:
            for messages in (summary_messages(public_row(row)), chat_messages(public_row(row))):
                assert render_chat(tok, messages, add_generation_prompt=True)['input_ids'].numel() + 2048 <= cfg['max_prompt_tokens']
        protocol = dict(config=cfg, config_sha256=sha(a.config), sample_ids=[r['sample_id'] for r in challenge],
                        source_sample_ids=mapping, expected_auxiliary_calls=96, expected_planning_calls=144,
                        fair_results_sha256=sha(fair / 'results.json') if done else None,
                        fair_calls_sha256=sha(fair / 'calls.jsonl') if done else None, pending_adapters=pending,
                        source_sha256={f.name: sha(f) for f in Path(__file__).parent.glob('*.py')})
        write_json(a.out / 'protocol.json', protocol)
        if a.prepare_only:
            print(json.dumps(dict(preflight='passed', auxiliary_calls=96, planning_calls=144,
                                  pending_main_completion=not bool(done), pending_adapters=pending)), flush=True)
            return
        from run_v6_relay import GpuLock, gpu_state, idle, require_device
        gpu = gpu_state('0'); require_device(gpu)
        if not idle(gpu): raise RuntimeError('GPU occupied; preserve queue ownership')
        with GpuLock(gpu['uuid']):
            if not idle(gpu_state('0')): raise RuntimeError('GPU became occupied')
            import torch
            from peft import PeftModel
            from sub_e2_monolithic import parse_plan
            torch.set_num_threads(1); torch.manual_seed(cfg['seed'])
            active = time.monotonic()
            def generate(messages, limit, disable=False):
                if time.monotonic() - active >= cfg['active_seconds_cap'] - 60:
                    raise TimeoutError('Wording diagnostic budget reached; partial output retained')
                inputs = {k: v.to(model.device) for k, v in render_chat(tok, messages, add_generation_prompt=True).items()}
                n = int(inputs['input_ids'].numel()); assert n + limit <= cfg['max_prompt_tokens']
                torch.cuda.synchronize(); tick = time.monotonic()
                with model.disable_adapter() if disable else nullcontext():
                    with torch.inference_mode():
                        out = model.generate(**inputs, do_sample=False, max_new_tokens=limit,
                                             pad_token_id=tok.pad_token_id, eos_token_id=tok.eos_token_id)
                torch.cuda.synchronize(); new = out[0, n:]
                return dict(raw=tok.decode(new, skip_special_tokens=True),
                            cap_hit=bool(new.numel() == limit and int(new[-1]) != tok.eos_token_id),
                            cost=dict(calls=1, prompt_tokens=n, output_tokens=int(new.numel()), seconds=time.monotonic() - tick))
            base, tok = load_model(str(model_path), 'bf16')
            model = PeftModel.from_pretrained(base, str(compiler), is_trainable=False)
            model.eval(); model.config.use_cache = True
            cache = {}
            with (a.out / 'first_stage_calls.jsonl').open('x', encoding='utf-8') as log:
                for index, row in enumerate(challenge):
                    for mode in (('generic', 'contract') if index % 2 == 0 else ('contract', 'generic')):
                        messages = summary_messages(public_row(row)) if mode == 'generic' else chat_messages(public_row(row))
                        record = dict(sample_id=row['sample_id'], mode=mode, messages=messages,
                                      **generate(messages, cfg['first_stage_max_new_tokens'], mode == 'generic'))
                        cache[(row['sample_id'], mode)] = record
                        print(json.dumps(record), file=log, flush=True)
                        print(json.dumps(dict(stage='auxiliary', calls=len(cache), expected=96)), flush=True)
            del model, base; gc.collect(); torch.cuda.empty_cache()
            records = []
            with (a.out / 'calls.jsonl').open('x', encoding='utf-8') as log:
                for arm in cfg['arms']:
                    base, tok = load_model(str(model_path), 'bf16')
                    model = PeftModel.from_pretrained(base, str(adapters[arm]), is_trainable=False)
                    model.eval(); model.config.use_cache = True
                    mode = arm.split('/')[1]
                    for row in challenge:
                        messages = explicit_messages(row, None if mode == 'raw' else cache[(row['sample_id'], mode)]['raw'])
                        generated = generate(messages, cfg['max_new_tokens'])
                        candidate = parse_plan(generated['raw'], public_row(row))
                        record = dict(sample_id=row['sample_id'], source_sample_id=mapping[row['sample_id']], arm=arm,
                                      messages=messages, plan=candidate, outcome=evaluate_plan(row, candidate), **generated)
                        records.append(record); print(json.dumps(record), file=log, flush=True)
                        print(json.dumps(dict(stage='planning', calls=len(records), expected=144, arm=arm)), flush=True)
                    del model, base; gc.collect(); torch.cuda.empty_cache()
            contrasts = {}
            for arm in cfg['arms']:
                rewritten = [dict(r['outcome'], sample_id=r['source_sample_id']) for r in records if r['arm'] == arm]
                original = [r['outcome'] for r in prior if r['arm'] == arm]
                contrasts[arm] = paired(rewritten, original)
            results = dict(status='complete', elapsed_seconds=time.monotonic() - started,
                           original_paired_subset={arm: summarize([r['outcome'] for r in prior if r['arm'] == arm]) for arm in cfg['arms']},
                           rewritten={arm: summarize([r['outcome'] for r in records if r['arm'] == arm]) for arm in cfg['arms']},
                           rewritten_minus_original_faithful=contrasts,
                           residual_auxiliary_caps={mode: sum(r['cap_hit'] for r in cache.values() if r['mode'] == mode) for mode in ('generic', 'contract')},
                           scope=cfg['scope'])
            write_json(a.out / 'results.json', results)
            write_json(a.out / 'completion.json', dict(status='complete', results_sha256=sha(a.out / 'results.json'),
                                                       calls_sha256=sha(a.out / 'calls.jsonl'), auxiliary_sha256=sha(a.out / 'first_stage_calls.jsonl')))
    except Exception as exc:
        write_json(a.out / 'failure.json', dict(error=type(exc).__name__, message=str(exc), elapsed_seconds=time.monotonic() - started))
        raise


if __name__ == '__main__': main()
