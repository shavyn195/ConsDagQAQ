"""Server-only matched conditional-classifier training and complete evaluation."""
from __future__ import annotations
import argparse
from collections import defaultdict
import gc
import json
import os
from pathlib import Path
import random
import sys
import time

from cap_binding_data import CHOICES, read_rows, sha


def save(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False), encoding='utf8')


def pair_losses(logits, labels, pair_indices, margin):
    """CE; changed-target margin; unchanged-target symmetric distribution KL."""
    import torch
    import torch.nn.functional as F
    ce = F.cross_entropy(logits, labels)
    changes, stable = [], []
    logp = logits.log_softmax(-1)
    for i, j in pair_indices:
        a, b = int(labels[i]), int(labels[j])
        if a != b:
            difference = logits[i, a] - logits[i, b] + logits[j, b] - logits[j, a]
            changes.append(torch.relu(margin - difference) / 2)
        else:
            stable.append(((logp[i].exp() - logp[j].exp()) * (logp[i] - logp[j])).sum() / 2)
    zero = logits.sum() * 0
    return ce, torch.stack(changes).mean() if changes else zero, torch.stack(stable).mean() if stable else zero


def train(model, tok, rows, encoded, option_ids, cfg, out, arm):
    import torch
    from peft import LoraConfig, get_peft_model
    from peft.tuners.lora import model as peft_lora_model
    if hasattr(peft_lora_model, 'dispatch_torchao'):
        peft_lora_model.dispatch_torchao = lambda *_a, **_k: None
    torch.manual_seed(cfg['seed'])
    model = get_peft_model(model, LoraConfig(r=cfg['lora_rank'], lora_alpha=cfg['lora_alpha'],
        lora_dropout=cfg['lora_dropout'], target_modules=cfg['target_modules'], task_type='CAUSAL_LM'))
    model.config.use_cache = False
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant': False})
    model.train()
    params = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(params, lr=cfg['learning_rate'], weight_decay=cfg['weight_decay'])
    groups = defaultdict(list)
    for row in rows:
        groups[row['group']].append(row)
    ordered = list(groups)
    random.Random(cfg['seed']).shuffle(ordered)
    assert len(ordered) == cfg['train_groups'] and len(ordered) % cfg['groups_per_step'] == 0
    start = time.monotonic()
    token_count = 0
    with (out / 'train_steps.jsonl').open('x') as log:
        for step, offset in enumerate(range(0, len(ordered), cfg['groups_per_step']), 1):
            if time.monotonic() - start > cfg['train_seconds_cap_per_arm'] - 60:
                model.save_pretrained(out / 'partial_adapter')
                raise TimeoutError('Preserved incomplete training; do not evaluate as final')
            tick = time.monotonic()
            optimizer.zero_grad(set_to_none=True)
            losses = []
            row_ids = []
            for group in ordered[offset:offset + cfg['groups_per_step']]:
                batch = groups[group]
                assert len(batch) == cfg['rows_per_group'] == 6
                logits = []
                for row in batch:
                    ids = torch.tensor([encoded[row['id']]], device=model.device)
                    # Qwen3 supports last-position-only logits; no labels are given to the base model.
                    result = model(input_ids=ids, attention_mask=torch.ones_like(ids), use_cache=False, logits_to_keep=1)
                    logits.append(result.logits[0, -1, option_ids].float())
                    token_count += ids.numel()
                    row_ids.append(row['id'])
                labels = torch.tensor([CHOICES.index(r['label']) for r in batch], device=model.device)
                assert all(batch[i]['target'] == batch[i + 3]['target'] for i in range(3))
                ce, change, stable = pair_losses(torch.stack(logits), labels, [(i, i + 3) for i in range(3)], cfg['margin'])
                loss = ce + (cfg['change_weight'] if arm in ('change', 'consistent') else 0) * change
                loss = loss + (cfg['consistency_weight'] if arm == 'consistent' else 0) * stable
                assert torch.isfinite(loss), (arm, step)
                (loss / cfg['groups_per_step']).backward()
                losses.append([float(x.detach()) for x in (loss, ce, change, stable)])
                del logits, result, ce, change, stable, loss
            norm = torch.nn.utils.clip_grad_norm_(params, 1., error_if_nonfinite=True)
            optimizer.step()
            assert all(torch.isfinite(p).all() for p in params)
            record = dict(step=step, rows=row_ids, loss_components=losses, grad_norm=float(norm),
                seconds=time.monotonic() - tick, input_tokens=token_count)
            print(json.dumps(record), file=log, flush=True)
            print(json.dumps(dict(arm=arm, train_step=step, total_steps=len(ordered)//2, seconds=record['seconds'])), flush=True)
    optimizer.zero_grad(set_to_none=True)
    del optimizer, params
    model.save_pretrained(out / 'adapter')
    save(out / 'training.json', dict(status='complete', steps=step, examples=len(rows), input_tokens=token_count,
        seconds=time.monotonic() - start, adapter_sha256={p.name: sha(p) for p in (out / 'adapter').iterdir() if p.is_file()}))
    model.gradient_checkpointing_disable()
    model.config.use_cache = True
    model.eval()
    return model


def evaluate(model, rows, encoded, option_ids, out, arm):
    import torch
    model.eval()
    start = time.monotonic()
    with (out / 'predictions.jsonl').open('x', encoding='utf8') as log:
        for i, row in enumerate(rows):
            ids = torch.tensor([encoded[row['id']]], device=model.device)
            torch.cuda.synchronize()
            tick = time.monotonic()
            with torch.inference_mode():
                result = model(input_ids=ids, attention_mask=torch.ones_like(ids), use_cache=False, logits_to_keep=1)
                logits = result.logits[0, -1, option_ids].float()
            torch.cuda.synchronize()
            scores = logits.tolist()
            record = dict(id=row['id'], group=row['group'], split=row['split'], target=row['target'],
                arm=arm, prediction=CHOICES[max(range(len(scores)), key=scores.__getitem__)], logits=scores,
                input_tokens=ids.numel(), seconds=time.monotonic() - tick)
            print(json.dumps(record, ensure_ascii=False), file=log, flush=True)
            if (i + 1) % 50 == 0:
                print(json.dumps(dict(arm=arm, evaluated=i + 1, total=len(rows))), flush=True)
    save(out / 'evaluation.json', dict(queries=len(rows), seconds=time.monotonic() - start,
        predictions_sha256=sha(out / 'predictions.jsonl')))


def main(root, prepare_only):
    sys.path.insert(0, '/root/ConsDagV6Frozen/src')
    from run_e1 import load_model, render_chat
    from transformers import AutoTokenizer
    cfg = json.loads((root / 'config.json').read_text())
    manifest = json.loads((root / 'panel/manifest.json').read_text())
    assert sha(root / 'config.json') == manifest['config_sha256']
    for name, digest in manifest['hashes'].items():
        assert sha(root / 'panel' / name) == digest
    for name in ['cap_binding_runner.py', 'cap_binding_data.py', 'cap_binding_waiter.py']:
        assert sha(Path(__file__).with_name(name)) == manifest['source_sha256'][name]
    training = read_rows(root / 'panel/train.jsonl')
    evaluation = read_rows(root / 'panel/eval.jsonl')
    assert all('label' not in r for r in evaluation)
    tok = AutoTokenizer.from_pretrained(cfg['model_path'], local_files_only=True)
    options = [tok(c, add_special_tokens=False).input_ids for c in CHOICES]
    assert all(len(ids) == 1 for ids in options) and len({ids[0] for ids in options}) == len(CHOICES)
    option_ids = [ids[0] for ids in options]
    encoded = {r['id']: render_chat(tok, r['messages'], add_generation_prompt=True)['input_ids'][0].tolist()
               for r in training + evaluation}
    assert len(encoded) == len(training) + len(evaluation)
    for rows, maximum in [(training, cfg['max_train_tokens']), (evaluation, cfg['max_eval_tokens'])]:
        assert max(len(encoded[r['id']]) for r in rows) <= maximum
    preflight = dict(train_rows=len(training), evaluation_queries=len(evaluation), option_ids=option_ids,
        max_train_tokens=max(len(encoded[r['id']]) for r in training),
        max_eval_tokens=max(len(encoded[r['id']]) for r in evaluation),
        train_input_tokens=sum(len(encoded[r['id']]) for r in training),
        eval_input_tokens=sum(len(encoded[r['id']]) for r in evaluation),
        manifest_sha256=sha(root / 'panel/manifest.json'), loader_sha256=sha(Path('/root/ConsDagV6Frozen/src/run_e1.py')),
        model_sha256={p.name: sha(p) for p in Path(cfg['model_path']).iterdir() if p.is_file()})
    if prepare_only:
        save(root / 'preflight.json', preflight)
        print(json.dumps({k: v for k, v in preflight.items() if 'sha' not in k}))
        return
    assert os.environ.get('CONSDAG_V6_LOCK_FD') and os.environ['CONSDAG_V6_GPU_UUID'] == cfg['gpu_uuid']
    import torch
    assert torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    torch.set_num_threads(1)
    # Analytic loss/gradient smoke: same distributions have zero consistency cost.
    toy = torch.tensor([[2., -1.], [2., -1.]], requires_grad=True)
    ce, change, stable = pair_losses(toy, torch.tensor([0, 0]), [(0, 1)], 2.)
    assert float(stable) == 0 and float(change) == 0 and ce > 0
    (ce + stable).backward()
    assert torch.isfinite(toy.grad).all() and toy.grad[0, 0] < 0
    results = root / 'results'
    results.mkdir(exist_ok=False)
    save(results / 'preflight.json', preflight)
    save(results / 'runtime.json', dict(torch=torch.__version__, cuda=torch.version.cuda, gpu=torch.cuda.get_device_name(),
        config=cfg, choices=CHOICES, decoding='one forward query; restricted option logits argmax; no sampling'))
    start = time.monotonic()
    for arm in cfg['arms']:
        out = results / arm
        out.mkdir()
        torch.manual_seed(cfg['seed'])
        torch.cuda.reset_peak_memory_stats()
        model, loaded_tok = load_model(cfg['model_path'], 'bf16')
        assert loaded_tok.get_vocab() == tok.get_vocab()
        if arm != 'zero':
            model = train(model, tok, training, encoded, option_ids, cfg, out, arm)
        evaluate(model, evaluation, encoded, option_ids, out, arm)
        save(out / 'complete.json', dict(status='complete', peak_memory_bytes=torch.cuda.max_memory_allocated()))
        del model, loaded_tok
        gc.collect()
        torch.cuda.empty_cache()
    save(results / 'completion.json', dict(status='complete', arms=cfg['arms'],
        inference_queries=len(evaluation) * len(cfg['arms']), seconds=time.monotonic() - start))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    main(args.root, args.prepare_only)
