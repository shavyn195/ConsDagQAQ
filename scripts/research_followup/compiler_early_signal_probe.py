"""Frozen, train-only compiler reward signal census; no optimizer or updates."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import random
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'src'))
from common import read_rows, sha
from compiler_reward_components import explicit_messages, parse_plan, outcome_vector
from compiler_reward_objective import assign_group


def write_new(path, value):
    with Path(path).open('x', encoding='utf8') as handle:
        json.dump(value, handle, indent=2, ensure_ascii=False)


def validate_panel(panel, training, cfg):
    assert len(panel) == cfg['train_rows']
    assert len({r['sample_id'] for r in panel}) == len(panel)
    source = {r['sample_id']: r for r in training}
    assert len(source) == len(training)
    groups = defaultdict(list)
    for row in panel:
        assert source[row['sample_id']] == row, row['sample_id']
        groups[row['group_id']].append(row['variant'])
    assert len(groups) == cfg['groups']
    assert all(sorted(variants) == ['explicit', 'implicit', 'none'] for variants in groups.values())


def compare_advantages(merged, separate, cfg):
    denominator = sum(x*x for x in merged)
    scale = sum(a*b for a, b in zip(merged, separate))/denominator if denominator else 0.0
    residual = max(abs(b-scale*a) for a, b in zip(merged, separate))
    tolerance = cfg['noncollinearity_absolute_tolerance'] + cfg['noncollinearity_relative_tolerance']*max(map(abs, separate))
    return dict(best_scale=scale, max_residual=residual, tolerance=tolerance,
                noncollinear=residual > tolerance)


def group_record(items, cfg):
    kwargs = dict(action_spans=[], n_constraints=1, mode='sequence', epsilon=cfg['advantage_epsilon'])
    merged = assign_group(items, separation='merged', **kwargs)
    separate = assign_group(items, separation='separate', **kwargs)
    ma = [x['advantage_pre_whiten'] for x in merged]
    sa = [x['advantage_pre_whiten'] for x in separate]
    fs = [r['signal']['functional'] for r in items]
    cs = [r['signal']['semantic'] for r in items]
    return dict(sample_id=items[0]['sample_id'], group_id=items[0]['group_id'], variant=items[0]['variant'],
                functional=fs, semantic=cs, functional_variable=len(set(fs)) > 1,
                constraint_variable=len(set(cs)) > 1,
                functional_variance=sum((f-sum(fs)/len(fs))**2 for f in fs)/len(fs),
                constraint_variance=sum((c-sum(cs)/len(cs))**2 for c in cs)/len(cs),
                raw_unique=len({r['raw'] for r in items}),
                parsed_unique=len({json.dumps(r['plan'], sort_keys=True) for r in items}),
                malformed=sum(r['plan'] is None for r in items), cap_hits=sum(r['cap_hit'] for r in items),
                merged_advantage=ma, separate_advantage=sa, **compare_advantages(ma, sa, cfg))


def summarize(groups, cfg):
    def subset(rows):
        return dict(prompts=len(rows), rollouts=len(rows)*cfg['samples_per_prompt'],
                    functional_variable_prompts=sum(r['functional_variable'] for r in rows),
                    constraint_variable_prompts=sum(r['constraint_variable'] for r in rows),
                    both_variable_prompts=sum(r['functional_variable'] and r['constraint_variable'] for r in rows),
                    noncollinear_prompts=sum(r['noncollinear'] for r in rows),
                    functional_mean=sum(sum(r['functional']) for r in rows)/(len(rows)*cfg['samples_per_prompt']),
                    constraint_mean=sum(sum(r['semantic']) for r in rows)/(len(rows)*cfg['samples_per_prompt']),
                    raw_variable_prompts=sum(r['raw_unique'] > 1 for r in rows),
                    parsed_variable_prompts=sum(r['parsed_unique'] > 1 for r in rows),
                    malformed=sum(r['malformed'] for r in rows), cap_hits=sum(r['cap_hits'] for r in rows))
    all_rows = subset(groups)
    gate = (all_rows['functional_variable_prompts'] >= cfg['minimum_function_variable_prompts']
            and all_rows['constraint_variable_prompts'] >= cfg['minimum_constraint_variable_prompts']
            and all_rows['noncollinear_prompts'] >= cfg['minimum_noncollinear_prompts'])
    return dict(all=all_rows, by_variant={v: subset([r for r in groups if r['variant'] == v])
                                        for v in ('explicit', 'implicit', 'none')},
                suggest_full_factorial_grpo=gate,
                interpretation=('Enough distinct component signal for a follow-up training experiment.' if gate else
                                'Current initialization/panel provides insufficient distinct component signal; inspect a registered earlier SFT initialization before a full factorial.'),
                scope='Training signal diagnostic only; does not measure training gain or test generalization.')


def replay(out):
    reg = json.loads((out/'registration.json').read_text(encoding='utf8'))
    cfg = reg['config']
    assert sha(out/'panel.jsonl') == cfg['panel_sha256']
    assert sha(out/'registered_sources.zip') == reg['archive_sha256']
    rows = {r['sample_id']: r for r in read_rows(out/'panel.jsonl')}
    rollouts = read_rows(out/'rollouts.jsonl')
    assert len(rollouts) == cfg['train_rows']*cfg['samples_per_prompt']
    grouped = defaultdict(list)
    for item in rollouts:
        row = rows[item['sample_id']]
        assert item['plan'] == parse_plan(item['raw'])
        assert item['signal'] == outcome_vector(row, item['plan'])
        assert item['group_id'] == row['group_id'] and item['variant'] == row['variant']
        assert item['cap_hit'] == (len(item['completion']) == cfg['max_new_tokens'] and item['completion'][-1] != reg['eos_token_id'])
        grouped[item['sample_id']].append(item)
    assert set(grouped) == set(rows)
    ordered = list(rows.values()); random.Random(cfg['seed']).shuffle(ordered)
    groups = []
    for index, row in enumerate(ordered):
        items = grouped[row['sample_id']]
        assert [r['draw'] for r in items] == list(range(cfg['samples_per_prompt']))
        assert all(r['seed'] == cfg['seed']+index for r in items)
        groups.append(group_record(items, cfg))
    assert groups == read_rows(out/'groups.jsonl')
    return summarize(groups, cfg)


def main():
    parser = argparse.ArgumentParser()
    for name in ('model', 'adapter', 'metadata', 'train-data', 'panel', 'runtime-lock', 'config', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    assert os.environ.get('CONSDAG_PARITY_LOCK_HELD') == '1', 'Caller must hold server GpuLock'
    from require_common_runtime import verify_runtime
    runtime = verify_runtime(args.runtime_lock)
    cfg = json.loads(args.config.read_text(encoding='utf8'))
    expected = [(args.panel, cfg['panel_sha256']), (args.train_data, cfg['train_data_sha256']),
                (args.metadata, cfg['metadata_sha256']),
                (args.adapter/'adapter_model.safetensors', cfg['adapter_model_sha256']),
                (args.adapter/'adapter_config.json', cfg['adapter_config_sha256'])]
    for path, digest in expected:
        assert sha(path) == digest, str(path)
    metadata = json.loads(args.metadata.read_text(encoding='utf8'))
    assert metadata['seed'] == cfg['seed'] and metadata['optimizer_steps'] == 128
    assert metadata['initialization_kind'] == 'fresh_fixed_step_sft' and metadata['status'] == 'complete'
    assert metadata['data_sha256']['train'] == cfg['train_data_sha256']
    panel = read_rows(args.panel)
    validate_panel(panel, read_rows(args.train_data), cfg)
    args.output.mkdir(exist_ok=False, parents=True)
    out = args.output
    (out/'panel.jsonl').write_bytes(args.panel.read_bytes())
    paths = list((ROOT/'src').glob('*.py')) + [Path(__file__).parent/n for n in (
        'compiler_early_signal_probe.py', 'compiler_sampling_contract.py', 'compiler_policy_loader.py',
        'compiler_reward_components.py', 'compiler_reward_objective.py', 'planner_grpo_core.py',
        'common.py', 'require_common_runtime.py', 'audit_compiler_sampling_v3.py')]
    paths += [args.config, args.runtime_lock, ROOT/'reports/compiler_early_sft_protocol_20261129_v1.md']
    with zipfile.ZipFile(out/'registered_sources.zip', 'x', zipfile.ZIP_DEFLATED) as archive:
        for path in paths:
            archive.write(path, path.relative_to(ROOT))
    source_hashes = {str(p.relative_to(ROOT)): sha(p) for p in paths}
    model_hashes = {p.name: sha(p) for p in args.model.iterdir() if p.is_file()}
    assert any(name.endswith('.safetensors') for name in model_hashes)
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from compiler_policy_loader import load_policy_reference
    from compiler_sampling_contract import checked_generation, SAMPLING_OVERRIDES
    from audit_compiler_sampling_v3 import validate_effective
    from planner_grpo_core import completion_ids
    from run_e1 import render_chat
    torch.set_num_threads(1)
    assert torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    assert not os.environ.get('KMP_DUPLICATE_LIB_OK')
    torch.manual_seed(cfg['seed']); torch.cuda.manual_seed_all(cfg['seed'])
    torch.backends.cuda.matmul.allow_tf32 = False; torch.backends.cudnn.allow_tf32 = False
    tok = AutoTokenizer.from_pretrained(args.model, local_files_only=True)
    if tok.pad_token_id is None: tok.pad_token = tok.eos_token
    assert isinstance(tok.eos_token_id, int)
    registration = dict(config=cfg, runtime=runtime, source_sha256=source_hashes,
                        archive_sha256=sha(out/'registered_sources.zip'), model_sha256=model_hashes,
                        inputs_sha256={str(path): digest for path, digest in expected},
                        utc=datetime.now(timezone.utc).isoformat(), gpu=torch.cuda.get_device_name(0),
                        cuda_visible_devices=os.environ.get('CUDA_VISIBLE_DEVICES'),
                        eos_token_id=tok.eos_token_id, updates=0)
    write_new(out/'registration.json', registration)
    started = time.monotonic()
    try:
        base = AutoModelForCausalLM.from_pretrained(args.model, local_files_only=True,
                  torch_dtype=torch.bfloat16, device_map='cuda', attn_implementation='sdpa')
        model = load_policy_reference(base, args.adapter)
        model.eval(); model.config.use_cache = True
        before = {n: p.detach().cpu().clone() for n, p in model.named_parameters() if '.policy.' in n}
        assert before
        for parameter in model.parameters(): parameter.requires_grad_(False)
        generation, effective = checked_generation(model, tok, cfg)
        validate_effective(effective, max_new_tokens=cfg['max_new_tokens'], samples_per_prompt=cfg['samples_per_prompt'])
        write_new(out/'effective_generation.json', effective)
        ordered = list(panel); random.Random(cfg['seed']).shuffle(ordered)
        canary = {k: v.to(model.device) for k, v in render_chat(tok, explicit_messages(ordered[0]), add_generation_prompt=True).items()}
        canary_config, _ = checked_generation(model, tok, dict(max_new_tokens=2, samples_per_prompt=2))
        with torch.inference_mode():
            check = model.generate(**canary, generation_config=canary_config, **SAMPLING_OVERRIDES,
                                   return_dict_in_generate=True, output_scores=True, output_logits=True)
        assert len(check.scores) == len(check.logits) > 0
        differences = [float((a-b).abs().max()) for a, b in zip(check.scores, check.logits)]
        assert all(d == 0 for d in differences), differences
        write_new(out/'sampling_scores_canary.json', dict(status='PASS', max_differences=differences))
        del check, canary
        groups = []
        with (out/'rollouts.jsonl').open('x', encoding='utf8') as log, (out/'groups.jsonl').open('x', encoding='utf8') as glog:
            for index, row in enumerate(ordered):
                assert time.monotonic()-started < cfg['active_seconds_cap'], 'Probe time budget exceeded'
                inp = {k: v.to(model.device) for k, v in render_chat(tok, explicit_messages(row), add_generation_prompt=True).items()}
                prefix = inp['input_ids'][0].tolist()
                assert len(prefix)+cfg['max_new_tokens'] <= cfg['max_seq_len']
                seed = cfg['seed']+index
                torch.manual_seed(seed); torch.cuda.manual_seed_all(seed)
                torch.cuda.synchronize(); tick = time.monotonic()
                with torch.inference_mode():
                    output = model.generate(**inp, generation_config=generation, **SAMPLING_OVERRIDES)
                torch.cuda.synchronize(); elapsed = time.monotonic()-tick
                items = []
                assert len(output) == cfg['samples_per_prompt']
                for draw, sequence in enumerate(output.tolist()):
                    completion = completion_ids(sequence, len(prefix), tok.eos_token_id)
                    raw = tok.decode(completion, skip_special_tokens=True); parsed = parse_plan(raw)
                    item = dict(sample_id=row['sample_id'], group_id=row['group_id'], variant=row['variant'],
                                draw=draw, seed=seed, raw=raw, plan=parsed, signal=outcome_vector(row, parsed),
                                prefix=prefix, completion=completion, seconds_for_prompt=elapsed,
                                cap_hit=len(completion) == cfg['max_new_tokens'] and completion[-1] != tok.eos_token_id)
                    items.append(item); print(json.dumps(item, ensure_ascii=False), file=log, flush=True)
                group = group_record(items, cfg); groups.append(group)
                print(json.dumps(group), file=glog, flush=True)
                print(json.dumps(dict(prompts=index+1, total=len(ordered), seconds=time.monotonic()-started,
                                     F_variable=group['functional_variable'], C_variable=group['constraint_variable'],
                                     noncollinear=group['noncollinear'])), flush=True)
                del inp, output
        assert time.monotonic()-started < cfg['active_seconds_cap'], 'Probe time budget exceeded'
        for name, parameter in model.named_parameters():
            assert parameter.grad is None and not parameter.requires_grad
            if name in before: assert torch.equal(before[name], parameter.detach().cpu()), name
        for path, digest in expected: assert sha(path) == digest, str(path)
        for name, digest in source_hashes.items(): assert sha(ROOT/name) == digest, name
        summary = replay(out)
        write_new(out/'summary.json', summary)
        write_new(out/'completion.json', dict(status='complete_replay_verified', updates=0, policy_unchanged=True,
                  rollouts_sha256=sha(out/'rollouts.jsonl'), groups_sha256=sha(out/'groups.jsonl'),
                  summary_sha256=sha(out/'summary.json'), seconds=time.monotonic()-started,
                  peak_cuda_bytes=torch.cuda.max_memory_allocated()))
        print(json.dumps(summary, indent=2), flush=True)
    except BaseException as error:
        write_new(out/'failure.json', dict(status='partial_failed', error=repr(error), seconds=time.monotonic()-started))
        raise


if __name__ == '__main__':
    main()
